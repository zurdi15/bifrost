package control

import (
	"bufio"
	"context"
	"encoding/base64"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/zurdi15/bifrost/agent/internal/collectors/dockermon"
	"github.com/zurdi15/bifrost/agent/internal/protocol"
)

// termDaemon fakes a container with an interactive exec that echoes stdin.
type termDaemon struct {
	mu      sync.Mutex
	resizes []string
}

func (d *termDaemon) handler() http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("/containers/romm/json", func(w http.ResponseWriter, _ *http.Request) {
		_, _ = w.Write([]byte(inspectJSON))
	})
	mux.HandleFunc("/containers/abc123def456/json", func(w http.ResponseWriter, _ *http.Request) {
		_, _ = w.Write([]byte(inspectJSON))
	})
	mux.HandleFunc("/containers/abc123def456/exec", func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusCreated)
		_, _ = w.Write([]byte(`{"Id":"e1"}`))
	})
	mux.HandleFunc("/exec/e1/start", func(w http.ResponseWriter, r *http.Request) {
		_, _ = io.ReadAll(r.Body)
		conn, rw, err := w.(http.Hijacker).Hijack()
		if err != nil {
			return
		}
		_, _ = rw.WriteString("HTTP/1.1 101 UPGRADED\r\nConnection: Upgrade\r\nUpgrade: tcp\r\n\r\n")
		_ = rw.Flush()
		go func() {
			defer conn.Close()
			reader := bufio.NewReader(conn)
			for {
				line, err := reader.ReadString('\n')
				if line != "" {
					_, _ = conn.Write([]byte("$ " + line))
				}
				if err != nil || line == "exit\n" {
					return
				}
			}
		}()
	})
	mux.HandleFunc("/exec/e1/resize", func(w http.ResponseWriter, r *http.Request) {
		d.mu.Lock()
		d.resizes = append(d.resizes, r.URL.RawQuery)
		d.mu.Unlock()
	})
	mux.HandleFunc("/exec/e1/json", func(w http.ResponseWriter, _ *http.Request) {
		_, _ = w.Write([]byte(`{"Running":false,"ExitCode":0}`))
	})
	return mux
}

// byteRecorder collects action_bytes frames.
type byteRecorder struct {
	recorder
	out strings.Builder
}

func (r *byteRecorder) sendDirect(v any) {
	r.mu.Lock()
	defer r.mu.Unlock()
	if frame, ok := v.(protocol.ActionBytes); ok {
		data, _ := base64.StdEncoding.DecodeString(frame.Data)
		r.out.Write(data)
	}
}

func (r *byteRecorder) waitOutput(t *testing.T, want string) {
	t.Helper()
	deadline := time.Now().Add(3 * time.Second)
	for time.Now().Before(deadline) {
		r.mu.Lock()
		got := r.out.String()
		r.mu.Unlock()
		if strings.Contains(got, want) {
			return
		}
		time.Sleep(10 * time.Millisecond)
	}
	t.Fatalf("output never contained %q", want)
}

func startTerminal(t *testing.T) (*termDaemon, *Handler, *byteRecorder) {
	t.Helper()
	daemon := &termDaemon{}
	srv := httptest.NewServer(daemon.handler())
	t.Cleanup(srv.Close)
	rec := &byteRecorder{}
	handler := New(dockermon.NewForURL(srv.URL), rec.send, rec.sendDirect)
	params, _ := json.Marshal(map[string]any{"name": "romm", "cols": 100, "rows": 30})
	handler.Handle(context.Background(), protocol.Action{ID: "a-1", Kind: "docker.exec", Params: params})
	deadline := time.Now().Add(3 * time.Second)
	for time.Now().Before(deadline) {
		handler.mu.Lock()
		_, live := handler.sessions["a-1"]
		handler.mu.Unlock()
		if live {
			return daemon, handler, rec
		}
		time.Sleep(10 * time.Millisecond)
	}
	t.Fatal("terminal never started")
	return nil, nil, nil
}

func TestExecEchoesInputAndReportsExit(t *testing.T) {
	daemon, handler, rec := startTerminal(t)
	handler.Input(protocol.ActionInput{ID: "a-1", Data: base64.StdEncoding.EncodeToString([]byte("ls\n"))})
	rec.waitOutput(t, "$ ls\n")
	handler.Input(protocol.ActionInput{ID: "a-1", Resize: &protocol.Resize{Cols: 80, Rows: 24}})
	handler.Input(protocol.ActionInput{ID: "a-1", Data: base64.StdEncoding.EncodeToString([]byte("exit\n"))})
	res := rec.waitResult(t, "a-1")
	if !res.OK {
		t.Fatalf("exec failed: %s", res.Error)
	}
	if res.Result["exit_code"] != 0 || res.Result["bytes_in"] != int64(8) {
		t.Fatalf("result = %v", res.Result)
	}
	if out, _ := res.Result["bytes_out"].(int64); out < int64(len("$ ls\n$ exit\n")) {
		t.Fatalf("bytes_out = %v", res.Result["bytes_out"])
	}
	daemon.mu.Lock()
	defer daemon.mu.Unlock()
	if strings.Join(daemon.resizes, ",") != "h=24&w=80" {
		t.Fatalf("resizes = %v", daemon.resizes)
	}
	// A frame for a finished terminal is dropped, not a panic.
	handler.Input(protocol.ActionInput{ID: "a-1", Data: "bHMK"})
}

func TestExecCancelEndsWithResult(t *testing.T) {
	_, handler, rec := startTerminal(t)
	handler.Cancel("a-1")
	res := rec.waitResult(t, "a-1")
	if !res.OK {
		t.Fatalf("cancelled terminal must end cleanly, got %s", res.Error)
	}
	handler.mu.Lock()
	_, live := handler.sessions["a-1"]
	handler.mu.Unlock()
	if live {
		t.Fatal("session still registered after cancel")
	}
}

func TestHostActionsRefusedWithoutHostControl(t *testing.T) {
	rec := &recorder{}
	handler := New(dockermon.NewForURL("http://127.0.0.1:1"), rec.send, rec.sendDirect)
	handler.Handle(context.Background(), protocol.Action{ID: "a-2", Kind: "host.reboot"})
	res := rec.waitResult(t, "a-2")
	if res.OK || !strings.Contains(res.Error, "BIFROST_AGENT_HOST_CONTROL") {
		t.Fatalf("result = %+v", res)
	}
}

func TestHostRebootSendsResultBeforeRunning(t *testing.T) {
	rec := &recorder{}
	handler := New(dockermon.NewForURL("http://127.0.0.1:1"), rec.send, rec.sendDirect)
	handler.HostControl = true

	var calls []string
	var resultFirst bool
	ran := make(chan struct{})
	orig := runCommand
	runCommand = func(_ context.Context, name string, args ...string) ([]byte, error) {
		rec.mu.Lock()
		resultFirst = len(rec.results) == 1 && rec.results[0].ID == "a-3"
		rec.mu.Unlock()
		calls = append(calls, name+" "+strings.Join(args, " "))
		if len(calls) == 1 {
			return []byte("nsenter: failed to execute systemctl: No such file or directory"), context.DeadlineExceeded
		}
		close(ran)
		return nil, nil
	}
	defer func() { runCommand = orig }()

	handler.Handle(context.Background(), protocol.Action{ID: "a-3", Kind: "host.reboot"})
	select {
	case <-ran:
	case <-time.After(3 * time.Second):
		t.Fatal("command never ran")
	}
	if !resultFirst {
		t.Fatal("the result must be sent before the command runs")
	}
	want := []string{
		"nsenter -t 1 -m -u -i -n -p -- systemctl reboot",
		"nsenter -t 1 -m -u -i -n -p -- /sbin/reboot",
	}
	if strings.Join(calls, "|") != strings.Join(want, "|") {
		t.Fatalf("calls = %v", calls)
	}
	res := rec.waitResult(t, "a-3")
	if !res.OK || res.Result["command"] != "nsenter -t 1 -m -u -i -n -p -- systemctl reboot" {
		t.Fatalf("result = %+v", res)
	}
}
