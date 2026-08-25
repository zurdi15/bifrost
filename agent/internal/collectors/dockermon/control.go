package dockermon

import (
	"bufio"
	"context"
	"encoding/binary"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"sort"
	"strconv"
	"strings"
	"time"
)

// ErrNotFound reports that the daemon knows no container by that id or name.
var ErrNotFound = errors.New("container not found")

// lifecycle issues one of the POST /containers/{id}/<verb> calls. The daemon
// answers 204 when done and 304 when the container already is in the
// requested state — both are success from the caller's point of view.
func (c *Client) lifecycle(ctx context.Context, id, verb string, query url.Values, wait time.Duration) error {
	ctx, cancel := context.WithTimeout(ctx, wait)
	defer cancel()
	target := c.base + "/containers/" + url.PathEscape(id) + "/" + verb
	if len(query) > 0 {
		target += "?" + query.Encode()
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, target, nil)
	if err != nil {
		return err
	}
	resp, err := c.httpc.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	switch resp.StatusCode {
	case http.StatusNoContent, http.StatusNotModified:
		return nil
	case http.StatusNotFound:
		return fmt.Errorf("%w: %s", ErrNotFound, id)
	}
	return fmt.Errorf("%s %s: %s", verb, short(id), daemonMessage(resp))
}

// daemonMessage extracts the {"message": …} body the daemon sends on errors.
func daemonMessage(resp *http.Response) string {
	var body struct {
		Message string `json:"message"`
	}
	if json.NewDecoder(resp.Body).Decode(&body) == nil && body.Message != "" {
		return fmt.Sprintf("HTTP %d: %s", resp.StatusCode, body.Message)
	}
	return fmt.Sprintf("HTTP %d", resp.StatusCode)
}

func short(id string) string { return id[:min(12, len(id))] }

func timeoutQuery(timeoutSecs int) url.Values {
	if timeoutSecs <= 0 {
		return nil
	}
	return url.Values{"t": {strconv.Itoa(timeoutSecs)}}
}

// graceWindow is how long a stop/restart may take beyond the daemon's own
// stop timeout before the call is abandoned.
func graceWindow(timeoutSecs int) time.Duration {
	if timeoutSecs <= 0 {
		timeoutSecs = 10
	}
	return time.Duration(timeoutSecs)*time.Second + 30*time.Second
}

func (c *Client) Start(ctx context.Context, id string) error {
	return c.lifecycle(ctx, id, "start", nil, 30*time.Second)
}

// Stop sends SIGTERM and, after timeoutSecs (daemon default when <= 0), SIGKILL.
func (c *Client) Stop(ctx context.Context, id string, timeoutSecs int) error {
	return c.lifecycle(ctx, id, "stop", timeoutQuery(timeoutSecs), graceWindow(timeoutSecs))
}

func (c *Client) Restart(ctx context.Context, id string, timeoutSecs int) error {
	return c.lifecycle(ctx, id, "restart", timeoutQuery(timeoutSecs), graceWindow(timeoutSecs))
}

func (c *Client) Pause(ctx context.Context, id string) error {
	return c.lifecycle(ctx, id, "pause", nil, 30*time.Second)
}

func (c *Client) Unpause(ctx context.Context, id string) error {
	return c.lifecycle(ctx, id, "unpause", nil, 30*time.Second)
}

func (c *Client) Kill(ctx context.Context, id string) error {
	return c.lifecycle(ctx, id, "kill", nil, 30*time.Second)
}

// ResolveID returns the full container id for an id, id prefix or name: the
// daemon accepts any of them wherever an id goes, so one inspect settles it.
func (c *Client) ResolveID(ctx context.Context, idOrName string) (string, error) {
	raw, err := c.inspectRaw(ctx, idOrName)
	if err != nil {
		return "", err
	}
	return raw.ID, nil
}

// SplitImageRef splits "ghcr.io/x/y:1.2" into pull parameters: the image
// name and its tag, or the whole reference when it pins a digest (an empty
// tag then means "as given"). A bare name pulls "latest" — without a tag
// the daemon would fetch every tag of the repository.
func SplitImageRef(ref string) (image, tag string) {
	if strings.Contains(ref, "@") {
		return ref, ""
	}
	slash := strings.LastIndex(ref, "/")
	colon := strings.LastIndex(ref, ":")
	if colon > slash {
		return ref[:colon], ref[colon+1:]
	}
	return ref, "latest"
}

// pullProgress is one frame of the POST /images/create JSON stream.
type pullProgress struct {
	Status         string `json:"status"`
	ID             string `json:"id"`
	Error          string `json:"error"`
	ProgressDetail struct {
		Current int64 `json:"current"`
		Total   int64 `json:"total"`
	} `json:"progressDetail"`
}

// Pull fetches an image, reporting one compact line per status change to
// progress. Layer percentages are coarsened to 10% steps so a large image
// produces dozens of lines, not thousands.
func (c *Client) Pull(ctx context.Context, ref string, progress func(line string)) error {
	image, tag := SplitImageRef(ref)
	query := url.Values{"fromImage": {image}}
	if tag != "" {
		query.Set("tag", tag)
	}
	req, err := http.NewRequestWithContext(
		ctx, http.MethodPost, c.base+"/images/create?"+query.Encode(), nil,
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
		return fmt.Errorf("pull %s: %s", ref, daemonMessage(resp))
	}
	dec := json.NewDecoder(resp.Body)
	last := map[string]string{}
	for {
		var frame pullProgress
		if err := dec.Decode(&frame); err != nil {
			if errors.Is(err, io.EOF) {
				return nil
			}
			if ctx.Err() != nil {
				return ctx.Err()
			}
			return err
		}
		if frame.Error != "" {
			return fmt.Errorf("pull %s: %s", ref, frame.Error)
		}
		line := frame.Status
		if frame.ID != "" {
			line = "layer " + frame.ID + ": " + frame.Status
			if frame.ProgressDetail.Total > 0 {
				pct := frame.ProgressDetail.Current * 100 / frame.ProgressDetail.Total
				line += fmt.Sprintf(" %d%%", pct/10*10)
			}
		}
		if last[frame.ID] == line {
			continue
		}
		last[frame.ID] = line
		if progress != nil {
			progress(line)
		}
	}
}

// Mount is one bind/volume of an inspected container.
type Mount struct {
	Source      string
	Destination string
	Mode        string
}

// Inspection is the subset of GET /containers/{id}/json the hub shows.
type Inspection struct {
	ID            string
	Image         string
	ImageID       string
	Created       int64 // epoch seconds
	Env           []string
	Mounts        []Mount
	Ports         []string
	NetworkMode   string
	RestartPolicy string
	Labels        map[string]string
	Cmd           []string
	Entrypoint    []string
	User          string
	Tty           bool
}

// ToMap renders the inspection in the shape the hub API exposes. Env values
// travel as-is: masking is the hub's job, it knows what it is showing.
func (i Inspection) ToMap() map[string]any {
	env := make([]map[string]string, 0, len(i.Env))
	for _, kv := range i.Env {
		name, value, _ := strings.Cut(kv, "=")
		env = append(env, map[string]string{"name": name, "value": value})
	}
	mounts := make([]map[string]string, 0, len(i.Mounts))
	for _, m := range i.Mounts {
		mounts = append(mounts, map[string]string{
			"source": m.Source, "destination": m.Destination, "mode": m.Mode,
		})
	}
	labels := i.Labels
	if labels == nil {
		labels = map[string]string{}
	}
	return map[string]any{
		"id":             i.ID,
		"image":          i.Image,
		"image_id":       i.ImageID,
		"created":        i.Created,
		"env":            env,
		"mounts":         mounts,
		"ports":          nonNil(i.Ports),
		"network_mode":   i.NetworkMode,
		"restart_policy": i.RestartPolicy,
		"labels":         labels,
		"cmd":            nonNil(i.Cmd),
		"entrypoint":     nonNil(i.Entrypoint),
		"user":           i.User,
		"tty":            i.Tty,
	}
}

func nonNil(s []string) []string {
	if s == nil {
		return []string{}
	}
	return s
}

// rawInspection is the wire shape of GET /containers/{id}/json we consume.
type rawInspection struct {
	ID      string `json:"Id"`
	Image   string `json:"Image"`
	Created string `json:"Created"`
	Config  struct {
		Image        string              `json:"Image"`
		Env          []string            `json:"Env"`
		Labels       map[string]string   `json:"Labels"`
		Cmd          []string            `json:"Cmd"`
		Entrypoint   []string            `json:"Entrypoint"`
		User         string              `json:"User"`
		Tty          bool                `json:"Tty"`
		ExposedPorts map[string]struct{} `json:"ExposedPorts"`
	} `json:"Config"`
	HostConfig struct {
		NetworkMode   string `json:"NetworkMode"`
		RestartPolicy struct {
			Name              string `json:"Name"`
			MaximumRetryCount int    `json:"MaximumRetryCount"`
		} `json:"RestartPolicy"`
		PortBindings map[string][]struct {
			HostPort string `json:"HostPort"`
		} `json:"PortBindings"`
	} `json:"HostConfig"`
	Mounts []struct {
		Source      string `json:"Source"`
		Destination string `json:"Destination"`
		Mode        string `json:"Mode"`
		RW          bool   `json:"RW"`
	} `json:"Mounts"`
}

func (c *Client) inspectRaw(ctx context.Context, id string) (*rawInspection, error) {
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
	var raw rawInspection
	if err := json.NewDecoder(resp.Body).Decode(&raw); err != nil {
		return nil, err
	}
	return &raw, nil
}

// Inspect fetches the container's configuration trimmed to what the hub shows.
func (c *Client) Inspect(ctx context.Context, id string) (Inspection, error) {
	raw, err := c.inspectRaw(ctx, id)
	if err != nil {
		return Inspection{}, err
	}
	out := Inspection{
		ID:          raw.ID,
		Image:       raw.Config.Image,
		ImageID:     raw.Image,
		Env:         raw.Config.Env,
		NetworkMode: raw.HostConfig.NetworkMode,
		Labels:      raw.Config.Labels,
		Cmd:         raw.Config.Cmd,
		Entrypoint:  raw.Config.Entrypoint,
		User:        raw.Config.User,
		Tty:         raw.Config.Tty,
	}
	if created, err := time.Parse(time.RFC3339Nano, raw.Created); err == nil {
		out.Created = created.Unix()
	}
	out.RestartPolicy = raw.HostConfig.RestartPolicy.Name
	if out.RestartPolicy == "on-failure" && raw.HostConfig.RestartPolicy.MaximumRetryCount > 0 {
		out.RestartPolicy += ":" + strconv.Itoa(raw.HostConfig.RestartPolicy.MaximumRetryCount)
	}
	for _, m := range raw.Mounts {
		mode := m.Mode
		if mode == "" {
			mode = "rw"
			if !m.RW {
				mode = "ro"
			}
		}
		out.Mounts = append(out.Mounts, Mount{Source: m.Source, Destination: m.Destination, Mode: mode})
	}
	sort.Slice(out.Mounts, func(i, j int) bool {
		return out.Mounts[i].Destination < out.Mounts[j].Destination
	})
	// Same formatting as the list API ("8085:8080/tcp", "53/udp"): published
	// bindings first, then whatever is exposed but not bound.
	seen := map[string]bool{}
	for private, bindings := range raw.HostConfig.PortBindings {
		for _, b := range bindings {
			if b.HostPort == "" {
				continue
			}
			s := b.HostPort + ":" + private
			if !seen[s] {
				seen[s] = true
				seen[private] = true
				out.Ports = append(out.Ports, s)
			}
		}
	}
	for private := range raw.Config.ExposedPorts {
		if !seen[private] {
			seen[private] = true
			out.Ports = append(out.Ports, private)
		}
	}
	sort.Strings(out.Ports)
	return out, nil
}

// Logs follows a container's output, handing sink one complete line at a
// time (stdout and stderr interleaved as the daemon emits them). It returns
// nil when the stream ends — the container stopped — and ctx.Err() when
// cancelled. Non-TTY containers multiplex both streams behind 8-byte
// headers; TTY ones hand back raw text.
func (c *Client) Logs(ctx context.Context, id string, tail int, sink func(line string)) error {
	raw, err := c.inspectRaw(ctx, id)
	if err != nil {
		return err
	}
	query := url.Values{"follow": {"1"}, "stdout": {"1"}, "stderr": {"1"}}
	if tail > 0 {
		query.Set("tail", strconv.Itoa(tail))
	}
	req, err := http.NewRequestWithContext(
		ctx, http.MethodGet,
		c.base+"/containers/"+url.PathEscape(raw.ID)+"/logs?"+query.Encode(), nil,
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
		return fmt.Errorf("logs %s: %s", short(id), daemonMessage(resp))
	}
	lines := &lineSplitter{sink: sink}
	if raw.Config.Tty {
		err = copyLines(resp.Body, lines)
	} else {
		err = demuxLines(resp.Body, lines)
	}
	lines.flush()
	if ctx.Err() != nil {
		return ctx.Err()
	}
	if errors.Is(err, io.EOF) || errors.Is(err, io.ErrUnexpectedEOF) {
		return nil
	}
	return err
}

// lineSplitter turns arbitrary chunks into complete lines, holding the
// trailing partial line until the next chunk (or flush) completes it.
type lineSplitter struct {
	sink    func(string)
	partial []byte
}

func (l *lineSplitter) write(chunk []byte) {
	l.partial = append(l.partial, chunk...)
	for {
		nl := strings.IndexByte(string(l.partial), '\n')
		if nl < 0 {
			return
		}
		line := strings.TrimRight(string(l.partial[:nl]), "\r")
		l.partial = l.partial[nl+1:]
		l.sink(line)
	}
}

func (l *lineSplitter) flush() {
	if len(l.partial) > 0 {
		l.sink(string(l.partial))
		l.partial = nil
	}
}

func copyLines(body io.Reader, lines *lineSplitter) error {
	buf := make([]byte, 16*1024)
	for {
		n, err := body.Read(buf)
		if n > 0 {
			lines.write(buf[:n])
		}
		if err != nil {
			return err
		}
	}
}

// demuxLines strips the daemon's stream framing and splits the payloads
// into lines.
func demuxLines(body io.Reader, lines *lineSplitter) error {
	return demuxFrames(body, lines.write)
}

// demuxFrames strips the daemon's stream framing: 8-byte headers whose first
// byte names the stream and whose last four are the big-endian payload size.
// Each payload goes to sink as it arrives.
func demuxFrames(body io.Reader, sink func([]byte)) error {
	reader := bufio.NewReader(body)
	header := make([]byte, 8)
	for {
		if _, err := io.ReadFull(reader, header); err != nil {
			return err
		}
		size := binary.BigEndian.Uint32(header[4:8])
		payload := make([]byte, size)
		if _, err := io.ReadFull(reader, payload); err != nil {
			return err
		}
		sink(payload)
	}
}
