// Package dockermon discovers local containers by talking to the Docker
// Engine API directly over the unix socket — a ~150-line client instead of
// the full docker SDK dependency tree.
package dockermon

import (
	"context"
	"encoding/json"
	"fmt"
	"net"
	"net/http"
	"net/url"
	"os"
	"regexp"
	"sort"
	"strings"
	"sync"
	"time"

	"github.com/zurdi15/bifrost/agent/internal/gitclone"
	"github.com/zurdi15/bifrost/agent/internal/protocol"
)

// Unversioned paths: the daemon serves its current API version, so the
// same client works against a 2019 NAS daemon and Docker 29 (which rejects
// pinned versions older than its supported minimum).

const DefaultSocket = "/var/run/docker.sock"

var healthRe = regexp.MustCompile(`\((healthy|unhealthy|health: starting)\)`)

type Client struct {
	httpc  *http.Client
	base   string
	socket string
	// HostRoot is where the host's filesystem is mounted (HOST_ROOT): compose
	// projects are located there to read their Git clone.
	HostRoot string

	// image id → RepoDigests[0]. Ids are content-addressed, so an entry never
	// goes stale; the map is reset when it grows past digestCacheMax.
	digestMu sync.Mutex
	digests  map[string]string

	// Names of the helpers RunHelper is driving right now: SweepHelpers
	// must not remove them.
	helpersMu sync.Mutex
	helpers   map[string]struct{}

	dialsSocket bool
}

const digestCacheMax = 512

// New builds a client for the unix socket at path.
func New(path string) *Client {
	return &Client{
		base:        "http://docker",
		socket:      path,
		dialsSocket: true,
		httpc: &http.Client{
			Transport: &http.Transport{
				DialContext: func(ctx context.Context, _, _ string) (net.Conn, error) {
					var d net.Dialer
					return d.DialContext(ctx, "unix", path)
				},
			},
		},
	}
}

// NewForURL builds a client against an HTTP base (tests).
func NewForURL(base string) *Client {
	return &Client{base: strings.TrimSuffix(base, "/"), httpc: http.DefaultClient, socket: DefaultSocket}
}

// Socket is the daemon socket path this client dials — what a helper
// container must bind to reach the same daemon.
func (c *Client) Socket() string { return c.socket }

// Present reports whether there is a daemon socket to talk to at all. A
// missing one means this host runs no Docker, or never mounted it —
// nothing that waiting would fix.
func (c *Client) Present() bool {
	if !c.dialsSocket {
		return true
	}
	_, err := os.Stat(c.socket)
	return err == nil
}

// WaitAvailable probes the daemon every interval until it answers or patience
// runs out. A daemon still starting its containers after a boot can miss a
// single probe; a socket that is not there at all fails at once.
func (c *Client) WaitAvailable(ctx context.Context, patience, interval time.Duration) bool {
	if !c.Present() {
		return false
	}
	deadline := time.Now().Add(patience)
	for {
		if c.Available(ctx) {
			return true
		}
		if time.Now().Add(interval).After(deadline) {
			return false
		}
		select {
		case <-ctx.Done():
			return false
		case <-time.After(interval):
		}
	}
}

// Available reports whether the daemon answers GET /version within 3 seconds.
func (c *Client) Available(ctx context.Context) bool {
	ctx, cancel := context.WithTimeout(ctx, 3*time.Second)
	defer cancel()
	req, _ := http.NewRequestWithContext(ctx, http.MethodGet, c.base+"/version", nil)
	resp, err := c.httpc.Do(req)
	if err != nil {
		return false
	}
	defer resp.Body.Close()
	return resp.StatusCode == http.StatusOK
}

// apiContainer is the subset of GET /containers/json we consume.
type apiContainer struct {
	ID      string            `json:"Id"`
	Names   []string          `json:"Names"`
	Image   string            `json:"Image"`
	ImageID string            `json:"ImageID"`
	State   string            `json:"State"`
	Status  string            `json:"Status"`
	Created int64             `json:"Created"`
	Labels  map[string]string `json:"Labels"`
	Ports   []struct {
		IP          string `json:"IP"`
		PrivatePort int    `json:"PrivatePort"`
		PublicPort  int    `json:"PublicPort"`
		Type        string `json:"Type"`
	} `json:"Ports"`
	HostConfig struct {
		NetworkMode string `json:"NetworkMode"`
	} `json:"HostConfig"`
}

func (c *Client) List(ctx context.Context) ([]protocol.ContainerInfo, error) {
	ctx, cancel := context.WithTimeout(ctx, 10*time.Second)
	defer cancel()
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, c.base+"/containers/json?all=1", nil)
	if err != nil {
		return nil, err
	}
	resp, err := c.httpc.Do(req)
	if err != nil {
		return nil, err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return nil, fmt.Errorf("containers/json: HTTP %d", resp.StatusCode)
	}
	var raw []apiContainer
	if err := json.NewDecoder(resp.Body).Decode(&raw); err != nil {
		return nil, err
	}
	out := make([]protocol.ContainerInfo, 0, len(raw))
	for _, ac := range raw {
		info := toInfo(ac)
		// Host-network containers publish nothing, so the list API reports no
		// ports; their EXPOSE'd ports are what the app listens on — fetch them
		// so the hub can route label-less services there too.
		if info.NetworkMode == "host" && len(info.Ports) == 0 {
			if exposed, err := c.exposedPorts(ctx, ac.ID); err == nil {
				info.Ports = exposed
			}
		}
		info.ImageDigest = c.repoDigest(ctx, ac.ImageID)
		if info.Compose != nil {
			if clone, ok := gitclone.Inspect(c.HostRoot, info.Compose.WorkingDir); ok {
				info.Compose.Remote = clone.Remote
				info.Compose.RelPath = clone.RelPath
				info.Compose.Head = clone.Head
				info.Compose.Branch = clone.Branch
			}
		}
		out = append(out, info)
	}
	sort.Slice(out, func(i, j int) bool { return out[i].Name < out[j].Name })
	return out, nil
}

// repoDigest is the manifest digest the image was pulled by ("repo@sha256:…"),
// what the hub compares against the registry for mutable tags. Empty for
// locally built images, which have no RepoDigests.
func (c *Client) repoDigest(ctx context.Context, imageID string) string {
	if imageID == "" {
		return ""
	}
	c.digestMu.Lock()
	if cached, ok := c.digests[imageID]; ok {
		c.digestMu.Unlock()
		return cached
	}
	c.digestMu.Unlock()

	req, err := http.NewRequestWithContext(
		ctx, http.MethodGet, c.base+"/images/"+url.PathEscape(imageID)+"/json", nil,
	)
	if err != nil {
		return ""
	}
	resp, err := c.httpc.Do(req)
	if err != nil {
		return ""
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return ""
	}
	var raw struct {
		RepoDigests []string `json:"RepoDigests"`
	}
	if err := json.NewDecoder(resp.Body).Decode(&raw); err != nil {
		return ""
	}
	digest := ""
	if len(raw.RepoDigests) > 0 {
		digest = raw.RepoDigests[0]
	}
	c.digestMu.Lock()
	if c.digests == nil || len(c.digests) >= digestCacheMax {
		c.digests = map[string]string{}
	}
	c.digests[imageID] = digest
	c.digestMu.Unlock()
	return digest
}

// composeOf reads the labels Compose stamps on every container it creates.
// Nil for containers started any other way.
func composeOf(labels map[string]string) *protocol.ComposeInfo {
	project := labels["com.docker.compose.project"]
	if project == "" {
		return nil
	}
	info := &protocol.ComposeInfo{
		Project:     project,
		Service:     labels["com.docker.compose.service"],
		WorkingDir:  labels["com.docker.compose.project.working_dir"],
		ConfigFiles: []string{},
	}
	for _, file := range strings.Split(labels["com.docker.compose.project.config_files"], ",") {
		if file = strings.TrimSpace(file); file != "" {
			info.ConfigFiles = append(info.ConfigFiles, file)
		}
	}
	return info
}

func toInfo(ac apiContainer) protocol.ContainerInfo {
	name := ac.ID[:min(12, len(ac.ID))]
	if len(ac.Names) > 0 {
		name = strings.TrimPrefix(ac.Names[0], "/")
	}
	health := ""
	if m := healthRe.FindStringSubmatch(ac.Status); m != nil {
		health = strings.TrimPrefix(m[1], "health: ")
	}
	ports := make([]string, 0, len(ac.Ports))
	seen := map[string]bool{}
	for _, p := range ac.Ports {
		var s string
		if p.PublicPort > 0 {
			s = fmt.Sprintf("%d:%d/%s", p.PublicPort, p.PrivatePort, p.Type)
		} else {
			s = fmt.Sprintf("%d/%s", p.PrivatePort, p.Type)
		}
		if !seen[s] {
			seen[s] = true
			ports = append(ports, s)
		}
	}
	sort.Strings(ports)
	return protocol.ContainerInfo{
		ContainerID: ac.ID,
		Name:        name,
		Image:       ac.Image,
		State:       ac.State,
		Health:      health,
		Ports:       ports,
		Labels:      ac.Labels,
		StartedAt:   ac.Created,
		NetworkMode: ac.HostConfig.NetworkMode,
		Compose:     composeOf(ac.Labels),
	}
}

// exposedPorts inspects one container for its Config.ExposedPorts keys
// ("4096/tcp"), sorted for stable payloads.
func (c *Client) exposedPorts(ctx context.Context, id string) ([]string, error) {
	req, err := http.NewRequestWithContext(
		ctx, http.MethodGet, c.base+"/containers/"+id+"/json", nil,
	)
	if err != nil {
		return nil, err
	}
	resp, err := c.httpc.Do(req)
	if err != nil {
		return nil, err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return nil, fmt.Errorf("containers/%s/json: HTTP %d", id, resp.StatusCode)
	}
	var raw struct {
		Config struct {
			ExposedPorts map[string]struct{} `json:"ExposedPorts"`
		} `json:"Config"`
	}
	if err := json.NewDecoder(resp.Body).Decode(&raw); err != nil {
		return nil, err
	}
	ports := make([]string, 0, len(raw.Config.ExposedPorts))
	for port := range raw.Config.ExposedPorts {
		ports = append(ports, port)
	}
	sort.Strings(ports)
	return ports, nil
}

// Event is a docker container lifecycle event.
type Event struct {
	Action string
	ID     string
	Name   string
	Image  string
}

var interestingActions = map[string]bool{
	"start": true, "die": true, "stop": true, "kill": true, "restart": true,
	"pause": true, "unpause": true, "destroy": true, "create": true, "rename": true,
}

// Events streams container lifecycle events until ctx ends or the stream
// breaks (caller reconnects).
func (c *Client) Events(ctx context.Context, out chan<- Event) error {
	filters := url.QueryEscape(`{"type":["container"]}`)
	req, err := http.NewRequestWithContext(
		ctx, http.MethodGet, c.base+"/events?filters="+filters, nil,
	)
	if err != nil {
		return err
	}
	resp, err := c.httpc.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return fmt.Errorf("events: HTTP %d", resp.StatusCode)
	}
	dec := json.NewDecoder(resp.Body)
	for {
		var raw struct {
			Action string `json:"Action"`
			ID     string `json:"id"`
			Actor  struct {
				Attributes map[string]string `json:"Attributes"`
			} `json:"Actor"`
		}
		if err := dec.Decode(&raw); err != nil {
			return err
		}
		action := raw.Action
		// health_status events arrive as "health_status: healthy".
		if strings.HasPrefix(action, "health_status") {
			action = "health_status"
		} else if !interestingActions[action] {
			continue
		}
		select {
		case out <- Event{
			Action: action,
			ID:     raw.ID,
			Name:   raw.Actor.Attributes["name"],
			Image:  raw.Actor.Attributes["image"],
		}:
		case <-ctx.Done():
			return ctx.Err()
		}
	}
}
