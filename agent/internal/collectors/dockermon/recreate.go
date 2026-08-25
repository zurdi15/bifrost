package dockermon

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/url"
	"strings"
	"time"
)

// RawContainer is a container's full inspection, kept as loose maps so a
// recreate round-trips every setting the daemon knows about, including ones
// this client never heard of.
type RawContainer struct {
	ID              string         `json:"Id"`
	Name            string         `json:"Name"`
	Config          map[string]any `json:"Config"`
	HostConfig      map[string]any `json:"HostConfig"`
	NetworkSettings struct {
		Networks map[string]map[string]any `json:"Networks"`
	} `json:"NetworkSettings"`
}

// InspectRaw fetches the full inspection of a container.
func (c *Client) InspectRaw(ctx context.Context, id string) (*RawContainer, error) {
	ctx, cancel := context.WithTimeout(ctx, 10*time.Second)
	defer cancel()
	req, err := http.NewRequestWithContext(
		ctx, http.MethodGet, c.base+"/containers/"+url.PathEscape(id)+"/json", nil,
	)
	if err != nil {
		return nil, err
	}
	resp, err := c.httpc.Do(req)
	if err != nil {
		return nil, err
	}
	defer resp.Body.Close()
	switch resp.StatusCode {
	case http.StatusOK:
	case http.StatusNotFound:
		return nil, fmt.Errorf("%w: %s", ErrNotFound, id)
	default:
		return nil, fmt.Errorf("inspect %s: %s", short(id), daemonMessage(resp))
	}
	var raw RawContainer
	if err := json.NewDecoder(resp.Body).Decode(&raw); err != nil {
		return nil, err
	}
	return &raw, nil
}

// Recreate replaces a container with an identical one on a new image — the
// Watchtower move, for containers nobody's compose file describes. The old
// container is kept under a temporary name until the new one runs, and put
// back if anything fails after the swap started.
func (c *Client) Recreate(ctx context.Context, id, image string, log func(string)) (string, error) {
	raw, err := c.InspectRaw(ctx, id)
	if err != nil {
		return "", err
	}
	name := strings.TrimPrefix(raw.Name, "/")
	if image == "" {
		image, _ = raw.Config["Image"].(string)
	}
	if image == "" {
		return "", fmt.Errorf("recreate %s: no image", name)
	}
	log("pulling " + image)
	if err := c.Pull(ctx, image, log); err != nil {
		return "", err
	}
	log("stopping " + name)
	if err := c.Stop(ctx, raw.ID, 10); err != nil {
		return "", err
	}
	oldName := fmt.Sprintf("%s-old-%d", name, time.Now().Unix())
	log("renaming " + name + " → " + oldName)
	if err := c.Rename(ctx, raw.ID, oldName); err != nil {
		return "", err
	}
	rollback := func(newID string, cause error) (string, error) {
		log("rolling back: " + cause.Error())
		if newID != "" {
			_ = c.Remove(ctx, newID, true)
		}
		_ = c.Rename(ctx, raw.ID, name)
		_ = c.Start(ctx, raw.ID)
		return "", cause
	}
	log("creating " + name + " from " + image)
	newID, err := c.Create(ctx, name, recreateBody(raw, image))
	if err != nil {
		return rollback("", err)
	}
	log("starting " + name)
	if err := c.Start(ctx, newID); err != nil {
		return rollback(newID, err)
	}
	log("removing " + oldName)
	if err := c.Remove(ctx, raw.ID, true); err != nil {
		log("warning: could not remove " + oldName + ": " + err.Error())
	}
	return newID, nil
}

// recreateBody turns an inspection into a create request on the new image.
// A hostname equal to the old short id was generated, not chosen: dropping
// it lets the daemon generate one for the new container too. Network
// aliases carrying the old id are dropped for the same reason.
func recreateBody(raw *RawContainer, image string) map[string]any {
	oldShort := short(raw.ID)
	config := map[string]any{}
	for k, v := range raw.Config {
		config[k] = v
	}
	config["Image"] = image
	if hostname, _ := config["Hostname"].(string); hostname == oldShort {
		delete(config, "Hostname")
	}
	endpoints := map[string]any{}
	for netName, settings := range raw.NetworkSettings.Networks {
		endpoint := map[string]any{}
		for k, v := range settings {
			endpoint[k] = v
		}
		if aliases, ok := endpoint["Aliases"].([]any); ok {
			kept := make([]any, 0, len(aliases))
			for _, alias := range aliases {
				if s, _ := alias.(string); s != oldShort {
					kept = append(kept, alias)
				}
			}
			endpoint["Aliases"] = kept
		}
		endpoints[netName] = endpoint
	}
	body := map[string]any{"HostConfig": raw.HostConfig}
	for k, v := range config {
		body[k] = v
	}
	if len(endpoints) > 0 {
		body["NetworkingConfig"] = map[string]any{"EndpointsConfig": endpoints}
	}
	return body
}
