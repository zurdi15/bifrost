"""One TopicSpec per bus topic that can notify (docs/notifications.md, F16).

The single source for: which topics reach the rules engine, their status and
category per condition, the tag that threads them, the hub actions they
offer, whether the events timeline persists them, and the severity alert
rules filter on. Text lives in messages/{es,en}.py, keyed (topic, variant).
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

STATUSES = ("ok", "fail", "warn", "info", "ask")
ALERT_STATUSES = frozenset({"fail", "warn", "ask"})
CATEGORIES = ("system", "deploy", "agent", "action")
SEVERITY_RANK = {"info": 0, "warning": 1}
_STATUS_RANK = {"info": 0, "ok": 0, "ask": 1, "warn": 2, "fail": 3}


def severity_of_status(status: str) -> str:
    return "warning" if status in ALERT_STATUSES else "info"


def channel_of(status: str, category: str) -> str:
    """The Android channel (and inbox filter) a notification belongs to."""
    if status in ALERT_STATUSES:
        return "alerts"
    if category == "deploy":
        return "deploys"
    if category == "agent":
        return "agents"
    return "info"


Data = dict
Fn = Callable[[Data], "str | None"]


def _none(_: Data) -> None:
    return None


def _no_actions(_: Data, __: Mapping[str, str]) -> list[dict]:
    return []


@dataclass(frozen=True)
class TopicSpec:
    topic: str
    category: str
    # variant → status. The variant picks the message and the status.
    statuses: Mapping[str, str]
    # Which variant this payload is; None → nothing worth saying (a
    # disk.updated with every disk healthy, a cluster re-announced).
    variant: Callable[[Data], str | None]
    label: tuple[str, str]  # (es, en) for the rule-kind picker
    tag: Fn = _none
    project: Fn = _none
    host: Fn = _none
    route: Fn = _none  # dashboard route of the subject, for `url`
    actions: Callable[[Data, Mapping[str, str]], list[dict]] = _no_actions
    persisted: bool = True  # kept in the events timeline
    deliver: bool = True  # False → inbox rows only, never a channel delivery
    # The variant is the current state of the subject the tag names (down/up,
    # breached/recovered…), not a one-off occurrence: it notifies only when
    # the subject's status changes (alerts/engine.py), never "still down".
    state: bool = False
    extra: dict = field(default_factory=dict)

    @property
    def severity_hint(self) -> str:
        return severity_of_status(max(self.statuses.values(), key=_STATUS_RANK.__getitem__))


# ── field helpers (all tolerate missing keys) ───────────────────────────────


def node_of(d: Data) -> str | None:
    """The node's name (set by enrich), else a short uuid."""
    uuid = d.get("uuid") or d.get("node_uuid") or ""
    return d.get("node_name") or uuid[:8] or None


def cluster_host(d: Data) -> str | None:
    return d.get("cluster_node") or d.get("cluster")


def _k8s_target(d: Data, kind: str | None = None, name_key: str = "workload") -> str:
    return (
        f"k8s:{d.get('cluster_id')}:{kind or d.get('kind')}:{d.get('namespace')}:{d.get(name_key)}"
    )


def _action(id_: str, label: str, kind: str, target: str, params: dict, destructive: bool) -> dict:
    return {
        "id": id_,
        "label": label,
        "kind": kind,
        "target": target,
        "params": params,
        "destructive": destructive,
    }


def _rollback(d: Data, words: Mapping[str, str]) -> list[dict]:
    rb = d.get("rollback")
    if not isinstance(rb, dict) or not rb.get("target"):
        return []
    return [
        _action(
            "rollback",
            words["action.rollback"],
            rb.get("kind") or "gitops.revert",
            rb["target"],
            dict(rb.get("params") or {}),
            True,
        )
    ]


def _action_failed_actions(d: Data, words: Mapping[str, str]) -> list[dict]:
    rb = (d.get("result") or {}).get("rollback") if isinstance(d.get("result"), dict) else None
    if not isinstance(rb, dict) or not rb.get("commit") or not d.get("target"):
        return []
    return [
        _action(
            "rollback",
            words["action.rollback"],
            rb.get("revert_kind") or "gitops.revert",
            d["target"],
            {"commit": rb["commit"]},
            True,
        )
    ]


def _endpoint_variant(d: Data) -> str | None:
    if d.get("kind") == "cert":
        return "cert"
    ok = bool(d.get("ok"))
    if d.get("kind") == "ingress":  # a cluster's services, all at once
        return "cluster_up" if ok else "cluster_down"
    if d.get("host"):
        return "up" if ok else "down"
    return "node_up" if ok else "node_down"


def _endpoint_tag(d: Data) -> str | None:
    if d.get("kind") == "cert":
        # By certificate: a renewed one is a new subject, free to warn again.
        return f"cert:{d.get('serial') or d.get('host')}"
    if d.get("kind") == "ingress":
        return f"ingress:{d.get('cluster_id')}"
    if d.get("host"):
        return f"endpoint:{d.get('host')}"
    return f"node:{d.get('uuid')}"


def backup_tag(d: Data) -> str:
    return f"backup:{d.get('cluster_id')}:{d.get('namespace')}/{d.get('name')}"


def _deploy_tag(d: Data) -> str:
    if d.get("source") == "docker":
        return f"deploy:{d.get('name')}:{d.get('version') or (d.get('to_image') or '')}"
    version = d.get("version") or (d.get("to_revision") or "")[:7]
    return f"deploy:{d.get('app')}:{version}"


def _deploy_finished_variant(d: Data) -> str:
    if d.get("source") == "docker":
        return "docker"
    return "k8s" if d.get("version") else "k8s_noversion"


def _disk_failed(d: Data) -> list[dict]:
    return [x for x in d.get("disks") or [] if x.get("smart_status") == "failed"]


SPECS: dict[str, TopicSpec] = {}


def _add(spec: TopicSpec) -> None:
    SPECS[spec.topic] = spec


_add(
    TopicSpec(
        "node.status",
        "system",
        {"offline": "fail", "degraded": "warn", "online": "ok"},
        lambda d: d.get("status") if d.get("status") in ("offline", "degraded", "online") else None,
        ("Estado de un nodo", "Node status"),
        tag=lambda d: f"node:{d.get('uuid')}",
        host=node_of,
        route=lambda d: f"/nodes/{d['uuid']}" if d.get("uuid") else None,
        state=True,
    )
)
_add(
    TopicSpec(
        "node.deleted",
        "system",
        {"deleted": "info"},
        lambda d: "deleted",
        ("Nodo eliminado", "Node removed"),
        host=node_of,
    )
)
_add(
    TopicSpec(
        "k8s.cluster.discovered",
        "system",
        {"created": "info"},
        lambda d: "created" if d.get("created") else None,
        ("Clúster detectado", "Cluster discovered"),
        tag=lambda d: f"cluster:{d.get('id')}",
        host=node_of,
    )
)
_add(
    TopicSpec(
        "k8s.stale",
        "system",
        {"stale": "fail"},
        lambda d: "stale",
        ("Clúster sin respuesta", "Cluster unreachable"),
        tag=lambda d: f"cluster:{d.get('cluster_id')}",
        host=cluster_host,
        state=True,
    )
)
_add(
    TopicSpec(
        "k8s.recovered",
        "system",
        {"recovered": "ok"},
        lambda d: "recovered",
        ("Clúster recuperado", "Cluster recovered"),
        tag=lambda d: f"cluster:{d.get('cluster_id')}",
        host=cluster_host,
        state=True,
    )
)
_add(
    TopicSpec(
        "k8s.workload.failing",
        "system",
        {"failing": "fail"},
        lambda d: "failing",
        ("Workload en fallo", "Workload failing"),
        tag=lambda d: f"workload:{d.get('card_id')}",
        project=lambda d: d.get("workload"),
        host=cluster_host,
        actions=lambda d, w: (
            [_action("restart", w["action.restart"], "k8s.restart", _k8s_target(d), {}, False)]
            if d.get("kind") in ("deployment", "statefulset", "daemonset")
            else []
        ),
        state=True,
    )
)
_add(
    TopicSpec(
        "k8s.workload.recovered",
        "system",
        {"recovered": "ok"},
        lambda d: "recovered",
        ("Workload recuperado", "Workload recovered"),
        tag=lambda d: f"workload:{d.get('card_id')}",
        project=lambda d: d.get("workload"),
        host=cluster_host,
        state=True,
    )
)
_add(
    TopicSpec(
        "k8s.cronjob.run",
        "system",
        {"succeeded": "ok", "failed": "fail"},
        lambda d: "succeeded" if d.get("succeeded") else "failed",
        ("Ejecución de CronJob", "CronJob run"),
        tag=lambda d: f"cronjob:{d.get('namespace')}/{d.get('cronjob')}",
        project=lambda d: d.get("cronjob"),
        host=cluster_host,
        actions=lambda d, w: (
            [
                _action(
                    "rerun",
                    w["action.rerun"],
                    "k8s.cronjob.run",
                    _k8s_target(d, "cronjob", "cronjob"),
                    {},
                    False,
                )
            ]
            if not d.get("succeeded") and d.get("cluster_id") is not None
            else []
        ),
        state=True,
    )
)
_add(
    TopicSpec(
        "disk.updated",
        "system",
        {"smart_failed": "fail"},
        lambda d: "smart_failed" if _disk_failed(d) else None,
        ("Disco con SMART en fallo", "Disk SMART failure"),
        tag=lambda d: f"disk:{_disk_failed(d)[0].get('serial')}" if _disk_failed(d) else None,
        host=node_of,
        route=lambda d: "/storage",
        state=True,
    )
)
_add(
    TopicSpec(
        "endpoint.status",
        "system",
        {
            "down": "fail",
            "up": "ok",
            "cert": "warn",
            "cluster_down": "fail",
            "cluster_up": "ok",
            "node_down": "fail",
            "node_up": "ok",
        },
        _endpoint_variant,
        ("Servicio o endpoint", "Service or endpoint"),
        tag=_endpoint_tag,
        project=lambda d: d.get("host"),
        host=lambda d: (
            cluster_host(d)
            if d.get("kind") == "ingress"
            else (None if d.get("host") else node_of(d))
        ),
        route=lambda d: f"/nodes/{d['uuid']}" if d.get("uuid") else "/gateway",
        state=True,
    )
)
_add(
    TopicSpec(
        "image.update",
        "system",
        {"available": "info"},
        lambda d: "available",
        ("Actualización disponible", "Update available"),
        tag=lambda d: f"update:{d.get('image')}",
        route=lambda d: "/updates",
        persisted=False,
    )
)
_add(
    TopicSpec(
        "gitops.commit",
        "action",
        {"commit": "info"},
        lambda d: "commit",
        ("Commit en GitOps", "GitOps commit"),
    )
)
for _variant, _status, _label in (
    ("dirty", "warn", ("Clon con cambios locales", "Clone with local changes")),
    ("behind", "warn", ("Clon atrasado", "Clone behind")),
    ("clean", "ok", ("Clon al día", "Clone clean")),
):
    _add(
        TopicSpec(
            f"gitops.clone.{_variant}",
            "system",
            {_variant: _status},
            lambda d, v=_variant: v,
            _label,
            tag=lambda d: f"clone:{d.get('uuid')}:{d.get('working_dir')}",
            project=lambda d: d.get("project") or None,
            host=node_of,
            # A clone stays behind until someone pulls: say it when it changes.
            state=True,
        )
    )
for _variant, _status, _label in (
    ("started", "info", ("Acción en curso", "Action started")),
    ("finished", "ok", ("Acción hecha", "Action done")),
    ("failed", "fail", ("Acción fallida", "Action failed")),
):
    _add(
        TopicSpec(
            f"action.{_variant}",
            "action",
            {_variant: _status},
            lambda d, v=_variant: v,
            _label,
            tag=lambda d: f"action:{d.get('id')}",
            route=lambda d: "/events",
            actions=_action_failed_actions if _variant == "failed" else _no_actions,
        )
    )
_add(
    TopicSpec(
        "backup.overdue",
        "system",
        {"overdue": "warn"},
        lambda d: "overdue",
        ("Backup atrasado", "Backup overdue"),
        tag=backup_tag,
        project=lambda d: d.get("name"),
        host=cluster_host,
        route=lambda d: "/storage",
        actions=lambda d, w: (
            [
                _action(
                    "run",
                    w["action.run"],
                    "k8s.cronjob.run",
                    _k8s_target(d, "cronjob", "name"),
                    {},
                    False,
                )
            ]
            if d.get("cluster_id") is not None
            else []
        ),
        state=True,
    )
)
_add(
    TopicSpec(
        "backup.recovered",
        "system",
        {"recovered": "ok"},
        lambda d: "recovered",
        ("Backup al día", "Backup back on schedule"),
        tag=backup_tag,
        project=lambda d: d.get("name"),
        host=cluster_host,
        route=lambda d: "/storage",
        state=True,
    )
)
_add(
    TopicSpec(
        "tailnet.device.offline",
        "system",
        # A tagged device is a machine: its absence is a warning. A person's
        # phone, laptop or console comes and goes all day: that is information.
        {"offline": "warn", "away": "info"},
        lambda d: "offline" if d.get("tagged") else "away",
        ("Dispositivo fuera de la tailnet", "Tailnet device offline"),
        tag=lambda d: f"tailnet:{d.get('subject')}",
        host=lambda d: d.get("subject"),
        state=True,
    )
)
_add(
    TopicSpec(
        "tailnet.device.online",
        "system",
        {"online": "ok"},
        lambda d: "online",
        ("Dispositivo de vuelta en la tailnet", "Tailnet device online"),
        tag=lambda d: f"tailnet:{d.get('subject')}",
        host=lambda d: d.get("subject"),
        state=True,
    )
)
_add(
    TopicSpec(
        "deploy.started",
        "deploy",
        {"started": "info"},
        lambda d: "started",
        ("Despliegue en curso", "Deploy started"),
        tag=_deploy_tag,
        project=lambda d: d.get("app"),
        host=cluster_host,
        persisted=False,
    )
)
_add(
    TopicSpec(
        "deploy.finished",
        "deploy",
        {"k8s": "ok", "k8s_noversion": "ok", "docker": "ok"},
        _deploy_finished_variant,
        ("Despliegue terminado", "Deploy finished"),
        tag=_deploy_tag,
        project=lambda d: (
            d.get("project") or d.get("name") if d.get("source") == "docker" else d.get("app")
        ),
        host=lambda d: node_of(d) if d.get("source") == "docker" else cluster_host(d),
    )
)
_add(
    TopicSpec(
        "deploy.synced",
        "deploy",
        {"synced": "info"},
        lambda d: "synced",
        ("Sincronizado sin cambio de imagen", "Synced without image change"),
        tag=lambda d: f"deploy:{d.get('app')}:{(d.get('to_revision') or '')[:7]}",
        project=lambda d: d.get("app"),
        host=cluster_host,
    )
)
_add(
    TopicSpec(
        "deploy.failed",
        "deploy",
        {"failed": "fail", "timeout": "fail"},
        lambda d: "timeout" if d.get("timeout_min") and not d.get("reason") else "failed",
        ("Despliegue fallido", "Deploy failed"),
        tag=_deploy_tag,
        project=lambda d: d.get("app"),
        host=cluster_host,
        actions=_rollback,
    )
)
_add(
    TopicSpec(
        "hub.upgraded",
        "deploy",
        {"upgraded": "ok"},
        lambda d: "upgraded",
        ("Hub actualizado", "Hub upgraded"),
        tag=lambda d: f"deploy:bifrost-hub:{d.get('to')}",
        project=lambda d: "bifrost-hub",
    )
)
_add(
    TopicSpec(
        "container.event",
        "system",
        {"event": "info"},
        lambda d: "event",
        ("Evento de contenedor", "Container event"),
        project=lambda d: d.get("name"),
        host=node_of,
    )
)
# A producer's own notification (F18): the producer wrote the text; the row
# already exists when this is published, the engine only routes deliveries.
_add(
    TopicSpec(
        "notify.external",
        "agent",
        {status: status for status in STATUSES},
        lambda d: d.get("status") if d.get("status") in STATUSES else "ok",
        ("Aviso de un productor", "Producer notification"),
        tag=lambda d: d.get("tag"),
        project=lambda d: d.get("project"),
        host=lambda d: d.get("host"),
    )
)


# ── F21: what a deployment's own bot used to watch ──────────────────────────
def _threshold_tag(d: Data) -> str:
    return f"threshold:{d.get('threshold_id')}:{d.get('uuid')}:{d.get('subject') or ''}"


def _node_route(d: Data) -> str | None:
    return f"/nodes/{d['uuid']}" if d.get("uuid") else None


_add(
    TopicSpec(
        "metric.threshold.breached",
        "system",
        {"warn": "warn", "fail": "fail"},
        lambda d: d.get("severity") if d.get("severity") in ("warn", "fail") else "warn",
        ("Umbral superado", "Threshold breached"),
        tag=_threshold_tag,
        host=node_of,
        route=_node_route,
        state=True,
    )
)
_add(
    TopicSpec(
        "metric.threshold.recovered",
        "system",
        {"recovered": "ok"},
        lambda d: "recovered",
        ("Umbral normalizado", "Threshold recovered"),
        tag=_threshold_tag,
        host=node_of,
        route=_node_route,
        state=True,
    )
)


def _mount_tag(d: Data) -> str:
    return f"mount:{d.get('uuid')}:{d.get('mountpoint')}"


_add(
    TopicSpec(
        "fs.mount.lost",
        "system",
        {"lost": "fail"},
        lambda d: "lost",
        ("Montaje perdido", "Mount lost"),
        tag=_mount_tag,
        host=node_of,
        route=_node_route,
        state=True,
    )
)
_add(
    TopicSpec(
        "fs.mount.stale",
        "system",
        {"stale": "warn"},
        lambda d: "stale",
        ("Montaje colgado", "Mount stale"),
        tag=_mount_tag,
        host=node_of,
        route=_node_route,
        state=True,
    )
)
_add(
    TopicSpec(
        "fs.mount.recovered",
        "system",
        {"remounted": "ok", "responding": "ok"},
        lambda d: "remounted" if d.get("was") == "lost" else "responding",
        ("Montaje recuperado", "Mount recovered"),
        tag=_mount_tag,
        host=node_of,
        route=_node_route,
        state=True,
    )
)
_add(
    TopicSpec(
        "device.push_gone",
        "system",
        {"gone": "warn"},
        lambda d: "gone",
        ("Móvil sin avisos push", "Phone lost push"),
        tag=lambda d: f"device:{d.get('device_id')}:push",
        project=lambda d: "bifrost",
        host=lambda d: d.get("device"),
        route=lambda d: "/settings",
    )
)
_add(
    TopicSpec(
        "notify.delivery_failed",
        "system",
        {"failed": "warn"},
        lambda d: "failed",
        ("Aviso no entregado", "Delivery failed"),
        tag=lambda d: f"delivery:{d.get('channel')}:{d.get('target')}",
        deliver=False,
    )
)


def get(topic: str) -> TopicSpec | None:
    return SPECS.get(topic)


def variant_of(topic: str, data: Data) -> str | None:
    spec = SPECS.get(topic)
    return spec.variant(data) if spec is not None else None


def status_of(topic: str, data: Data) -> str | None:
    spec = SPECS.get(topic)
    if spec is None:
        return None
    variant = spec.variant(data)
    return spec.statuses.get(variant) if variant is not None else None


def severity(topic: str, data: Data) -> str:
    status = status_of(topic, data)
    return severity_of_status(status) if status else "info"


def kind_matches(kind: str, topic: str) -> bool:
    """A rule kind is '*', an exact topic, or a 'prefix.*' wildcard."""
    if kind in ("*", topic):
        return True
    return kind.endswith(".*") and topic.startswith(kind[:-1])


def valid_kind(kind: str) -> bool:
    if kind == "*" or kind in SPECS:
        return True
    return kind.endswith(".*") and any(t.startswith(kind[:-1]) for t in SPECS)


PERSISTED_TOPICS: frozenset[str] = frozenset(t for t, s in SPECS.items() if s.persisted)
