package dockermon

import (
	"bufio"
	"context"
	"encoding/binary"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

// execDaemon fakes the exec endpoints: create, an upgraded start that echoes
// stdin back (framed when not tty) and exits on "exit\n", resize, inspect.
type execDaemon struct {
	mu      sync.Mutex
	created map[string]any
	resizes []string
	tty     bool
	running atomic.Bool
}

func (d *execDaemon) handler() http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("/containers/c1/exec", func(w http.ResponseWriter, r *http.Request) {
		d.mu.Lock()
		_ = json.NewDecoder(r.Body).Decode(&d.created)
		d.mu.Unlock()
		w.WriteHeader(http.StatusCreated)
		_, _ = w.Write([]byte(`{"Id":"e1"}`))
	})
	mux.HandleFunc("/exec/e1/start", func(w http.ResponseWriter, r *http.Request) {
		_, _ = io.ReadAll(r.Body)
		hijacker, ok := w.(http.Hijacker)
		if !ok {
			http.Error(w, "no hijack", 500)
			return
		}
		conn, rw, err := hijacker.Hijack()
		if err != nil {
			return
		}
		d.running.Store(true)
		_, _ = rw.WriteString("HTTP/1.1 101 UPGRADED\r\nConnection: Upgrade\r\nUpgrade: tcp\r\n\r\n")
		_ = rw.Flush()
		go func() {
			defer conn.Close()
			defer d.running.Store(false)
			reader := bufio.NewReader(conn)
			for {
				line, err := reader.ReadString('\n')
				if line != "" {
					echo := "echo:" + line
					if d.tty {
						_, _ = conn.Write([]byte(echo))
					} else {
						header := make([]byte, 8)
						header[0] = 1
						binary.BigEndian.PutUint32(header[4:], uint32(len(echo)))
						_, _ = conn.Write(append(header, echo...))
					}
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
		w.WriteHeader(http.StatusOK)
	})
	mux.HandleFunc("/exec/e1/json", func(w http.ResponseWriter, _ *http.Request) {
		_, _ = w.Write([]byte(`{"Running":` + boolString(d.running.Load()) + `,"ExitCode":7}`))
	})
	return mux
}

func boolString(b bool) string {
	if b {
		return "true"
	}
	return "false"
}

func runExec(t *testing.T, tty bool) (*execDaemon, *ExecSession, *strings.Builder, chan error) {
	t.Helper()
	daemon := &execDaemon{tty: tty}
	srv := httptest.NewServer(daemon.handler())
	t.Cleanup(srv.Close)
	client := NewForURL(srv.URL)
	session, err := client.StartExec(context.Background(), "c1", []string{"/bin/sh"}, tty, 120, 40)
	if err != nil {
		t.Fatal(err)
	}
	var mu sync.Mutex
	out := &strings.Builder{}
	done := make(chan error, 1)
	go func() {
		done <- session.Run(func(b []byte) {
			mu.Lock()
			out.Write(b)
			mu.Unlock()
		})
	}()
	return daemon, session, out, done
}

func TestExecTTYEchoResizeAndExit(t *testing.T) {
	daemon, session, out, done := runExec(t, true)
	daemon.mu.Lock()
	if daemon.created["Tty"] != true || daemon.created["AttachStdin"] != true {
		t.Fatalf("create body = %v", daemon.created)
	}
	size := daemon.created["ConsoleSize"].([]any)
	if size[0] != float64(40) || size[1] != float64(120) {
		t.Fatalf("console size = %v (want [rows cols])", size)
	}
	daemon.mu.Unlock()

	if _, err := session.Write([]byte("ls\n")); err != nil {
		t.Fatal(err)
	}
	if err := session.Resize(context.Background(), 100, 30); err != nil {
		t.Fatal(err)
	}
	if _, err := session.Write([]byte("exit\n")); err != nil {
		t.Fatal(err)
	}
	select {
	case err := <-done:
		if err != nil {
			t.Fatalf("run: %v", err)
		}
	case <-time.After(3 * time.Second):
		t.Fatal("stream did not end")
	}
	if got := out.String(); got != "echo:ls\necho:exit\n" {
		t.Fatalf("output = %q", got)
	}
	daemon.mu.Lock()
	resizes := strings.Join(daemon.resizes, ",")
	daemon.mu.Unlock()
	if resizes != "h=30&w=100" {
		t.Fatalf("resizes = %q", resizes)
	}
	code, err := session.Wait(context.Background())
	if err != nil || code != 7 {
		t.Fatalf("exit = %d, %v", code, err)
	}
	session.Close()
}

func TestExecNonTTYDemultiplexes(t *testing.T) {
	_, session, out, done := runExec(t, false)
	if _, err := session.Write([]byte("exit\n")); err != nil {
		t.Fatal(err)
	}
	select {
	case err := <-done:
		if err != nil {
			t.Fatalf("run: %v", err)
		}
	case <-time.After(3 * time.Second):
		t.Fatal("stream did not end")
	}
	if got := out.String(); got != "echo:exit\n" {
		t.Fatalf("output = %q (framing not stripped?)", got)
	}
}

func TestExecCloseEndsRun(t *testing.T) {
	_, session, _, done := runExec(t, true)
	session.Close()
	select {
	case err := <-done:
		if err != nil {
			t.Fatalf("run after close: %v", err)
		}
	case <-time.After(3 * time.Second):
		t.Fatal("run did not return after Close")
	}
}
