package control

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"syscall"
	"testing"

	"github.com/zurdi15/bifrost/agent/internal/collectors/dockermon"
)

// deployDaemon fakes the daemon calls a helper run makes: image present,
// create → h1, logs from `output`, wait → `exit`.
type deployDaemon struct {
	output   string
	exit     int
	mu       sync.Mutex
	created  map[string]any
	requests []string
}

func (d *deployDaemon) handler() http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		d.mu.Lock()
		d.requests = append(d.requests, r.Method+" "+r.URL.RequestURI())
		d.mu.Unlock()
		switch {
		case strings.HasPrefix(r.URL.Path, "/images/"):
			w.WriteHeader(http.StatusOK)
		case r.URL.Path == "/containers/create":
			d.mu.Lock()
			json.NewDecoder(r.Body).Decode(&d.created)
			d.mu.Unlock()
			w.WriteHeader(http.StatusCreated)
			w.Write([]byte(`{"Id":"h1"}`))
		case r.URL.Path == "/containers/h1/json":
			w.Write([]byte(`{"Id":"h1","Config":{"Tty":false}}`))
		case r.URL.Path == "/containers/h1/logs":
			w.Write(frame(d.output))
		case r.URL.Path == "/containers/h1/wait":
			fmt.Fprintf(w, `{"StatusCode":%d}`, d.exit)
		case r.URL.Path == "/containers/romm/json", r.URL.Path == "/containers/abc123def456/json":
			w.Write([]byte(inspectJSON))
		default:
			w.WriteHeader(http.StatusNoContent)
		}
	}
}

func newDeployHandler(t *testing.T, daemon *deployDaemon) (*Handler, *recorder, string) {
	t.Helper()
	server := httptest.NewServer(daemon.handler())
	t.Cleanup(server.Close)
	rec := &recorder{}
	h := New(dockermon.NewForURL(server.URL), rec.send, rec.sendDirect)
	h.HostRoot = t.TempDir()
	h.DeployImage = "ghcr.io/x/deploy:9.9"
	wd := "/home/x/repo/docker/bifrost"
	if err := os.MkdirAll(filepath.Join(h.HostRoot, wd), 0o755); err != nil {
		t.Fatal(err)
	}
	return h, rec, wd
}

func TestComposeDeployRunsHelperWithProjectMounts(t *testing.T) {
	daemon := &deployDaemon{output: "Pulling bifrost-hub\nHEAD abcdef1\n"}
	h, rec, wd := newDeployHandler(t, daemon)
	h.Handle(context.Background(), action("a-1", "compose.deploy", map[string]any{
		"working_dir":  wd,
		"config_files": []string{wd + "/docker-compose.hub.yml"},
		"service":      "bifrost-hub",
		"pull":         true,
	}))
	res := rec.waitResult(t, "a-1")
	if !res.OK || res.Error != "" {
		t.Fatalf("deploy failed: %+v", res)
	}
	if res.Result["head"] != "abcdef1" || res.Result["exit_code"] != 0 {
		t.Fatalf("result = %v", res.Result)
	}
	if !strings.Contains(rec.logText(), "Pulling bifrost-hub") {
		t.Fatalf("helper output must be relayed: %q", rec.logText())
	}
	daemon.mu.Lock()
	defer daemon.mu.Unlock()
	created := daemon.created
	if created["Image"] != "ghcr.io/x/deploy:9.9" || created["WorkingDir"] != wd {
		t.Fatalf("create body: %v", created)
	}
	binds := fmt.Sprint(created["HostConfig"].(map[string]any)["Binds"])
	if !strings.Contains(binds, "/var/run/docker.sock:/var/run/docker.sock") ||
		!strings.Contains(binds, wd+":"+wd) {
		t.Fatalf("binds = %s", binds)
	}
	st, _ := os.Stat(filepath.Join(h.HostRoot, wd))
	stat := st.Sys().(*syscall.Stat_t)
	if created["User"] != fmt.Sprintf("%d:%d", stat.Uid, stat.Gid) {
		t.Fatalf("user = %v", created["User"])
	}
	cmd := created["Cmd"].([]any)
	script := cmd[2].(string)
	want := "docker compose -f '" + wd + "/docker-compose.hub.yml' up -d --pull always 'bifrost-hub'"
	if !strings.Contains(script, want) || !strings.Contains(script, "git pull --ff-only") ||
		!strings.Contains(script, "exit 3") {
		t.Fatalf("script = %s", script)
	}
	if env := fmt.Sprint(created["Env"]); !strings.Contains(env, "HOME=/tmp/home") ||
		!strings.Contains(env, "GIT_SSH_COMMAND=ssh -o StrictHostKeyChecking=accept-new") {
		t.Fatalf("env = %v", created["Env"])
	}
}

func TestComposeDeployDirtyTreeMapsExit3(t *testing.T) {
	daemon := &deployDaemon{output: " M docker/caddy/Caddyfile\nworking tree has local changes\n", exit: 3}
	h, rec, wd := newDeployHandler(t, daemon)
	h.Handle(context.Background(), action("a-1", "compose.deploy", map[string]any{"working_dir": wd}))
	res := rec.waitResult(t, "a-1")
	if res.OK || !strings.Contains(res.Error, "local changes") {
		t.Fatalf("expected the dirty-tree error, got %+v", res)
	}
	daemon2 := &deployDaemon{exit: 1}
	h2, rec2, wd2 := newDeployHandler(t, daemon2)
	h2.Handle(context.Background(), action("a-2", "compose.deploy", map[string]any{"working_dir": wd2}))
	if res := rec2.waitResult(t, "a-2"); res.OK || res.Error != "helper exited 1" {
		t.Fatalf("expected helper exited 1, got %+v", res)
	}
	h2.Handle(context.Background(), action("a-3", "compose.deploy", nil))
	if res := rec2.waitResult(t, "a-3"); res.OK || res.Error != "working_dir required" {
		t.Fatalf("expected working_dir required, got %+v", res)
	}
}

func TestHostRepoParsesStatus(t *testing.T) {
	daemon := &deployDaemon{output: " M docker/caddy/Caddyfile\n?? notes.txt\nHEAD 1234567\nBRANCH main\n"}
	h, rec, wd := newDeployHandler(t, daemon)
	h.Handle(context.Background(), action("s-1", "host.repo", map[string]any{"working_dir": wd}))
	res := rec.waitResult(t, "s-1")
	if !res.OK {
		t.Fatalf("host.repo failed: %+v", res)
	}
	if res.Result["dirty"] != true || res.Result["head"] != "1234567" || res.Result["branch"] != "main" {
		t.Fatalf("result = %v", res.Result)
	}
	if changes := fmt.Sprint(res.Result["changes"]); changes != "[ M docker/caddy/Caddyfile ?? notes.txt]" {
		t.Fatalf("changes = %s", changes)
	}
	clean := &deployDaemon{output: "HEAD 1234567\nBRANCH main\n"}
	h2, rec2, wd2 := newDeployHandler(t, clean)
	h2.Handle(context.Background(), action("s-2", "host.repo", map[string]any{"working_dir": wd2}))
	if res := rec2.waitResult(t, "s-2"); !res.OK || res.Result["dirty"] != false {
		t.Fatalf("clean tree: %+v", res)
	}
}

func TestDeployImageFor(t *testing.T) {
	for version, want := range map[string]string{
		"dev":     DefaultDeployImage + ":latest",
		"":        DefaultDeployImage + ":latest",
		"v0.34.0": DefaultDeployImage + ":0.34.0",
		"0.34.0":  DefaultDeployImage + ":0.34.0",
	} {
		if got := DeployImageFor(version); got != want {
			t.Fatalf("%q → %q, want %q", version, got, want)
		}
	}
}

func TestRecreateDispatch(t *testing.T) {
	daemon := &fakeDaemon{}
	h, rec := newHandler(t, daemon)
	h.Handle(context.Background(), action("a-1", "docker.recreate", map[string]any{
		"name": "romm", "image": "ghcr.io/x/y:2.0",
	}))
	res := rec.waitResult(t, "a-1")
	if res.OK {
		// The generic fake answers 204 to create (no id) → recreate must
		// report the failure, never claim success.
		t.Fatalf("fake daemon cannot create; expected failure, got %+v", res)
	}
	if !strings.Contains(res.Error, "create") {
		t.Fatalf("error must name the failing step: %s", res.Error)
	}
}

func TestCredentialBindsMountOnlyWhatExists(t *testing.T) {
	root := t.TempDir()
	if err := os.MkdirAll(filepath.Join(root, "etc"), 0o755); err != nil {
		t.Fatal(err)
	}
	passwd := "root:x:0:0:root:/root:/bin/sh\npi:x:1000:1000::/home/pi:/bin/bash\n"
	if err := os.WriteFile(filepath.Join(root, "etc/passwd"), []byte(passwd), 0o644); err != nil {
		t.Fatal(err)
	}
	if err := os.MkdirAll(filepath.Join(root, "home/pi/.ssh"), 0o700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(root, "home/pi/.gitconfig"), []byte("[user]\n"), 0o644); err != nil {
		t.Fatal(err)
	}
	got := fmt.Sprint(credentialBinds(root, "1000:1000"))
	want := "[/home/pi/.ssh:/tmp/home/.ssh:ro /home/pi/.gitconfig:/tmp/home/.gitconfig:ro]"
	if got != want {
		t.Fatalf("binds = %s, want %s", got, want)
	}
	if binds := credentialBinds(root, "4242:4242"); binds != nil {
		t.Fatalf("unknown uid must mount nothing, got %v", binds)
	}
	if binds := credentialBinds(root, ""); binds != nil {
		t.Fatalf("unknown owner must mount nothing, got %v", binds)
	}
}

func TestParseRepoOutputIgnoresHelperChatter(t *testing.T) {
	head, branch, changes := parseRepoOutput([]string{
		"pulling ghcr.io/zurdi15/bifrost-deploy:latest",
		"layer 3f2a: Downloading 40%",
		" M docker/caddy/Caddyfile",
		"?? docker/caddy/local.env",
		"HEAD abc123",
		"BRANCH main",
	})
	if head != "abc123" || branch != "main" {
		t.Fatalf("head=%q branch=%q", head, branch)
	}
	if fmt.Sprint(changes) != "[ M docker/caddy/Caddyfile ?? docker/caddy/local.env]" {
		t.Fatalf("changes = %v", changes)
	}
}
