"""One payload per (topic, variant) of the catalogue, shaped like the real
publishers' (after enrich). Used by tests and by `scripts/dev_notify.py`."""

import time

_NOW = int(time.time())
_NODE = {"uuid": "6f1c2a9e-0000-4000-8000-000000000001", "node_name": "jotun"}
_CLUSTER = {"cluster_id": 1, "cluster": "yggdrasil", "cluster_node": "jotun"}

SAMPLES: list[tuple[str, dict]] = [
    ("node.status", {**_NODE, "status": "offline", "node_last_seen": _NOW - 90}),
    ("node.status", {**_NODE, "status": "degraded"}),
    ("node.status", {**_NODE, "status": "online"}),
    ("node.deleted", {**_NODE}),
    (
        "k8s.cluster.discovered",
        {"id": 1, "cluster": "yggdrasil", "distro": "k3s", "node_name": "jotun", "created": True},
    ),
    ("k8s.stale", {**_CLUSTER, "error": "error: connection refused"}),
    ("k8s.recovered", {**_CLUSTER}),
    (
        "k8s.workload.failing",
        {
            **_CLUSTER,
            "card_id": "k8s:1:deployment:apps:berserk",
            "kind": "deployment",
            "namespace": "apps",
            "workload": "berserk",
            "reason": "CrashLoopBackOff",
            "restarts": 7,
            "image": "ghcr.io/example/berserk:0.44.0",
        },
    ),
    (
        "k8s.workload.recovered",
        {
            **_CLUSTER,
            "card_id": "k8s:1:deployment:apps:berserk",
            "kind": "deployment",
            "namespace": "apps",
            "workload": "berserk",
        },
    ),
    (
        "k8s.cronjob.run",
        {
            **_CLUSTER,
            "namespace": "backup",
            "cronjob": "volume-backup",
            "job_name": "volume-backup-29001",
            "succeeded": True,
            "duration_s": 312,
            "failure_reason": None,
        },
    ),
    (
        "k8s.cronjob.run",
        {
            **_CLUSTER,
            "namespace": "backup",
            "cronjob": "volume-backup",
            "job_name": "volume-backup-29002",
            "succeeded": False,
            "duration_s": 45,
            "failure_reason": "BackoffLimitExceeded",
        },
    ),
    (
        "disk.updated",
        {
            **_NODE,
            "disks": [
                {"serial": "WD-1234", "model": "WDC WD40EFRX", "smart_status": "failed"},
                {"serial": "WD-5678", "model": "WDC WD40EFRX", "smart_status": "passed"},
            ],
        },
    ),
    ("endpoint.status", {"host": "immich.example", "ok": False, "status": 502, "kind": "service"}),
    ("endpoint.status", {"host": "immich.example", "ok": False, "status": None, "kind": "service"}),
    ("endpoint.status", {"host": "immich.example", "ok": True, "status": 200, "kind": "service"}),
    ("endpoint.status", {"host": "immich.example", "ok": True, "kind": "cert", "cert_days": 6}),
    (
        "endpoint.status",
        {"kind": "ingress", "cluster_id": 1, "cluster": "k3s@node", "ok": False, "count": 32},
    ),
    ("endpoint.status", {"kind": "ingress", "cluster_id": 1, "cluster": "k3s@node", "ok": True}),
    ("endpoint.status", {**_NODE, "ok": False, "latency_ms": None}),
    ("endpoint.status", {**_NODE, "ok": True, "latency_ms": 12.5}),
    (
        "image.update",
        {"image": "ghcr.io/example/berserk", "latest": "0.45.0", "target": "x", "kind": "k8s"},
    ),
    (
        "gitops.commit",
        {"sha": "e4f5a6b7c8d9e0f1", "message": "berserk: 0.44.0", "kind": "image.set"},
    ),
    (
        "gitops.clone.dirty",
        {**_NODE, "project": "media", "working_dir": "/srv/media", "behind": 0, "changes": 2},
    ),
    (
        "gitops.clone.behind",
        {**_NODE, "project": "media", "working_dir": "/srv/media", "behind": 3, "changes": 0},
    ),
    (
        "gitops.clone.clean",
        {**_NODE, "project": "media", "working_dir": "/srv/media", "behind": 0, "changes": 0},
    ),
    (
        "action.started",
        {
            "id": 41,
            "kind": "k8s.restart",
            "label": "Restart berserk",
            "target": "k8s:1:deployment:apps:berserk",
        },
    ),
    (
        "action.finished",
        {
            "id": 41,
            "kind": "k8s.restart",
            "label": "Restart berserk",
            "target": "k8s:1:deployment:apps:berserk",
            "duration_s": 18,
            "requested_by": "cli:alice",
        },
    ),
    (
        "action.failed",
        {
            "id": 42,
            "kind": "gitops.image.set",
            "label": "Set berserk image",
            "target": "k8s:1:deployment:apps:berserk",
            "error": "argocd/berserk is Degraded",
            "result": {"rollback": {"commit": "e4f5a6b", "revert_kind": "gitops.revert"}},
        },
    ),
    (
        "backup.overdue",
        {
            "name": "volume-backup",
            "namespace": "backup",
            "cluster_id": 1,
            "cluster": "k3s@node",
            "subject": "t",
            "late_s": 46_800,
            "success_age_s": 950_400,
        },
    ),
    ("backup.recovered", {"name": "volume-backup", "namespace": "backup", "subject": "t"}),
    ("tailnet.device.offline", {"subject": "phone", "device": "abc"}),
    ("tailnet.device.offline", {"subject": "nas", "device": "def", "tagged": True}),
    ("tailnet.device.online", {"subject": "phone", "device": "abc"}),
    (
        "deploy.started",
        {**_CLUSTER, "source": "k8s", "app": "berserk", "to_revision": "e4f5a6b7c8d9"},
    ),
    (
        "deploy.finished",
        {
            **_CLUSTER,
            "source": "k8s",
            "app": "berserk",
            "namespace": "apps",
            "from_revision": "a1b2c3d4e5f6",
            "to_revision": "e4f5a6b7c8d9",
            "duration_s": 42,
            "images": [
                {
                    "kind": "deployment",
                    "namespace": "apps",
                    "workload": "berserk",
                    "from": "ghcr.io/example/berserk:0.43.0",
                    "to": "ghcr.io/example/berserk:0.44.0",
                }
            ],
            "version": "0.44.0",
            "commit_subject": "berserk: 0.44.0",
            "requested_by": "user:alice",
            "sync": "Synced",
            "health": "Healthy",
        },
    ),
    (
        "deploy.finished",
        {
            **_CLUSTER,
            "source": "k8s",
            "app": "media",
            "to_revision": "e4f5a6b7c8d9",
            "duration_s": 60,
            "images": [
                {"from": "ghcr.io/example/a:1", "to": "ghcr.io/example/a:2"},
                {"from": "ghcr.io/example/b:7", "to": "ghcr.io/example/b:8"},
            ],
            "version": None,
        },
    ),
    (
        "deploy.finished",
        {
            **_NODE,
            "source": "docker",
            "name": "romm",
            "project": "romm",
            "from_image": "rommapp/romm:3.9.0",
            "to_image": "rommapp/romm:3.10.0",
            "version": "3.10.0",
            "digest_only": False,
        },
    ),
    (
        "deploy.synced",
        {
            **_CLUSTER,
            "source": "k8s",
            "app": "berserk",
            "to_revision": "e4f5a6b7c8d9",
            "commit_subject": "berserk: tweak probes",
        },
    ),
    (
        "deploy.failed",
        {
            **_CLUSTER,
            "source": "k8s",
            "app": "berserk",
            "to_revision": "e4f5a6b7c8d9",
            "images": [
                {"from": "ghcr.io/example/berserk:0.43.0", "to": "ghcr.io/example/berserk:0.44.0"}
            ],
            "version": "0.44.0",
            "reason": "Degraded: CrashLoopBackOff",
            "sync": "Synced",
            "health": "Degraded",
            "rollback": {
                "kind": "gitops.revert",
                "target": "k8s:1:deployment:apps:berserk",
                "params": {"commit": "e4f5a6b7c8d9"},
            },
        },
    ),
    (
        "deploy.failed",
        {
            **_CLUSTER,
            "source": "k8s",
            "app": "media",
            "to_revision": "e4f5a6b7c8d9",
            "images": [],
            "reason": None,
            "timeout_min": 10,
            "sync": "Synced",
            "health": "Progressing",
        },
    ),
    ("hub.upgraded", {"from": "0.34.12", "to": "0.35.0"}),
    ("container.event", {**_NODE, "name": "romm", "action": "die", "image": "rommapp/romm:3.10.0"}),
    (
        "notify.delivery_failed",
        {
            "notification_id": 7,
            "channel": "ntfy",
            "target": "homelab",
            "attempts": 6,
            "error": "HTTP 403",
            "title": "berserk 0.44.0 desplegado",
        },
    ),
    *[
        (
            "metric.threshold.breached",
            {
                **_NODE,
                "threshold_id": 1,
                "name": "Disco casi lleno",
                "metric": "fs.used_pct",
                "subject": "/mnt/nas",
                "op": ">",
                "severity": severity,
                "reading": "93.4%",
                "limit": "90%",
                "duration_s": 320,
            },
        )
        for severity in ("warn", "fail")
    ],
    (
        "metric.threshold.recovered",
        {
            **_NODE,
            "threshold_id": 2,
            "name": "Carga alta",
            "metric": "load5_per_core",
            "subject": None,
            "op": ">",
            "severity": "warn",
            "reading": "0.62",
            "limit": "1.00",
        },
    ),
    ("fs.mount.lost", {**_NODE, "mountpoint": "/mnt/nas", "device": "nas:/vol1", "fstype": "nfs"}),
    ("fs.mount.stale", {**_NODE, "mountpoint": "/mnt/nas", "device": "nas:/vol1", "fstype": "nfs"}),
    ("fs.mount.recovered", {**_NODE, "mountpoint": "/mnt/nas", "was": "lost"}),
    ("fs.mount.recovered", {**_NODE, "mountpoint": "/mnt/nas", "was": "stale"}),
    ("device.push_gone", {"device_id": 3, "device": "Pixel 8", "owner": "alice"}),
    *[
        (
            "notify.external",
            {
                "notification_id": 0,
                "status": status,
                "category": "agent",
                "title": f"bifrost: tests {status}",
                "body": "pytest: 3 failed",
                "project": "bifrost",
                "source": "claude-code",
            },
        )
        for status in ("ok", "fail", "warn", "info", "ask")
    ],
]
