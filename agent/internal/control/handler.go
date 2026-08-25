// Package control executes hub-issued actions against the local Docker
// daemon. The hub decides what runs; this package only makes sure each
// action runs once, reports exactly one result, and can be cancelled.
package control

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"syscall"
	"time"

	"github.com/zurdi15/bifrost/agent/internal/collectors/dockermon"
	"github.com/zurdi15/bifrost/agent/internal/protocol"
)

// logFlushInterval bounds how long a log line waits before it goes out; a
// chatty container produces a few frames per second instead of one per line.
const logFlushInterval = 150 * time.Millisecond

// DefaultDeployImage is the helper the agent runs for compose deploys
// (docker/Dockerfile.deploy), tagged like the agent itself.
const DefaultDeployImage = "ghcr.io/zurdi15/bifrost-deploy"

// params is the union of everything an action may carry.
type params struct {
	ContainerID string   `json:"container_id"`
	Name        string   `json:"name"`
	Timeout     int      `json:"timeout"`
	Image       string   `json:"image"`
	Tail        int      `json:"tail"`
	WorkingDir  string   `json:"working_dir"`
	ConfigFiles []string `json:"config_files"`
	Service     string   `json:"service"`
	Pull        bool     `json:"pull"`
	// Terminal (docker.exec).
	Cmd  []string `json:"cmd"`
	Tty  *bool    `json:"tty"`
	Cols int      `json:"cols"`
	Rows int      `json:"rows"`
}

// Handler runs actions concurrently, one at a time per container (or per
// compose project for deploys).
type Handler struct {
	docker     *dockermon.Client
	send       func(protocol.Sequenced)
	sendDirect func(any)

	// DeployImage is the helper image for compose.deploy / host.repo; empty
	// means DeployImageFor("dev").
	DeployImage string
	// HostRoot is where the host filesystem is mounted, to look up the owner
	// of a compose project's directory.
	HostRoot string
	// HostControl allows host.reboot / host.shutdown (BIFROST_AGENT_HOST_CONTROL).
	HostControl bool

	mu       sync.Mutex
	running  map[string]context.CancelFunc // action id → cancel
	busy     map[string]string             // container id → action id holding it
	sessions map[string]*execState         // action id → live terminal
}

// New wires a handler to the daemon client and the transport: results are
// sequenced frames (send), log chunks go straight out (sendDirect).
func New(docker *dockermon.Client, send func(protocol.Sequenced), sendDirect func(any)) *Handler {
	return &Handler{
		docker:     docker,
		send:       send,
		sendDirect: sendDirect,
		running:    map[string]context.CancelFunc{},
		busy:       map[string]string{},
		sessions:   map[string]*execState{},
	}
}

// Handle starts the action in its own goroutine and returns immediately.
func (h *Handler) Handle(ctx context.Context, action protocol.Action) {
	go h.run(ctx, action)
}

// Cancel stops a running action; unknown ids are ignored.
func (h *Handler) Cancel(id string) {
	h.mu.Lock()
	cancel := h.running[id]
	h.mu.Unlock()
	if cancel != nil {
		cancel()
	}
}

func (h *Handler) result(id string, ok bool, result map[string]any, err error) {
	text := ""
	if err != nil {
		text = err.Error()
	}
	h.send(protocol.NewActionResult(time.Now().Unix(), id, ok, result, text))
}

// DeployImageFor names the helper image matching an agent version: release
// images are tagged X.Y.Z (the tag without its "v"), dev builds use latest.
func DeployImageFor(version string) string {
	tag := strings.TrimPrefix(version, "v")
	if tag == "" || tag == "dev" {
		tag = "latest"
	}
	return DefaultDeployImage + ":" + tag
}

// isProjectKind reports the kinds that act on a compose project directory
// rather than a container.
func isProjectKind(kind string) bool {
	return kind == "compose.deploy" || kind == "host.repo"
}

func (h *Handler) run(ctx context.Context, action protocol.Action) {
	var p params
	if len(action.Params) > 0 {
		_ = json.Unmarshal(action.Params, &p)
	}
	var (
		containerID string
		key         string
		err         error
	)
	switch {
	case isHostKind(action.Kind):
		h.runHost(ctx, action)
		return
	case isProjectKind(action.Kind):
		if p.WorkingDir == "" {
			h.result(action.ID, false, nil, errors.New("working_dir required"))
			return
		}
		// One deploy per project at a time.
		key = "project:" + p.WorkingDir
	case strings.HasPrefix(action.Kind, "docker."):
		containerID, err = h.resolve(ctx, p)
		if err != nil {
			h.result(action.ID, false, nil, err)
			return
		}
		// One action per container: a restart racing a stop is never what
		// anyone meant. The key falls back to the action id when the action
		// is not about a container at all (a pull by image) — and a
		// terminal never excludes another: several shells on one container
		// are fine.
		key = containerID
		if key == "" || action.Kind == "docker.exec" {
			key = action.ID
		}
	default:
		h.result(action.ID, false, nil, fmt.Errorf("unknown kind %s", action.Kind))
		return
	}
	h.mu.Lock()
	if holder, taken := h.busy[key]; taken && holder != action.ID {
		h.mu.Unlock()
		h.result(action.ID, false, nil, errors.New("busy"))
		return
	}
	actx, cancel := context.WithCancel(ctx)
	h.busy[key] = action.ID
	h.running[action.ID] = cancel
	h.mu.Unlock()
	defer func() {
		cancel()
		h.mu.Lock()
		delete(h.running, action.ID)
		delete(h.busy, key)
		h.mu.Unlock()
	}()

	if action.Kind == "docker.exec" {
		out, err := h.runExec(actx, action.ID, containerID, p)
		if errors.Is(err, context.Canceled) && ctx.Err() == nil {
			err = nil
		}
		h.result(action.ID, err == nil, out, err)
		return
	}

	logs := newChunker(func(chunk string) {
		h.sendDirect(protocol.NewActionLog(action.ID, time.Now().Unix(), chunk))
	})

	out, err := h.dispatch(actx, action.Kind, containerID, p, logs.add)
	// A cancelled long-running action (logs) ended the way it was asked to.
	if errors.Is(err, context.Canceled) && ctx.Err() == nil {
		err = nil
	}
	// The last log chunk must leave before the result: the hub closes the
	// action's log on action_result and would drop anything after it.
	logs.close()
	h.result(action.ID, err == nil, out, err)
}

// resolve turns the params into a full container id: the id when given,
// else the name; empty when neither resolves and the kind may not need one.
func (h *Handler) resolve(ctx context.Context, p params) (string, error) {
	var lastErr error
	for _, ref := range []string{p.ContainerID, p.Name} {
		if ref == "" {
			continue
		}
		id, err := h.docker.ResolveID(ctx, ref)
		if err == nil {
			return id, nil
		}
		lastErr = err
	}
	if lastErr != nil && !errors.Is(lastErr, dockermon.ErrNotFound) {
		return "", lastErr
	}
	if p.ContainerID == "" && p.Name == "" {
		return "", nil
	}
	return "", fmt.Errorf("container not found: %s", firstNonEmpty(p.Name, p.ContainerID))
}

func (h *Handler) dispatch(
	ctx context.Context, kind, id string, p params, log func(string),
) (map[string]any, error) {
	if isProjectKind(kind) {
		return h.runProject(ctx, kind, p, log)
	}
	if id == "" && kind != "docker.pull" {
		return nil, errors.New("container not found")
	}
	switch kind {
	case "docker.recreate":
		newID, err := h.docker.Recreate(ctx, id, p.Image, log)
		if err != nil {
			return nil, err
		}
		return map[string]any{"container_id": newID, "image": p.Image}, nil
	case "docker.remove":
		// Volumes stay: removing a service from the repo must never delete
		// its data.
		log("removing container " + id[:min(12, len(id))])
		return nil, h.docker.Remove(ctx, id, true)
	case "docker.start":
		return nil, h.docker.Start(ctx, id)
	case "docker.stop":
		return nil, h.docker.Stop(ctx, id, p.Timeout)
	case "docker.restart":
		return nil, h.docker.Restart(ctx, id, p.Timeout)
	case "docker.pause":
		return nil, h.docker.Pause(ctx, id)
	case "docker.unpause":
		return nil, h.docker.Unpause(ctx, id)
	case "docker.kill":
		return nil, h.docker.Kill(ctx, id)
	case "docker.inspect":
		info, err := h.docker.Inspect(ctx, id)
		if err != nil {
			return nil, err
		}
		return info.ToMap(), nil
	case "docker.logs":
		return nil, h.docker.Logs(ctx, id, p.Tail, log)
	case "docker.pull":
		image := p.Image
		if image == "" {
			info, err := h.docker.Inspect(ctx, id)
			if err != nil {
				return nil, err
			}
			image = info.Image
		}
		if image == "" {
			return nil, errors.New("nothing to pull: no image given")
		}
		log("pulling " + image)
		if err := h.docker.Pull(ctx, image, log); err != nil {
			return nil, err
		}
		return map[string]any{"image": image}, nil
	}
	return nil, fmt.Errorf("unknown kind %s", kind)
}

// runProject runs the deploy helper in the project's directory.
func (h *Handler) runProject(
	ctx context.Context, kind string, p params, log func(string),
) (map[string]any, error) {
	script := repoScript()
	if kind == "compose.deploy" {
		script = deployScript(p.ConfigFiles, p.Service, p.Pull)
	}
	image := h.DeployImage
	if image == "" {
		image = DeployImageFor("dev")
	}
	user := ownerOf(filepath.Join(h.HostRoot, p.WorkingDir))
	binds := []string{
		h.docker.Socket() + ":/var/run/docker.sock",
		p.WorkingDir + ":" + p.WorkingDir,
	}
	// git pull needs whatever the clone's owner uses to reach the remote —
	// their ssh key or stored https credential. Mount exactly those files,
	// read-only, under the helper's HOME; the helper already runs as that
	// user, so the 0600 permissions work out.
	binds = append(binds, credentialBinds(h.HostRoot, user)...)
	var lines []string
	code, err := h.docker.RunHelper(ctx, dockermon.HelperSpec{
		Image:      image,
		Cmd:        []string{"sh", "-c", script},
		Binds:      binds,
		WorkingDir: p.WorkingDir,
		User:       user,
		Env: []string{
			"HOME=" + helperHome,
			"GIT_SSH_COMMAND=ssh -o StrictHostKeyChecking=accept-new",
		},
	}, func(line string) {
		lines = append(lines, line)
		log(line)
	})
	if err != nil {
		return nil, err
	}
	head, branch, changes := parseRepoOutput(lines)
	if kind == "host.repo" {
		if code != 0 {
			return nil, fmt.Errorf("helper exited %d", code)
		}
		return map[string]any{
			"dirty": len(changes) > 0, "changes": changes, "head": head, "branch": branch,
		}, nil
	}
	switch code {
	case 0:
		return map[string]any{"exit_code": code, "head": head}, nil
	case 3:
		return nil, errors.New("working tree has local changes — reconcile the clone by hand")
	default:
		return nil, fmt.Errorf("helper exited %d", code)
	}
}

// deployScript is what the helper runs: refuse a dirty tree (exit 3), fast-
// forward the clone, bring the project (or one service) up, print HEAD.
func deployScript(configFiles []string, service string, pull bool) string {
	compose := "docker compose"
	for _, file := range configFiles {
		compose += " -f " + shellQuote(file)
	}
	compose += " up -d"
	if pull {
		compose += " --pull always"
	}
	if service != "" {
		compose += " " + shellQuote(service)
	}
	return "set -e; " +
		`if [ -n "$(git status --porcelain)" ]; then git status --short; ` +
		`echo "working tree has local changes"; exit 3; fi; ` +
		"git pull --ff-only; " + compose + `; echo "HEAD $(git rev-parse HEAD)"`
}

func repoScript() string {
	return `git status --porcelain; echo "HEAD $(git rev-parse HEAD)"; ` +
		`echo "BRANCH $(git rev-parse --abbrev-ref HEAD)"`
}

// helperHome is where the helper finds the owner's git credentials.
const helperHome = "/tmp/home"

// credentialFiles are what git consults to reach a remote, relative to the
// owner's home.
var credentialFiles = []string{".ssh", ".gitconfig", ".git-credentials"}

// credentialBinds mounts the owner's git credential files read-only into the
// helper's HOME. Nothing when the owner is unknown or has none.
func credentialBinds(hostRoot, user string) []string {
	uid, _, ok := strings.Cut(user, ":")
	if !ok {
		return nil
	}
	home := homeOf(filepath.Join(hostRoot, "etc/passwd"), uid)
	if home == "" {
		return nil
	}
	var binds []string
	for _, name := range credentialFiles {
		if _, err := os.Stat(filepath.Join(hostRoot, home, name)); err == nil {
			binds = append(binds, filepath.Join(home, name)+":"+filepath.Join(helperHome, name)+":ro")
		}
	}
	return binds
}

// homeOf resolves a uid to its home directory from a passwd file.
func homeOf(passwd, uid string) string {
	raw, err := os.ReadFile(passwd)
	if err != nil {
		return ""
	}
	for _, line := range strings.Split(string(raw), "\n") {
		fields := strings.Split(line, ":")
		if len(fields) >= 6 && fields[2] == uid {
			return fields[5]
		}
	}
	return ""
}

// parseRepoOutput picks HEAD/BRANCH markers out of helper output. Changes
// are the porcelain status entries (two status letters and a space); the
// helper's own chatter — image pull progress — is not.
func parseRepoOutput(lines []string) (head, branch string, changes []string) {
	changes = []string{}
	for _, line := range lines {
		switch {
		case strings.HasPrefix(line, "HEAD "):
			head = strings.TrimSpace(strings.TrimPrefix(line, "HEAD "))
		case strings.HasPrefix(line, "BRANCH "):
			branch = strings.TrimSpace(strings.TrimPrefix(line, "BRANCH "))
		case head == "" && isPorcelainEntry(line):
			changes = append(changes, line)
		}
	}
	return head, branch, changes
}

func isPorcelainEntry(line string) bool {
	if len(line) < 4 || line[2] != ' ' {
		return false
	}
	const codes = " MADRCU?!"
	return strings.ContainsRune(codes, rune(line[0])) && strings.ContainsRune(codes, rune(line[1]))
}

// ownerOf returns "uid:gid" of a path, "" when it cannot be read — the
// helper then runs as root and git's safe.directory covers the rest.
func ownerOf(path string) string {
	st, err := os.Stat(path)
	if err != nil {
		return ""
	}
	stat, ok := st.Sys().(*syscall.Stat_t)
	if !ok {
		return ""
	}
	return fmt.Sprintf("%d:%d", stat.Uid, stat.Gid)
}

func shellQuote(s string) string {
	return "'" + strings.ReplaceAll(s, "'", `'''`) + "'"
}

func firstNonEmpty(values ...string) string {
	for _, v := range values {
		if v != "" {
			return v
		}
	}
	return ""
}

// chunker coalesces log lines into frames: whatever arrived in the last
// flush interval goes out together.
type chunker struct {
	emit func(string)
	mu   sync.Mutex
	buf  strings.Builder
	stop chan struct{}
	done chan struct{}
}

func newChunker(emit func(string)) *chunker {
	c := &chunker{emit: emit, stop: make(chan struct{}), done: make(chan struct{})}
	go c.loop()
	return c
}

func (c *chunker) add(line string) {
	c.mu.Lock()
	c.buf.WriteString(line)
	c.buf.WriteByte('\n')
	c.mu.Unlock()
}

func (c *chunker) flush() {
	c.mu.Lock()
	chunk := c.buf.String()
	c.buf.Reset()
	c.mu.Unlock()
	if chunk != "" {
		c.emit(chunk)
	}
}

func (c *chunker) loop() {
	defer close(c.done)
	ticker := time.NewTicker(logFlushInterval)
	defer ticker.Stop()
	for {
		select {
		case <-ticker.C:
			c.flush()
		case <-c.stop:
			c.flush()
			return
		}
	}
}

// close flushes what is pending and stops the loop; safe to call once.
func (c *chunker) close() {
	close(c.stop)
	<-c.done
}
