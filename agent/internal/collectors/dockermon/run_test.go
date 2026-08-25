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
