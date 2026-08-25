from app.gitops import files

DEPLOYMENT = """apiVersion: apps/v1
kind: Deployment
metadata:
  name: romm-db
  namespace: apps
spec:
  replicas: 1
  template:
    spec:
      containers:
      - name: mariadb
        image: mariadb:11.3.2
---
apiVersion: apps/v1
kind: Deployment
metadata:
  name: romm
  namespace: apps
spec:
  template:
    spec:
      initContainers:
      - name: wait
        image: busybox:1.36
      containers:
      - name: romm
        image: "rommapp/romm:5.2.0"
      volumes:
      - name: data
"""

COMPOSE = """services:
  bifrost-hub:
    image: ghcr.io/zurdi15/bifrost-hub:0.33.1
    ports: ["8000:8000"]
  bifrost-agent:
    image: 'ghcr.io/zurdi15/bifrost-agent:0.33.1'
"""


def test_find_images_across_docs_and_containers():
    found = files.find_images(DEPLOYMENT, "k8s")
    assert [(f["container"], f["image"], f["doc"]) for f in found] == [
        ("mariadb", "mariadb:11.3.2", 0),
        ("wait", "busybox:1.36", 1),
        ("romm", "rommapp/romm:5.2.0", 1),
    ]


def test_find_images_compose():
    found = files.find_images(COMPOSE, "compose")
    assert [(f["container"], f["image"]) for f in found] == [
        ("bifrost-hub", "ghcr.io/zurdi15/bifrost-hub:0.33.1"),
        ("bifrost-agent", "ghcr.io/zurdi15/bifrost-agent:0.33.1"),
    ]


def test_replace_image_keeps_quotes_and_touches_one_line():
    romm = next(f for f in files.find_images(DEPLOYMENT, "k8s") if f["container"] == "romm")
    out = files.replace_image(DEPLOYMENT, romm["line"], "rommapp/romm:5.3.1")
    assert '"rommapp/romm:5.3.1"' in out  # quoting preserved
    assert "mariadb:11.3.2" in out and "busybox:1.36" in out  # nothing else moved
    assert out.count("\n") == DEPLOYMENT.count("\n")

    agent = next(
        f for f in files.find_images(COMPOSE, "compose") if f["container"] == "bifrost-agent"
    )
    out = files.replace_image(COMPOSE, agent["line"], "ghcr.io/zurdi15/bifrost-agent:0.34.0")
    assert "'ghcr.io/zurdi15/bifrost-agent:0.34.0'" in out
    assert "bifrost-hub:0.33.1" in out


def test_replace_image_rejects_a_non_image_line():
    import pytest

    with pytest.raises(ValueError, match="not an image line"):
        files.replace_image(DEPLOYMENT, 1, "x:1")


def test_set_replicas_edits_the_named_workload():
    out = files.set_replicas(DEPLOYMENT, "romm", 3)
    # romm has no replicas line → inserted right after its spec:
    romm_block = out.split("name: romm", 1)[1]
    assert "replicas: 3" in romm_block
    # romm-db kept its own replicas: 1
    assert out.split("---")[0].count("replicas: 1") == 1


def test_set_replicas_updates_existing_value():
    out = files.set_replicas(DEPLOYMENT, "romm-db", 0)
    assert "replicas: 0" in out and "replicas: 1" not in out.split("---")[0]


def test_set_suspend_inserts_after_spec():
    cron = """apiVersion: batch/v1
kind: CronJob
metadata:
  name: backup
spec:
  schedule: "0 3 * * *"
"""
    out = files.set_suspend(cron, "backup", True)
    assert "suspend: true" in out
    lines = [line.strip() for line in out.splitlines()]
    assert lines.index("suspend: true") < lines.index('schedule: "0 3 * * *"')


def test_missing_and_ambiguous_raise():
    import pytest

    with pytest.raises(ValueError, match="no Deployment"):
        files.set_replicas(DEPLOYMENT, "ghost", 1)
    dup = DEPLOYMENT + DEPLOYMENT.split("---")[1].replace("name: romm\n", "name: romm\n")
    with pytest.raises(ValueError, match="ambiguous"):
        files.set_replicas("---".join([dup, DEPLOYMENT.split("---")[1]]), "romm", 1)


def test_image_drift():
    assert files.image_drift("romm:5.3.0", "romm:5.2.0") == {
        "kind": "image",
        "git": "romm:5.3.0",
        "running": "romm:5.2.0",
    }
    assert files.image_drift("romm:5.2.0", "romm:5.2.0") is None
    assert files.image_drift("romm:1", "romm@sha256:abc") is None  # digest-pinned
    assert files.image_drift("romm:${TAG}", "romm:5.2.0") is None  # templated
    assert files.image_drift(None, "romm:5.2.0") is None


INIT_FIRST = """apiVersion: apps/v1
kind: Deployment
metadata:
  name: jellyfin
spec:
  template:
    spec:
      initContainers:
      - name: fix-perms
        image: busybox:1.37
      containers:
      - name: jellyfin
        image: jellyfin/jellyfin:10.10.3
"""


def test_card_and_update_pick_the_app_image_not_the_init_container():
    from app.actions.gitops import select_image_entry
    from app.gitops.worker import _pick_image

    images = files.find_images(INIT_FIRST, "k8s")
    assert [i["image"] for i in images] == ["busybox:1.37", "jellyfin/jellyfin:10.10.3"]
    # The card compares against what the workload runs: the app's line, not busybox.
    running = ["jellyfin/jellyfin:10.10.3"]
    assert _pick_image(images, None, running)["image"].startswith("jellyfin/")
    assert _pick_image(images, None, [])["image"] == "busybox:1.37"  # nothing better known
    assert _pick_image(images, "fix-perms", running)["image"] == "busybox:1.37"
    # A bump targets the line of the same repository, never the init container.
    bump = select_image_entry(images, None, "jellyfin/jellyfin:10.11.0")
    assert bump["line"] == images[1]["line"]
    assert select_image_entry(images, "fix-perms", "busybox:1.38")["line"] == images[0]["line"]
    assert select_image_entry(images, None, "ghcr.io/other/app:1")["line"] == images[0]["line"]
