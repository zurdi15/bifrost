package dockermon

import (
	"context"
	"encoding/json"
	"net/http"
	"strings"
	"sync"
	"testing"
)

func TestRunHelperPullsCreatesStreamsWaitsRemoves(t *testing.T) {
	var (
		mu       sync.Mutex
		requests []string
		created  map[string]any
	)
	client := newTestClient(t, func(w http.ResponseWriter, r *http.Request) {
		mu.Lock()
		requests = append(requests, r.Method+" "+r.URL.RequestURI())
		mu.Unlock()
		switch {
		case r.URL.Path == "/images/ghcr.io/x/deploy:1.0/json":
			w.WriteHeader(http.StatusNotFound)
		case r.URL.Path == "/images/create":
			w.Write([]byte(`{"status":"Pull complete","id":"aa"}` + "\n"))
		case r.URL.Path == "/containers/create":
			mu.Lock()
			json.NewDecoder(r.Body).Decode(&created)
			mu.Unlock()
			w.WriteHeader(http.StatusCreated)
			w.Write([]byte(`{"Id":"helper1"}`))
		case r.URL.Path == "/containers/helper1/json":
			w.Write([]byte(`{"Id":"helper1","Config":{"Tty":false}}`))
		case r.URL.Path == "/containers/helper1/logs":
			w.Write(frame(1, "pulling\nHEAD abc\n"))
		case r.URL.Path == "/containers/helper1/wait":
			w.Write([]byte(`{"StatusCode":3}`))
		case r.Method == http.MethodDelete:
			w.WriteHeader(http.StatusNoContent)
		default:
			w.WriteHeader(http.StatusNoContent)
		}
	})
	var lines []string
	code, err := client.RunHelper(context.Background(), HelperSpec{
		Image:      "ghcr.io/x/deploy:1.0",
		Cmd:        []string{"sh", "-c", "true"},
		Binds:      []string{"/wd:/wd"},
		WorkingDir: "/wd",
		User:       "1000:1000",
		Env:        []string{"HOME=/tmp"},
	}, func(line string) { lines = append(lines, line) })
	if err != nil {
		t.Fatal(err)
	}
	if code != 3 {
		t.Fatalf("exit code = %d", code)
	}
	if strings.Join(lines, "|") != "pulling ghcr.io/x/deploy:1.0|layer aa: Pull complete|pulling|HEAD abc" {
		t.Fatalf("lines = %q", lines)
	}
	if created["WorkingDir"] != "/wd" || created["User"] != "1000:1000" {
		t.Fatalf("create body: %v", created)
	}
	binds := created["HostConfig"].(map[string]any)["Binds"].([]any)
	if len(binds) != 1 || binds[0] != "/wd:/wd" {
		t.Fatalf("binds: %v", binds)
	}
	joined := strings.Join(requests, "\n")
	for _, want := range []string{
		"GET /images/ghcr.io%2Fx%2Fdeploy:1.0/json",
		"POST /images/create?fromImage=ghcr.io%2Fx%2Fdeploy&tag=1.0",
		"POST /containers/create",
		"POST /containers/helper1/start",
		"GET /containers/helper1/logs?follow=1&stderr=1&stdout=1",
		"POST /containers/helper1/wait",
		"DELETE /containers/helper1?force=1",
	} {
		if !strings.Contains(joined, want) {
			t.Fatalf("missing %q in:\n%s", want, joined)
		}
	}
	if !strings.HasSuffix(strings.TrimSpace(joined), "DELETE /containers/helper1?force=1") {
		t.Fatalf("the helper must be removed last:\n%s", joined)
	}
}

func TestRunHelperRemovesOnCreateFailure(t *testing.T) {
	var requests []string
	client := newTestClient(t, func(w http.ResponseWriter, r *http.Request) {
		requests = append(requests, r.Method+" "+r.URL.Path)
		switch {
		case strings.HasPrefix(r.URL.Path, "/images/") && strings.HasSuffix(r.URL.Path, "/json"):
			w.WriteHeader(http.StatusOK)
		case r.URL.Path == "/containers/create":
			w.WriteHeader(http.StatusCreated)
			w.Write([]byte(`{"Id":"h2"}`))
		case strings.HasSuffix(r.URL.Path, "/start"):
			w.WriteHeader(http.StatusInternalServerError)
			w.Write([]byte(`{"message":"oci runtime error"}`))
		default:
			w.WriteHeader(http.StatusNoContent)
		}
	})
	_, err := client.RunHelper(context.Background(), HelperSpec{Image: "x"}, func(string) {})
	if err == nil || !strings.Contains(err.Error(), "oci runtime error") {
		t.Fatalf("start error must surface: %v", err)
	}
	if last := requests[len(requests)-1]; last != "DELETE /containers/h2" {
		t.Fatalf("helper must be removed after a failed start, last request %q", last)
	}
}

func TestSweepHelpersRemovesOnlyAbandonedOnes(t *testing.T) {
	var (
		mu      sync.Mutex
		filters string
		removed []string
	)
	client := newTestClient(t, func(w http.ResponseWriter, r *http.Request) {
		mu.Lock()
		defer mu.Unlock()
		switch {
		case r.Method == http.MethodGet && r.URL.Path == "/containers/json":
			filters = r.URL.Query().Get("filters")
			w.Write([]byte(`[
				{"Id":"stuck","Names":["/bifrost-helper-1"],"State":"created"},
				{"Id":"done","Names":["/bifrost-helper-2"],"State":"exited"},
				{"Id":"deploying","Names":["/bifrost-helper-3"],"State":"running"},
				{"Id":"mine","Names":["/bifrost-helper-4"],"State":"created"}
			]`))
		case r.Method == http.MethodDelete:
			removed = append(removed, r.URL.RequestURI())
			w.WriteHeader(http.StatusNoContent)
		default:
			t.Errorf("unexpected %s %s", r.Method, r.URL.Path)
		}
	})
	client.trackHelper("bifrost-helper-4")

	n, err := client.SweepHelpers(context.Background())
	if err != nil {
		t.Fatal(err)
	}
	mu.Lock()
	defer mu.Unlock()
	if filters != `{"label":["bifrost.helper=true"]}` {
		t.Fatalf("the daemon must filter by label, got filters=%q", filters)
	}
	// Running (a deploy that outlived its agent) and in-flight helpers stay.
	if n != 2 || strings.Join(removed, ",") != "/containers/stuck?force=1,/containers/done?force=1" {
		t.Fatalf("removed %d: %v", n, removed)
	}
}

func TestSweepHelpersKeepsGoingPastAFailedRemove(t *testing.T) {
	client := newTestClient(t, func(w http.ResponseWriter, r *http.Request) {
		switch {
		case r.Method == http.MethodGet:
			w.Write([]byte(`[{"Id":"wedged","State":"dead"},{"Id":"gone","State":"exited"}]`))
		case r.URL.Path == "/containers/wedged":
			w.WriteHeader(http.StatusInternalServerError)
			w.Write([]byte(`{"message":"device or resource busy"}`))
		default:
			w.WriteHeader(http.StatusNoContent)
		}
	})
	n, err := client.SweepHelpers(context.Background())
	if n != 1 {
		t.Fatalf("removed %d, want the one that could go", n)
	}
	if err == nil || !strings.Contains(err.Error(), "device or resource busy") {
		t.Fatalf("the failed remove must surface: %v", err)
	}
}

func TestRunHelperShieldsItsHelperFromTheSweepUntilDone(t *testing.T) {
	var (
		client      *Client
		shielded    bool
		createdName string
	)
	client = newTestClient(t, func(w http.ResponseWriter, r *http.Request) {
		switch {
		case strings.HasPrefix(r.URL.Path, "/images/"):
			w.WriteHeader(http.StatusOK)
		case r.URL.Path == "/containers/create":
			createdName = r.URL.Query().Get("name")
			shielded = client.helperActive([]string{"/" + createdName})
			w.WriteHeader(http.StatusCreated)
			w.Write([]byte(`{"Id":"h3"}`))
		case strings.HasSuffix(r.URL.Path, "/start"):
			w.WriteHeader(http.StatusInternalServerError)
			w.Write([]byte(`{"message":"boom"}`))
		default:
			w.WriteHeader(http.StatusNoContent)
		}
	})
	_, _ = client.RunHelper(context.Background(), HelperSpec{Image: "x"}, func(string) {})
	if !shielded {
		t.Fatal("a helper being created must already be shielded from the sweep")
	}
	if client.helperActive([]string{"/" + createdName}) {
		t.Fatal("a finished run must hand its helper over to the sweep")
	}
}
