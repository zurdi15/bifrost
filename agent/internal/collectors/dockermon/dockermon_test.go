package dockermon

import (
	"context"
	"net/http"
	"net/http/httptest"
	"sync/atomic"
	"testing"
	"time"
)

const listFixture = `[
  {
    "Id": "abc123def456abc123def456",
    "Names": ["/romm"],
    "Image": "ghcr.io/rommapp/romm:4.6",
    "State": "running",
    "Status": "Up 3 hours (healthy)",
    "Created": 1700000000,
    "Labels": {"bifrost.url": "https://romm.example", "bifrost.group": "media"},
    "Ports": [
      {"IP": "0.0.0.0", "PrivatePort": 8080, "PublicPort": 8085, "Type": "tcp"},
      {"IP": "::", "PrivatePort": 8080, "PublicPort": 8085, "Type": "tcp"}
    ]
  },
  {
    "Id": "ffff0000ffff0000",
    "Names": ["/pihole"],
    "Image": "pihole/pihole:latest",
    "State": "exited",
    "Status": "Exited (0) 2 days ago",
    "Created": 1690000000,
    "Labels": {},
    "Ports": [{"PrivatePort": 53, "Type": "udp"}]
  }
]`

func newTestClient(t *testing.T, handler http.HandlerFunc) *Client {
	server := httptest.NewServer(handler)
	t.Cleanup(server.Close)
	return NewForURL(server.URL)
}

func TestListParsesContainers(t *testing.T) {
	client := newTestClient(t, func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/containers/json" {
			t.Errorf("unexpected path %s", r.URL.Path)
		}
		if r.URL.Query().Get("all") != "1" {
			t.Error("expected all=1 (stopped containers matter)")
		}
		w.Write([]byte(listFixture))
	})

	containers, err := client.List(context.Background())
	if err != nil {
		t.Fatal(err)
	}
	if len(containers) != 2 {
		t.Fatalf("got %d containers, want 2", len(containers))
	}
	// Sorted by name: pihole first.
	pihole, romm := containers[0], containers[1]

	if romm.Name != "romm" || romm.State != "running" || romm.Health != "healthy" {
		t.Fatalf("romm parse wrong: %+v", romm)
	}
	if romm.Labels["bifrost.url"] != "https://romm.example" {
		t.Fatalf("labels lost: %+v", romm.Labels)
	}
	// Dual-stack duplicate port collapsed.
	if len(romm.Ports) != 1 || romm.Ports[0] != "8085:8080/tcp" {
		t.Fatalf("ports wrong: %v", romm.Ports)
	}

	if pihole.Health != "" || pihole.State != "exited" {
		t.Fatalf("pihole parse wrong: %+v", pihole)
	}
	if len(pihole.Ports) != 1 || pihole.Ports[0] != "53/udp" {
		t.Fatalf("unpublished port wrong: %v", pihole.Ports)
	}
}

func TestEventsStreamFiltersAndNormalizes(t *testing.T) {
	client := newTestClient(t, func(w http.ResponseWriter, r *http.Request) {
		// exec_create noise must be filtered; health_status normalized.
		w.Write([]byte(`{"Action":"exec_create: sh","id":"x","Actor":{"Attributes":{"name":"noise"}}}
{"Action":"start","id":"abc","Actor":{"Attributes":{"name":"romm","image":"ghcr.io/rommapp/romm"}}}
{"Action":"health_status: unhealthy","id":"abc","Actor":{"Attributes":{"name":"romm"}}}
`))
	})

	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	events := make(chan Event, 8)
	done := make(chan error, 1)
	go func() { done <- client.Events(ctx, events) }()

	first := <-events
	if first.Action != "start" || first.Name != "romm" || first.Image != "ghcr.io/rommapp/romm" {
		t.Fatalf("first event wrong: %+v", first)
	}
	second := <-events
	if second.Action != "health_status" {
		t.Fatalf("health_status not normalized: %+v", second)
	}
	<-done // stream ends on EOF
}

func TestAvailableFalseWhenNoDaemon(t *testing.T) {
	client := New("/nonexistent/docker.sock")
	if client.Available(context.Background()) {
		t.Fatal("expected unavailable")
	}
}

func TestListFetchesExposedPortsForHostNetwork(t *testing.T) {
	const hostNetList = `[
	  {
	    "Id": "beef0000beef0000",
	    "Names": ["/zerobyte"],
	    "Image": "ghcr.io/nicotsx/zerobyte:v0.41.0",
	    "State": "running",
	    "Status": "Up 2 hours",
	    "Created": 1700000000,
	    "Labels": {},
	    "Ports": [],
	    "HostConfig": {"NetworkMode": "host"}
	  }
	]`
	client := newTestClient(t, func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/containers/json":
			w.Write([]byte(hostNetList))
		case "/containers/beef0000beef0000/json":
			w.Write([]byte(`{"Config": {"ExposedPorts": {"4096/tcp": {}, "51820/udp": {}}}}`))
		default:
			t.Errorf("unexpected path %s", r.URL.Path)
		}
	})

	containers, err := client.List(context.Background())
	if err != nil {
		t.Fatal(err)
	}
	zerobyte := containers[0]
	if zerobyte.NetworkMode != "host" {
		t.Fatalf("network mode lost: %+v", zerobyte)
	}
	// EXPOSE'd ports stand in for published ones — the app listens on the host.
	if len(zerobyte.Ports) != 2 || zerobyte.Ports[0] != "4096/tcp" {
		t.Fatalf("exposed ports wrong: %v", zerobyte.Ports)
	}
}

func TestListReportsImageDigestOnce(t *testing.T) {
	var inspects int32
	mux := http.NewServeMux()
	mux.HandleFunc("/containers/json", func(w http.ResponseWriter, _ *http.Request) {
		_, _ = w.Write([]byte(`[{"Id":"c1","Names":["/romm"],"Image":"rommapp/romm:latest",` +
			`"ImageID":"sha256:abc","State":"running","Status":"Up"},` +
			`{"Id":"c2","Names":["/local"],"Image":"mybuild","ImageID":"sha256:def","State":"running","Status":"Up"}]`))
	})
	mux.HandleFunc("/images/sha256:abc/json", func(w http.ResponseWriter, _ *http.Request) {
		atomic.AddInt32(&inspects, 1)
		_, _ = w.Write([]byte(`{"RepoDigests":["rommapp/romm@sha256:1111"]}`))
	})
	mux.HandleFunc("/images/sha256:def/json", func(w http.ResponseWriter, _ *http.Request) {
		_, _ = w.Write([]byte(`{"RepoDigests":[]}`))
	})
	srv := httptest.NewServer(mux)
	defer srv.Close()
	client := NewForURL(srv.URL)

	for i := 0; i < 2; i++ {
		list, err := client.List(context.Background())
		if err != nil {
			t.Fatal(err)
		}
		if list[0].Name != "local" || list[0].ImageDigest != "" {
			t.Fatalf("locally built image must have no digest: %+v", list[0])
		}
		if list[1].ImageDigest != "rommapp/romm@sha256:1111" {
			t.Fatalf("digest = %q", list[1].ImageDigest)
		}
	}
	if n := atomic.LoadInt32(&inspects); n != 1 {
		t.Fatalf("image inspected %d times, want 1 (cached by image id)", n)
	}
}

func TestWaitAvailableFailsFastWithoutSocket(t *testing.T) {
	start := time.Now()
	if New("/nonexistent/docker.sock").WaitAvailable(context.Background(), time.Minute, time.Second) {
		t.Fatal("expected unavailable")
	}
	if time.Since(start) > time.Second {
		t.Fatal("a missing socket is not worth waiting for")
	}
}

func TestWaitAvailableOutlastsASlowDaemon(t *testing.T) {
	var probes int32
	client := newTestClient(t, func(w http.ResponseWriter, _ *http.Request) {
		if atomic.AddInt32(&probes, 1) < 3 {
			w.WriteHeader(http.StatusServiceUnavailable)
			return
		}
		w.WriteHeader(http.StatusOK)
	})
	if !client.WaitAvailable(context.Background(), 5*time.Second, 10*time.Millisecond) {
		t.Fatal("the daemon answered on the third probe")
	}
	if n := atomic.LoadInt32(&probes); n != 3 {
		t.Fatalf("probed %d times, want 3", n)
	}
}

func TestWaitAvailableGivesUpAfterPatience(t *testing.T) {
	client := newTestClient(t, func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusServiceUnavailable)
	})
	if client.WaitAvailable(context.Background(), 50*time.Millisecond, 10*time.Millisecond) {
		t.Fatal("expected unavailable")
	}
}
