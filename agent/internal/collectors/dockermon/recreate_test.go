package dockermon

import (
	"context"
	"encoding/json"
	"net/http"
	"strings"
	"testing"
)

const recreateFixture = `{
  "Id": "abc123def456abc123def456",
  "Name": "/romm",
  "Config": {"Image": "rommapp/romm:5.2.0", "Hostname": "abc123def456", "Env": ["A=1"], "Labels": {"x": "y"}},
  "HostConfig": {"Binds": ["/srv/romm:/romm/config"], "RestartPolicy": {"Name": "always"}},
  "NetworkSettings": {"Networks": {"caddy_net": {"Aliases": ["abc123def456", "romm"], "IPAddress": "172.18.0.5"}}}
}`

type recreateDaemon struct {
	failStart bool
	requests  []string
	created   map[string]any
	createURL string
}

func (d *recreateDaemon) handler(w http.ResponseWriter, r *http.Request) {
	d.requests = append(d.requests, r.Method+" "+r.URL.RequestURI())
	switch {
	case r.URL.Path == "/containers/romm/json", r.URL.Path == "/containers/abc123def456abc123def456/json":
		w.Write([]byte(recreateFixture))
	case r.URL.Path == "/images/create":
		w.Write([]byte(`{"status":"Pull complete","id":"aa"}` + "\n"))
	case r.URL.Path == "/containers/create":
		d.createURL = r.URL.RequestURI()
		json.NewDecoder(r.Body).Decode(&d.created)
		w.WriteHeader(http.StatusCreated)
		w.Write([]byte(`{"Id":"new1"}`))
	case r.URL.Path == "/containers/new1/start" && d.failStart:
		w.WriteHeader(http.StatusInternalServerError)
		w.Write([]byte(`{"message":"port is already allocated"}`))
	default:
		w.WriteHeader(http.StatusNoContent)
	}
}

func TestRecreateSwapsAndRemovesOld(t *testing.T) {
	daemon := &recreateDaemon{}
	client := newTestClient(t, daemon.handler)
	var log []string
	newID, err := client.Recreate(context.Background(), "romm", "rommapp/romm:5.3.0",
		func(line string) { log = append(log, line) })
	if err != nil {
		t.Fatal(err)
	}
	if newID != "new1" {
		t.Fatalf("new id = %s", newID)
	}
	if daemon.createURL != "/containers/create?name=romm" {
		t.Fatalf("create url = %s", daemon.createURL)
	}
	if daemon.created["Image"] != "rommapp/romm:5.3.0" {
		t.Fatalf("image not replaced: %v", daemon.created["Image"])
	}
	if _, kept := daemon.created["Hostname"]; kept {
		t.Fatal("a generated hostname must be dropped")
	}
	if daemon.created["HostConfig"].(map[string]any)["RestartPolicy"] == nil {
		t.Fatal("host config must be carried over")
	}
	endpoints := daemon.created["NetworkingConfig"].(map[string]any)["EndpointsConfig"].(map[string]any)
	aliases := endpoints["caddy_net"].(map[string]any)["Aliases"].([]any)
	if len(aliases) != 1 || aliases[0] != "romm" {
		t.Fatalf("old-id alias must be dropped: %v", aliases)
	}
	joined := strings.Join(daemon.requests, "\n")
	for _, want := range []string{
		"POST /images/create?fromImage=rommapp%2Fromm&tag=5.3.0",
		"POST /containers/abc123def456abc123def456/stop?t=10",
		"POST /containers/abc123def456abc123def456/rename?name=romm-old-",
		"POST /containers/create?name=romm",
		"POST /containers/new1/start",
		"DELETE /containers/abc123def456abc123def456?force=1",
	} {
		if !strings.Contains(joined, want) {
			t.Fatalf("missing %q in:\n%s", want, joined)
		}
	}
	if len(log) == 0 || !strings.HasPrefix(log[0], "pulling ") {
		t.Fatalf("steps must be logged: %v", log)
	}
}

func TestRecreateRollsBackWhenNewContainerFailsToStart(t *testing.T) {
	daemon := &recreateDaemon{failStart: true}
	client := newTestClient(t, daemon.handler)
	_, err := client.Recreate(context.Background(), "romm", "", func(string) {})
	if err == nil || !strings.Contains(err.Error(), "port is already allocated") {
		t.Fatalf("start error must surface: %v", err)
	}
	if daemon.created["Image"] != "rommapp/romm:5.2.0" {
		t.Fatalf("empty image must mean the current one, got %v", daemon.created["Image"])
	}
	joined := strings.Join(daemon.requests, "\n")
	tail := joined[strings.Index(joined, "POST /containers/new1/start"):]
	for _, want := range []string{
		"DELETE /containers/new1?force=1",
		"POST /containers/abc123def456abc123def456/rename?name=romm",
		"POST /containers/abc123def456abc123def456/start",
	} {
		if !strings.Contains(tail, want) {
			t.Fatalf("rollback step %q missing in:\n%s", want, tail)
		}
	}
	if strings.Contains(tail, "DELETE /containers/abc123def456abc123def456") {
		t.Fatal("the old container must survive a failed swap")
	}
}
