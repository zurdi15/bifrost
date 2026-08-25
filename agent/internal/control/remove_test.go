package control

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"github.com/zurdi15/bifrost/agent/internal/collectors/dockermon"
	"github.com/zurdi15/bifrost/agent/internal/protocol"
)

func TestDockerRemoveForcesRemovalAndKeepsVolumes(t *testing.T) {
	var removed string
	mux := http.NewServeMux()
	mux.HandleFunc("/containers/abc123/json", func(w http.ResponseWriter, _ *http.Request) {
		_, _ = w.Write([]byte(`{"Id":"abc123","Name":"/romm","Config":{},"HostConfig":{}}`))
	})
	mux.HandleFunc("/containers/abc123", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodDelete {
			w.WriteHeader(http.StatusMethodNotAllowed)
			return
		}
		removed = r.URL.RawQuery
		w.WriteHeader(http.StatusNoContent)
	})
	srv := httptest.NewServer(mux)
	defer srv.Close()

	results := make(chan *protocol.ActionResult, 1)
	handler := New(dockermon.NewForURL(srv.URL),
		func(msg protocol.Sequenced) { results <- msg.(*protocol.ActionResult) },
		func(any) {},
	)
	params, _ := json.Marshal(map[string]any{"container_id": "abc123", "name": "romm"})
	handler.Handle(context.Background(), protocol.Action{ID: "a-9", Kind: "docker.remove", Params: params})

	select {
	case res := <-results:
		if !res.OK {
			t.Fatalf("remove failed: %s", res.Error)
		}
	case <-time.After(5 * time.Second):
		t.Fatal("no result")
	}
	if removed != "force=1" && removed != "force=true" {
		t.Fatalf("expected a forced removal without volume deletion, query = %q", removed)
	}
}
