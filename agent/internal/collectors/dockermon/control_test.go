package dockermon

import (
	"context"
	"encoding/binary"
	"errors"
	"net/http"
	"strings"
	"testing"
	"time"
)

const inspectFixture = `{
  "Id": "abc123def456abc123def456",
  "Image": "sha256:deadbeef",
  "Created": "2026-08-20T10:00:00.123456789Z",
  "Config": {
    "Image": "ghcr.io/rommapp/romm:5.2.0",
    "Env": ["DB_PASSWD=hunter2", "TZ=Europe/Madrid"],
    "Labels": {"com.docker.compose.service": "romm"},
    "Cmd": ["uvicorn"],
    "Entrypoint": ["/init"],
    "User": "1000",
    "Tty": false,
    "ExposedPorts": {"8080/tcp": {}, "9090/tcp": {}}
  },
  "HostConfig": {
    "NetworkMode": "bridge",
    "RestartPolicy": {"Name": "on-failure", "MaximumRetryCount": 3},
    "PortBindings": {"8080/tcp": [{"HostIp": "0.0.0.0", "HostPort": "8085"}]}
  },
  "Mounts": [
    {"Source": "/srv/romm", "Destination": "/romm/config", "Mode": "", "RW": true},
    {"Source": "/mnt/media", "Destination": "/romm/library", "Mode": "ro", "RW": false}
  ]
}`

func TestLifecycleVerbsAndStatusMapping(t *testing.T) {
	var got []string
	client := newTestClient(t, func(w http.ResponseWriter, r *http.Request) {
		got = append(got, r.Method+" "+r.URL.RequestURI())
		switch {
		case strings.Contains(r.URL.Path, "/missing/"):
			w.WriteHeader(http.StatusNotFound)
			w.Write([]byte(`{"message":"No such container: missing"}`))
		case strings.HasSuffix(r.URL.Path, "/kill"):
			w.WriteHeader(http.StatusConflict)
			w.Write([]byte(`{"message":"Container abc is not running"}`))
		case strings.HasSuffix(r.URL.Path, "/start"):
			w.WriteHeader(http.StatusNotModified) // already running
		default:
			w.WriteHeader(http.StatusNoContent)
		}
	})
	ctx := context.Background()
	if err := client.Start(ctx, "abc"); err != nil {
		t.Fatalf("304 must count as success: %v", err)
	}
	if err := client.Stop(ctx, "abc", 20); err != nil {
		t.Fatal(err)
	}
	if err := client.Restart(ctx, "abc", 0); err != nil {
		t.Fatal(err)
	}
	if err := client.Pause(ctx, "abc"); err != nil {
		t.Fatal(err)
	}
	if err := client.Unpause(ctx, "abc"); err != nil {
		t.Fatal(err)
	}
	err := client.Kill(ctx, "abc")
	if err == nil || !strings.Contains(err.Error(), "not running") {
		t.Fatalf("daemon message must surface: %v", err)
	}
	if err := client.Stop(ctx, "missing", 0); !errors.Is(err, ErrNotFound) {
		t.Fatalf("404 must map to ErrNotFound, got %v", err)
	}
	want := []string{
		"POST /containers/abc/start",
		"POST /containers/abc/stop?t=20",
		"POST /containers/abc/restart",
		"POST /containers/abc/pause",
		"POST /containers/abc/unpause",
		"POST /containers/abc/kill",
		"POST /containers/missing/stop",
	}
	if strings.Join(got, "\n") != strings.Join(want, "\n") {
		t.Fatalf("requests:\n%s\nwant:\n%s", strings.Join(got, "\n"), strings.Join(want, "\n"))
	}
}

func TestInspectTrimsAndFormats(t *testing.T) {
	client := newTestClient(t, func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/containers/romm/json" {
			t.Errorf("unexpected path %s", r.URL.Path)
		}
		w.Write([]byte(inspectFixture))
	})
	info, err := client.Inspect(context.Background(), "romm")
	if err != nil {
		t.Fatal(err)
	}
	if info.ID != "abc123def456abc123def456" || info.Image != "ghcr.io/rommapp/romm:5.2.0" {
		t.Fatalf("identity wrong: %+v", info)
	}
	if info.Created != 1787220000 {
		t.Fatalf("created = %d, want epoch seconds", info.Created)
	}
	if info.RestartPolicy != "on-failure:3" || info.NetworkMode != "bridge" || !strings.Contains(info.User, "1000") {
		t.Fatalf("host config wrong: %+v", info)
	}
	if len(info.Ports) != 2 || info.Ports[0] != "8085:8080/tcp" || info.Ports[1] != "9090/tcp" {
		t.Fatalf("ports = %v", info.Ports)
	}
	if len(info.Mounts) != 2 || info.Mounts[0].Mode != "rw" || info.Mounts[1].Mode != "ro" {
		t.Fatalf("mounts = %+v", info.Mounts)
	}

	m := info.ToMap()
	env := m["env"].([]map[string]string)
	if env[0]["name"] != "DB_PASSWD" || env[0]["value"] != "hunter2" {
		t.Fatalf("env not split: %v", env)
	}
	if m["tty"] != false || m["image_id"] != "sha256:deadbeef" {
		t.Fatalf("map wrong: %v", m)
	}
}

func TestResolveIDAcceptsNames(t *testing.T) {
	client := newTestClient(t, func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/containers/romm/json" || r.URL.Path == "/containers/abc123/json" {
			w.Write([]byte(inspectFixture))
			return
		}
		w.WriteHeader(http.StatusNotFound)
		w.Write([]byte(`{"message":"No such container"}`))
	})
	ctx := context.Background()
	for _, ref := range []string{"romm", "abc123"} {
		id, err := client.ResolveID(ctx, ref)
		if err != nil || id != "abc123def456abc123def456" {
			t.Fatalf("ResolveID(%q) = %q, %v", ref, id, err)
		}
	}
	if _, err := client.ResolveID(ctx, "nope"); !errors.Is(err, ErrNotFound) {
		t.Fatalf("expected ErrNotFound, got %v", err)
	}
}

func TestSplitImageRef(t *testing.T) {
	cases := map[string][2]string{
		"nginx":                         {"nginx", "latest"},
		"ghcr.io/x/y:1.2":               {"ghcr.io/x/y", "1.2"},
		"localhost:5000/app":            {"localhost:5000/app", "latest"},
		"localhost:5000/app:v3":         {"localhost:5000/app", "v3"},
		"ghcr.io/x/y@sha256:abcdef":     {"ghcr.io/x/y@sha256:abcdef", ""},
		"ghcr.io/x/y:1.2@sha256:abcdef": {"ghcr.io/x/y:1.2@sha256:abcdef", ""},
	}
	for ref, want := range cases {
		image, tag := SplitImageRef(ref)
		if image != want[0] || tag != want[1] {
			t.Errorf("SplitImageRef(%q) = %q,%q want %q,%q", ref, image, tag, want[0], want[1])
		}
	}
}

func TestPullProgressLinesAndErrors(t *testing.T) {
	client := newTestClient(t, func(w http.ResponseWriter, r *http.Request) {
		q := r.URL.Query()
		if r.URL.Path != "/images/create" || q.Get("fromImage") != "ghcr.io/x/y" || q.Get("tag") != "1.2" {
			t.Errorf("unexpected request %s", r.URL.RequestURI())
		}
		w.Write([]byte(`{"status":"Pulling from x/y","id":"1.2"}
{"status":"Downloading","id":"3f2a","progressDetail":{"current":10,"total":100}}
{"status":"Downloading","id":"3f2a","progressDetail":{"current":15,"total":100}}
{"status":"Downloading","id":"3f2a","progressDetail":{"current":50,"total":100}}
{"status":"Pull complete","id":"3f2a"}
{"status":"Status: Downloaded newer image for ghcr.io/x/y:1.2"}
`))
	})
	var lines []string
	err := client.Pull(context.Background(), "ghcr.io/x/y:1.2", func(l string) { lines = append(lines, l) })
	if err != nil {
		t.Fatal(err)
	}
	want := []string{
		"layer 1.2: Pulling from x/y",
		"layer 3f2a: Downloading 10%",
		"layer 3f2a: Downloading 50%",
		"layer 3f2a: Pull complete",
		"Status: Downloaded newer image for ghcr.io/x/y:1.2",
	}
	if strings.Join(lines, "|") != strings.Join(want, "|") {
		t.Fatalf("lines = %q", lines)
	}

	failing := newTestClient(t, func(w http.ResponseWriter, r *http.Request) {
		w.Write([]byte(`{"status":"Pulling from x/y"}
{"error":"manifest unknown","errorDetail":{"message":"manifest unknown"}}
`))
	})
	err = failing.Pull(context.Background(), "ghcr.io/x/y:9", nil)
	if err == nil || !strings.Contains(err.Error(), "manifest unknown") {
		t.Fatalf("expected stream error, got %v", err)
	}
}

func frame(stream byte, text string) []byte {
	header := make([]byte, 8)
	header[0] = stream
	binary.BigEndian.PutUint32(header[4:], uint32(len(text)))
	return append(header, text...)
}

func TestLogsDemuxesAndSplitsLines(t *testing.T) {
	client := newTestClient(t, func(w http.ResponseWriter, r *http.Request) {
		switch {
		case strings.HasSuffix(r.URL.Path, "/json"):
			w.Write([]byte(inspectFixture)) // Tty: false → multiplexed
		case strings.HasSuffix(r.URL.Path, "/logs"):
			q := r.URL.Query()
			if q.Get("follow") != "1" || q.Get("tail") != "50" || q.Get("stderr") != "1" {
				t.Errorf("unexpected query %s", r.URL.RawQuery)
			}
			// A line split across two frames, an stderr line, and a trailing
			// partial line that only flushes at EOF.
			w.Write(frame(1, "hello "))
			w.Write(frame(1, "world\nsecond\n"))
			w.Write(frame(2, "oops\n"))
			w.Write(frame(1, "tail without newline"))
		}
	})
	var lines []string
	err := client.Logs(context.Background(), "romm", 50, func(l string) { lines = append(lines, l) })
	if err != nil {
		t.Fatal(err)
	}
	want := "hello world|second|oops|tail without newline"
	if strings.Join(lines, "|") != want {
		t.Fatalf("lines = %q", lines)
	}
}

func TestLogsRawWhenTtyAndCancel(t *testing.T) {
	release := make(chan struct{})
	client := newTestClient(t, func(w http.ResponseWriter, r *http.Request) {
		switch {
		case strings.HasSuffix(r.URL.Path, "/json"):
			w.Write([]byte(strings.Replace(inspectFixture, `"Tty": false`, `"Tty": true`, 1)))
		case strings.HasSuffix(r.URL.Path, "/logs"):
			w.Write([]byte("raw line\n"))
			w.(http.Flusher).Flush()
			<-release // hold the stream open until the test cancels
		}
	})
	ctx, cancel := context.WithCancel(context.Background())
	var lines []string
	done := make(chan error, 1)
	go func() {
		done <- client.Logs(ctx, "romm", 0, func(l string) { lines = append(lines, l) })
	}()
	deadline := time.Now().Add(2 * time.Second)
	for len(lines) == 0 && time.Now().Before(deadline) {
		time.Sleep(10 * time.Millisecond)
	}
	cancel()
	err := <-done
	close(release)
	if !errors.Is(err, context.Canceled) {
		t.Fatalf("expected context.Canceled, got %v", err)
	}
	if len(lines) != 1 || lines[0] != "raw line" {
		t.Fatalf("lines = %q", lines)
	}
}
