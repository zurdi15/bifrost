package control

import (
	"context"
	"encoding/binary"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/zurdi15/bifrost/agent/internal/collectors/dockermon"
	"github.com/zurdi15/bifrost/agent/internal/protocol"
)

const inspectJSON = `{"Id":"abc123def456","Image":"sha256:1","Created":"2026-01-01T00:00:00Z",
"Config":{"Image":"ghcr.io/x/y:1.0","Env":["A=1"],"Tty":false},
"HostConfig":{"NetworkMode":"bridge","RestartPolicy":{"Name":"always"}}}`

// recorder collects what the handler sends to the transport.
type recorder struct {
	mu      sync.Mutex
	results []*protocol.ActionResult
	logs    []protocol.ActionLog
}

func (r *recorder) send(m protocol.Sequenced) {
	r.mu.Lock()
	defer r.mu.Unlock()
	r.results = append(r.results, m.(*protocol.ActionResult))
}

func (r *recorder) sendDirect(v any) {
	r.mu.Lock()
	defer r.mu.Unlock()
	r.logs = append(r.logs, v.(protocol.ActionLog))
}

func (r *recorder) waitResult(t *testing.T, id string) *protocol.ActionResult {
	t.Helper()
	deadline := time.Now().Add(3 * time.Second)
	for time.Now().Before(deadline) {
		r.mu.Lock()
		for _, res := range r.results {
			if res.ID == id {
				r.mu.Unlock()
				return res
			}
		}
		r.mu.Unlock()
		time.Sleep(10 * time.Millisecond)
	}
	t.Fatalf("no result for %s", id)
	return nil
}

func (r *recorder) logText() string {
	r.mu.Lock()
	defer r.mu.Unlock()
	var b strings.Builder
	for _, l := range r.logs {
		b.WriteString(l.Chunk)
	}
	return b.String()
}

func frame(text string) []byte {
	header := make([]byte, 8)
	header[0] = 1
	binary.BigEndian.PutUint32(header[4:], uint32(len(text)))
	return append(header, text...)
}

// fakeDaemon answers inspect for "abc123def456"/"romm", restarts slowly on
// demand, and streams logs until released.
type fakeDaemon struct {
	restartDelay time.Duration
	release      chan struct{}
	requests     []string
	mu           sync.Mutex
}

func (d *fakeDaemon) handler() http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		d.mu.Lock()
		d.requests = append(d.requests, r.Method+" "+r.URL.Path)
		d.mu.Unlock()
		path := r.URL.Path
		switch {
		case strings.HasSuffix(path, "/json"):
			if strings.Contains(path, "/nope/") {
				w.WriteHeader(http.StatusNotFound)
				w.Write([]byte(`{"message":"No such container"}`))
				return
			}
			w.Write([]byte(inspectJSON))
		case strings.HasSuffix(path, "/restart"):
			time.Sleep(d.restartDelay)
			w.WriteHeader(http.StatusNoContent)
		case strings.HasSuffix(path, "/logs"):
			w.Write(frame("line one\n"))
			w.(http.Flusher).Flush()
			<-d.release
		case path == "/images/create":
			w.Write([]byte(`{"status":"Pulling from x/y","id":"1.0"}
{"status":"Downloading","id":"aa","progressDetail":{"current":50,"total":100}}
{"status":"Pull complete","id":"aa"}
`))
		default:
			w.WriteHeader(http.StatusNoContent)
		}
	}
}

func newHandler(t *testing.T, daemon *fakeDaemon) (*Handler, *recorder) {
	server := httptest.NewServer(daemon.handler())
	t.Cleanup(server.Close)
	rec := &recorder{}
	return New(dockermon.NewForURL(server.URL), rec.send, rec.sendDirect), rec
}

func action(id, kind string, params map[string]any) protocol.Action {
	raw, _ := json.Marshal(params)
	return protocol.Action{T: "action", ID: id, Kind: kind, Params: raw}
}

func TestDispatchRestartResolvesByName(t *testing.T) {
	daemon := &fakeDaemon{}
	h, rec := newHandler(t, daemon)
	h.Handle(context.Background(), action("a-1", "docker.restart", map[string]any{
		"container_id": "nope", "name": "romm", "timeout": 5,
	}))
	res := rec.waitResult(t, "a-1")
	if !res.OK || res.Error != "" {
		t.Fatalf("restart failed: %+v", res)
	}
	daemon.mu.Lock()
	defer daemon.mu.Unlock()
	joined := strings.Join(daemon.requests, "\n")
	if !strings.Contains(joined, "POST /containers/abc123def456/restart") {
		t.Fatalf("restart must target the resolved id:\n%s", joined)
	}
}

func TestBusyRejectsSecondActionOnSameContainer(t *testing.T) {
	daemon := &fakeDaemon{restartDelay: 300 * time.Millisecond}
	h, rec := newHandler(t, daemon)
	h.Handle(context.Background(), action("a-1", "docker.restart", map[string]any{"name": "romm"}))
	time.Sleep(50 * time.Millisecond) // let a-1 claim the container
	h.Handle(context.Background(), action("a-2", "docker.stop", map[string]any{"name": "romm"}))
	second := rec.waitResult(t, "a-2")
	if second.OK || second.Error != "busy" {
		t.Fatalf("expected busy, got %+v", second)
	}
	first := rec.waitResult(t, "a-1")
	if !first.OK {
		t.Fatalf("first action must still succeed: %+v", first)
	}
	// The container is free again once the first action finished.
	h.Handle(context.Background(), action("a-3", "docker.stop", map[string]any{"name": "romm"}))
	if third := rec.waitResult(t, "a-3"); !third.OK {
		t.Fatalf("container should be free: %+v", third)
	}
}

func TestLogsStreamUntilCancelled(t *testing.T) {
	daemon := &fakeDaemon{release: make(chan struct{})}
	defer close(daemon.release)
	h, rec := newHandler(t, daemon)
	h.Handle(context.Background(), action("s-1", "docker.logs", map[string]any{"name": "romm", "tail": 10}))
	deadline := time.Now().Add(2 * time.Second)
	for rec.logText() == "" && time.Now().Before(deadline) {
		time.Sleep(10 * time.Millisecond)
	}
	if got := rec.logText(); got != "line one\n" {
		t.Fatalf("log = %q", got)
	}
	h.Cancel("s-1")
	res := rec.waitResult(t, "s-1")
	if !res.OK || res.Error != "" {
		t.Fatalf("a cancelled log stream ends ok: %+v", res)
	}
	h.Cancel("s-1") // unknown by now: must not panic
}

func TestUnknownKindAndMissingContainer(t *testing.T) {
	h, rec := newHandler(t, &fakeDaemon{})
	h.Handle(context.Background(), action("a-1", "k8s.restart", nil))
	if res := rec.waitResult(t, "a-1"); res.OK || res.Error != "unknown kind k8s.restart" {
		t.Fatalf("unexpected: %+v", res)
	}
	h.Handle(context.Background(), action("a-2", "docker.frobnicate", map[string]any{"name": "romm"}))
	if res := rec.waitResult(t, "a-2"); res.OK || res.Error != "unknown kind docker.frobnicate" {
		t.Fatalf("unexpected: %+v", res)
	}
	h.Handle(context.Background(), action("a-3", "docker.start", map[string]any{"name": "nope"}))
	if res := rec.waitResult(t, "a-3"); res.OK || !strings.Contains(res.Error, "not found") {
		t.Fatalf("unexpected: %+v", res)
	}
}

func TestPullReportsProgressAndInspectReturnsMap(t *testing.T) {
	h, rec := newHandler(t, &fakeDaemon{})
	h.Handle(context.Background(), action("a-1", "docker.pull", map[string]any{"name": "romm"}))
	res := rec.waitResult(t, "a-1")
	if !res.OK || res.Result["image"] != "ghcr.io/x/y:1.0" {
		t.Fatalf("pull result: %+v", res)
	}
	text := rec.logText()
	for _, want := range []string{"pulling ghcr.io/x/y:1.0", "layer aa: Downloading 50%", "layer aa: Pull complete"} {
		if !strings.Contains(text, want) {
			t.Fatalf("log missing %q:\n%s", want, text)
		}
	}
	h.Handle(context.Background(), action("a-2", "docker.inspect", map[string]any{"name": "romm"}))
	res = rec.waitResult(t, "a-2")
	if !res.OK || res.Result["image"] != "ghcr.io/x/y:1.0" || res.Result["restart_policy"] != "always" {
		t.Fatalf("inspect result: %+v", res)
	}
}
