import json

import httpx

from app.registry import candidates_for, latest_for, policies, semver, split_image, sweep
from tests.conftest import agent_headers, hello_frame
from tests.test_containers import containers_full_frame, wait_for
from tests.test_gateway import container

OP = {"X-Bifrost-Operator": "s3cret"}


def test_parse_tag_shapes():
    assert semver.parse_tag("1.2.3") == semver.TagShape(False, (1, 2, 3), None)
    assert semver.parse_tag("v1.2.3") == semver.TagShape(True, (1, 2, 3), None)
    assert semver.parse_tag("10.10.3-ls250") == semver.TagShape(False, (10, 10, 3), "ls250")
    assert semver.parse_tag("2024.10.22-7ca5933").suffix == "7ca5933"
    assert semver.parse_tag("latest") is None
    assert semver.parse_tag("stable-alpine") is None


def test_candidates_keep_the_tag_shape():
    tags = ["5.2.1", "5.3.0", "6.0.0", "v5.4.0", "5.4", "5.3.0-rc1", "5.5.0-alpine", "4.9.9"]
    found = semver.candidates("5.2.0", tags, policies.DEFAULT_IGNORE_RE)
    # v-prefixed, two-component and suffixed tags are other shapes; rc is ignored.
    assert found == {"patch": "5.2.1", "minor": "5.3.0", "major": "6.0.0"}

    suffixed = semver.candidates("10.10.3-ls250", ["10.10.7-ls260", "10.11.0", "10.10.4-ls251"])
    assert suffixed == {"patch": "10.10.7-ls260", "minor": None, "major": None}

    prefixed = semver.candidates("v1.2.3", ["1.3.0", "v1.2.4", "v2.0.0"])
    assert prefixed == {"patch": "v1.2.4", "minor": None, "major": "v2.0.0"}

    two = semver.candidates("11.3", ["11.4", "11.3.2", "12.0"])
    assert two == {"patch": None, "minor": "11.4", "major": "12.0"}


def test_tracks_cap_what_is_shown():
    found = {"patch": "5.2.1", "minor": "5.3.0", "major": "6.0.0"}
    assert semver.best_allowed(found, "major") == ("6.0.0", "major")
    assert semver.best_allowed(found, "minor") == ("5.3.0", "minor")
    assert semver.best_allowed(found, "patch") == ("5.2.1", "patch")
    assert semver.best_allowed(found, "pinned") == (None, None)
    assert semver.best_allowed({"patch": None, "minor": "5.3.0", "major": None}, "major") == (
        "5.3.0",
        "minor",
    )


def test_split_image():
    assert split_image("ghcr.io/x/y:1.2.3") == ("ghcr.io", "x/y", "1.2.3")
    assert split_image("pihole/pihole:2026.02.0") == ("docker.io", "pihole/pihole", "2026.02.0")
    assert split_image("mariadb:11.3") == ("docker.io", "library/mariadb", "11.3")
    assert split_image("nginx") == ("docker.io", "library/nginx", "latest")
    assert split_image("x/y:latest") == ("docker.io", "x/y", "latest")
    assert split_image("localhost:5000/app:1") == ("localhost:5000", "app", "1")
    assert split_image("x/y@sha256:abc") is None


def registry_responder(state: dict):
    def responder(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        state.setdefault("requests", []).append(f"{request.method} {url}")
        if url.startswith("https://ghcr.io/token"):
            return httpx.Response(200, json={"token": "anon"})
        if url.startswith("https://auth.docker.io/token"):
            return httpx.Response(200, json={"token": "hub-anon"})
        if url.startswith("https://ghcr.io/v2/z/app/tags/list"):
            assert request.headers["Authorization"] == "Bearer anon"
            if state.get("ghcr_429"):
                return httpx.Response(429)
            return httpx.Response(
                200, json={"tags": ["0.9.0", "1.1.0", "1.2.0", "2.0.0", "2.1.0-rc1", "latest"]}
            )
        if "hub.docker.com/v2/repositories/library/mariadb/tags" in url:
            return httpx.Response(
                200, json={"results": [{"name": "11.3.2"}, {"name": "11.4.0"}, {"name": "11.2.0"}]}
            )
        if "hub.docker.com/v2/repositories/library/nginx/tags" in url:
            return httpx.Response(200, json={"results": [{"name": "latest"}, {"name": "1.27.3"}]})
        if (
            request.method == "HEAD"
            and "registry-1.docker.io/v2/library/nginx/manifests/latest" in url
        ):
            assert "application/vnd.oci.image.index.v1+json" in request.headers["Accept"]
            return httpx.Response(200, headers={"Docker-Content-Digest": "sha256:newbuild"})
        return httpx.Response(404)

    return responder


def _containers():
    return [
        {**container("app", ["8000:8000/tcp"], {}), "image": "ghcr.io/z/app:1.1.0"},
        {**container("db", [], {}), "image": "mariadb:11.3.2"},
        {
            **container("web", [], {}),
            "image": "nginx:latest",
            "image_digest": "nginx@sha256:oldbuild",
        },
    ]


def test_sweep_stores_tags_digests_and_announces(client, monkeypatch):
    state: dict = {}
    monkeypatch.setattr(sweep, "transport", httpx.MockTransport(registry_responder(state)))
    bus = client.app.state.bus
    queue = bus.subscribe()
    with client.websocket_connect("/api/ws/agent", headers=agent_headers()) as ws:
        ws.send_text(hello_frame())
        node_uuid = json.loads(ws.receive_text())["node_uuid"]
        ws.send_text(containers_full_frame(1, _containers()))
        wait_for(lambda: len(client.get("/api/v1/containers").json()) == 3 or None)

        summary = client.portal.call(sweep.sweep_once, bus)
        assert summary["checked"] == 3
        assert summary["updates"] == 3

        cards = {c["name"]: c for c in client.get("/api/v1/containers").json()}
        # Default track major: the widest candidate; rc tags never count.
        assert (cards["app"]["update"], cards["app"]["update_kind"]) == ("2.0.0", "major")
        assert (cards["db"]["update"], cards["db"]["update_kind"]) == ("11.4.0", "minor")
        # A mutable tag: same tag, newer build upstream.
        assert (cards["web"]["update"], cards["web"]["update_kind"]) == ("latest", "digest")
        assert cards["web"]["image_digest"] == "nginx@sha256:oldbuild"

        assert candidates_for("ghcr.io/z/app:1.1.0", f"docker:{node_uuid}:app") == {
            "patch": None,
            "minor": "1.2.0",
            "major": "2.0.0",
            "digest": None,
        }
        # Only the running mutable tag was HEADed, versioned ones were not.
        heads = [r for r in state["requests"] if r.startswith("HEAD")]
        assert len(heads) == 1 and "nginx/manifests/latest" in heads[0]

        announced = []
        while not queue.empty():
            event = queue.get_nowait()
            if event.topic == "image.update":
                announced.append((event.data["target"], event.data["latest"], event.data["kind"]))
        assert (f"docker:{node_uuid}:app", "2.0.0", "major") in announced
        assert (f"docker:{node_uuid}:web", "latest", "digest") in announced

        # The same sweep again announces nothing new.
        client.portal.call(sweep.sweep_once, bus)
        repeats = [e for e in _drain(queue) if e.topic == "image.update"]
        assert repeats == []
    bus.unsubscribe(queue)


def _drain(queue):
    out = []
    while not queue.empty():
        out.append(queue.get_nowait())
    return out


def test_policies_shape_the_proposal(client, monkeypatch):
    state: dict = {}
    monkeypatch.setattr(sweep, "transport", httpx.MockTransport(registry_responder(state)))
    monkeypatch.setattr("app.config.settings.operator_key", "s3cret")
    with client.websocket_connect("/api/ws/agent", headers=agent_headers()) as ws:
        ws.send_text(hello_frame())
        node_uuid = json.loads(ws.receive_text())["node_uuid"]
        ws.send_text(containers_full_frame(1, _containers()))
        wait_for(lambda: len(client.get("/api/v1/containers").json()) == 3 or None)
        client.portal.call(sweep.sweep_once, client.app.state.bus)
        target = f"docker:{node_uuid}:app"

        assert (
            client.put("/api/v1/updates/policy", json={"subject": target, "track": "x"}).status_code
            == 403
        )
        bad = client.put(
            "/api/v1/updates/policy", json={"subject": target, "track": "x"}, headers=OP
        )
        assert bad.status_code == 422

        put = client.put(
            "/api/v1/updates/policy", json={"subject": target, "track": "minor"}, headers=OP
        )
        assert put.status_code == 200 and put.json()["inherited"] is False
        assert latest_for("ghcr.io/z/app:1.1.0", target) == ("1.2.0", "minor")

        # The global default applies to everything without a row.
        client.put("/api/v1/updates/policy", json={"subject": "*", "track": "patch"}, headers=OP)
        assert policies.resolve(f"docker:{node_uuid}:db") == {
            "track": "patch",
            "ignore_re": policies.DEFAULT_IGNORE_RE,
            "inherited": True,
        }
        assert latest_for("mariadb:11.3.2", f"docker:{node_uuid}:db") == (None, None)
        client.put("/api/v1/updates/policy", json={"subject": "*", "track": "pinned"}, headers=OP)
        assert latest_for("mariadb:11.3.2", f"docker:{node_uuid}:db") == (None, None)

        assert client.delete(f"/api/v1/updates/policy/{target}", headers=OP).status_code == 204
        assert client.delete(f"/api/v1/updates/policy/{target}", headers=OP).status_code == 404
        assert policies.resolve(target)["inherited"] is True
        client.delete("/api/v1/updates/policy/*", headers=OP)

        listing = {e["target"]: e for e in client.get("/api/v1/updates").json()}
        entry = listing[target]
        assert entry["current"] == "1.1.0"
        assert entry["candidates"]["major"] == "2.0.0"
        assert entry["policy"]["track"] == "major" and entry["policy"]["inherited"] is True
        assert entry["git"] is False
        assert entry["checked_at"] is not None


def test_rate_limit_stops_the_sweep_early(client, monkeypatch):
    state: dict = {"ghcr_429": True}
    monkeypatch.setattr(sweep, "transport", httpx.MockTransport(registry_responder(state)))
    with client.websocket_connect("/api/ws/agent", headers=agent_headers()) as ws:
        ws.send_text(hello_frame())
        json.loads(ws.receive_text())
        ws.send_text(containers_full_frame(1, _containers()[:2]))
        wait_for(lambda: len(client.get("/api/v1/containers").json()) == 2 or None)
        summary = client.portal.call(sweep.sweep_once, client.app.state.bus)
        # mariadb (docker.io) sorts first and was stored; ghcr hit the limit.
        assert summary["checked"] == 1
        assert sweep._backoff_once is True
        cards = {c["name"]: c for c in client.get("/api/v1/containers").json()}
        assert cards["db"]["update"] == "11.4.0"
        assert cards["app"]["update"] is None
    sweep._backoff_once = False
