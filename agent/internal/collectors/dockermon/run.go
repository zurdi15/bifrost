package dockermon

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/url"
	"time"
)

// HelperSpec describes a throwaway container: the deploy helper that pulls a
// clone and runs compose with exactly one project's mounts.
type HelperSpec struct {
	Image      string
	Cmd        []string
	Binds      []string
	WorkingDir string
	User       string
	Env        []string
}

// RunHelper runs spec to completion, streaming its output line by line into
// log, and returns the exit code. The container is always removed — also
// when ctx is cancelled mid-run, which kills it.
func (c *Client) RunHelper(ctx context.Context, spec HelperSpec, log func(string)) (int, error) {
	if err := c.ensureImage(ctx, spec.Image, log); err != nil {
		return -1, err
	}
	// Named and bifrost.hide'd: a helper that outlives a crash must never
	// surface as a service card or squat a random name.
	id, err := c.Create(ctx, fmt.Sprintf("bifrost-helper-%d", time.Now().UnixNano()), map[string]any{
		"Image":        spec.Image,
		"Cmd":          spec.Cmd,
		"WorkingDir":   spec.WorkingDir,
		"User":         spec.User,
		"Env":          spec.Env,
		"Labels":       map[string]string{"bifrost.hide": "true", "bifrost.helper": "true"},
		"AttachStdout": true,
		"AttachStderr": true,
		"HostConfig":   map[string]any{"Binds": spec.Binds},
	})
	if err != nil {
		return -1, fmt.Errorf("create helper: %w", err)
	}
	defer func() {
		// Own context: the caller's may already be cancelled, and a leftover
		// helper container is worse than a slow return.
		cleanup, cancel := context.WithTimeout(context.Background(), 30*time.Second)
		defer cancel()
		_ = c.Remove(cleanup, id, true)
	}()
	if err := c.Start(ctx, id); err != nil {
		return -1, fmt.Errorf("start helper: %w", err)
	}
	if err := c.Logs(ctx, id, 0, log); err != nil {
		return -1, err
	}
	return c.Wait(ctx, id)
}

// ensureImage pulls the image only when the daemon does not have it.
func (c *Client) ensureImage(ctx context.Context, image string, log func(string)) error {
	req, err := http.NewRequestWithContext(
		ctx, http.MethodGet, c.base+"/images/"+url.PathEscape(image)+"/json", nil,
	)
	if err != nil {
		return err
	}
	resp, err := c.httpc.Do(req)
	if err != nil {
		return err
	}
	resp.Body.Close()
	if resp.StatusCode == http.StatusOK {
		return nil
	}
	if log != nil {
		log("pulling " + image)
	}
	return c.Pull(ctx, image, log)
}

// Create makes a container from a raw create body (name optional) and
// returns its id.
func (c *Client) Create(ctx context.Context, name string, body map[string]any) (string, error) {
	payload, err := json.Marshal(body)
	if err != nil {
		return "", err
	}
	target := c.base + "/containers/create"
	if name != "" {
		target += "?name=" + url.QueryEscape(name)
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, target, bytes.NewReader(payload))
	if err != nil {
		return "", err
	}
	req.Header.Set("Content-Type", "application/json")
	resp, err := c.httpc.Do(req)
	if err != nil {
		return "", err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusCreated {
		return "", fmt.Errorf("create %s: %s", name, daemonMessage(resp))
	}
	var created struct {
		ID string `json:"Id"`
	}
	if err := json.NewDecoder(resp.Body).Decode(&created); err != nil {
		return "", err
	}
	return created.ID, nil
}

// Remove deletes a container; force kills a running one first.
func (c *Client) Remove(ctx context.Context, id string, force bool) error {
	target := c.base + "/containers/" + url.PathEscape(id)
	if force {
		target += "?force=1"
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodDelete, target, nil)
	if err != nil {
		return err
	}
	resp, err := c.httpc.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	switch resp.StatusCode {
	case http.StatusNoContent, http.StatusNotFound:
		return nil
	}
	return fmt.Errorf("remove %s: %s", short(id), daemonMessage(resp))
}

// Rename gives a container a new name.
func (c *Client) Rename(ctx context.Context, id, name string) error {
	return c.lifecycle(ctx, id, "rename", url.Values{"name": {name}}, 30*time.Second)
}

// Wait blocks until the container exits and returns its exit code.
func (c *Client) Wait(ctx context.Context, id string) (int, error) {
	req, err := http.NewRequestWithContext(
		ctx, http.MethodPost, c.base+"/containers/"+url.PathEscape(id)+"/wait", nil,
	)
	if err != nil {
		return -1, err
	}
	resp, err := c.httpc.Do(req)
	if err != nil {
		return -1, err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return -1, fmt.Errorf("wait %s: %s", short(id), daemonMessage(resp))
	}
	var status struct {
		StatusCode int `json:"StatusCode"`
	}
	if err := json.NewDecoder(resp.Body).Decode(&status); err != nil {
		return -1, err
	}
	return status.StatusCode, nil
}
