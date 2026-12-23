import time
import uuid as uuidlib

from sqlalchemy import BigInteger, ForeignKey, Index, UniqueConstraint, false
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def now_ts() -> int:
    return int(time.time())


def new_uuid() -> str:
    return str(uuidlib.uuid4())


class Base(DeclarativeBase):
    pass


class Node(Base):
    __tablename__ = "nodes"

    id: Mapped[int] = mapped_column(primary_key=True)
    uuid: Mapped[str] = mapped_column(unique=True, default=new_uuid)
    fingerprint: Mapped[str | None] = mapped_column(unique=True)  # NULL for kind='endpoint'
    name: Mapped[str]
    # Last hostname the agent reported. `name` follows it until the user
    # renames the node explicitly (name != hostname ⇒ custom, never touched).
    hostname: Mapped[str | None]
    kind: Mapped[str] = mapped_column(default="agent")  # 'agent' | 'endpoint'
    status: Mapped[str] = mapped_column(default="pending")
    # Optional link to the node's own UI (a NAS dashboard, HAOS, …).
    url: Mapped[str | None]
    # Host port serving that UI; set → the gateway routes it and the
    # dashboard shows it as a service card.
    ui_port: Mapped[int | None]
    os: Mapped[str | None]
    arch: Mapped[str | None]
    agent_version: Mapped[str | None]
    boot_ts: Mapped[int | None]
    labels_json: Mapped[str] = mapped_column(default="{}")
    token_hash: Mapped[str | None]  # sha256 of the per-agent token
    last_seq: Mapped[int] = mapped_column(default=0)
    approved_at: Mapped[int | None]
    last_seen: Mapped[int | None]
    created_at: Mapped[int] = mapped_column(default=now_ts)


class Container(Base):
    __tablename__ = "containers"
    __table_args__ = (UniqueConstraint("node_id", "container_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    node_id: Mapped[int] = mapped_column(ForeignKey("nodes.id", ondelete="CASCADE"))
    container_id: Mapped[str]
    name: Mapped[str]
    image: Mapped[str | None]
    state: Mapped[str | None]
    health: Mapped[str | None]
    ports_json: Mapped[str | None]
    labels_json: Mapped[str | None]
    network_mode: Mapped[str | None]  # "host" → EXPOSE'd ports are host ports
    bifrost_meta_json: Mapped[str | None]  # {icon,url,group,hide} from bifrost.* labels
    # Compose project + enclosing Git clone (protocol ComposeInfo); NULL when
    # the container is not compose-managed or the agent predates F10.
    compose_json: Mapped[str | None]
    # RepoDigests[0] of the image as pulled (F11): lets a mutable tag be
    # compared with what the registry serves now.
    image_digest: Mapped[str | None]
    started_at: Mapped[int | None]
    cpu_pct: Mapped[float | None]
    mem_pct: Mapped[float | None]
    mem_bytes: Mapped[int | None]
    updated_at: Mapped[int] = mapped_column(default=now_ts)


class ServiceOverride(Base):
    """User-set display metadata for a service card, keyed by name (not id) so
    it survives recreation. Docker cards key on (node_id, container name);
    k8s cards on (cluster_id, "kind:namespace:name"). Fields override
    bifrost.* label/annotation meta; NULL means inherit."""

    __tablename__ = "service_overrides"
    __table_args__ = (
        UniqueConstraint("node_id", "container_name"),
        UniqueConstraint("cluster_id", "container_name"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    node_id: Mapped[int | None] = mapped_column(ForeignKey("nodes.id", ondelete="CASCADE"))
    cluster_id: Mapped[int | None] = mapped_column(
        ForeignKey("k8s_clusters.id", ondelete="CASCADE")
    )
    container_name: Mapped[str]
    name: Mapped[str | None]
    icon: Mapped[str | None]
    url: Mapped[str | None]
    group_name: Mapped[str | None]
    hide: Mapped[bool | None]


class FsMount(Base):
    __tablename__ = "fs_mounts"
    __table_args__ = (UniqueConstraint("node_id", "mountpoint"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    node_id: Mapped[int] = mapped_column(ForeignKey("nodes.id", ondelete="CASCADE"))
    mountpoint: Mapped[str]
    device: Mapped[str | None]
    fstype: Mapped[str | None]
    total_bytes: Mapped[int | None]
    used_bytes: Mapped[int | None]
    stale: Mapped[bool] = mapped_column(default=False)
    updated_at: Mapped[int] = mapped_column(default=now_ts)


class Disk(Base):
    __tablename__ = "disks"
    __table_args__ = (UniqueConstraint("node_id", "serial"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    node_id: Mapped[int] = mapped_column(ForeignKey("nodes.id", ondelete="CASCADE"))
    device: Mapped[str]
    model: Mapped[str | None]
    serial: Mapped[str]
    kind: Mapped[str | None]  # hdd | ssd | nvme
    capacity_bytes: Mapped[int | None]
    smart_status: Mapped[str | None]  # passed | failed | unknown
    temp_c: Mapped[float | None]
    power_on_hours: Mapped[int | None]
    realloc_sectors: Mapped[int | None]
    pending_sectors: Mapped[int | None]
    wear_pct: Mapped[float | None]
    smart_json: Mapped[str | None]
    updated_at: Mapped[int] = mapped_column(default=now_ts)


class K8sCluster(Base):
    __tablename__ = "k8s_clusters"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(unique=True)
    source: Mapped[str] = mapped_column(default="manual")  # 'manual' | 'discovered'
    discovered_node_id: Mapped[int | None] = mapped_column(
        ForeignKey("nodes.id", ondelete="SET NULL")
    )
    auth_mode: Mapped[str] = mapped_column(default="token")  # 'kubeconfig' | 'token'
    kubeconfig_path: Mapped[str | None]
    kubeconfig_content: Mapped[str | None]  # discovered clusters (agent-shipped)
    api_url: Mapped[str | None]
    token: Mapped[str | None]
    ca_pem: Mapped[str | None]
    insecure_skip_verify: Mapped[bool] = mapped_column(default=False)
    enabled: Mapped[bool] = mapped_column(default=True)
    status: Mapped[str | None]
    last_sync: Mapped[int | None]
    # Discovered clusters: every address the API server might answer on, best
    # first (resolved node name, agent-reported host IPs, WebSocket peer). The
    # sync loop falls back through them when api_url stops connecting.
    api_candidates_json: Mapped[str] = mapped_column(default="[]", server_default="[]")


class K8sWorkload(Base):
    __tablename__ = "k8s_workloads"
    __table_args__ = (UniqueConstraint("cluster_id", "kind", "namespace", "name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    cluster_id: Mapped[int] = mapped_column(ForeignKey("k8s_clusters.id", ondelete="CASCADE"))
    kind: Mapped[str]  # deployment | daemonset | statefulset
    namespace: Mapped[str]
    name: Mapped[str]
    replicas_desired: Mapped[int | None]
    replicas_ready: Mapped[int | None]
    images_json: Mapped[str | None]
    labels_json: Mapped[str | None]
    meta_json: Mapped[str | None]  # bifrost.* from labels+annotations
    cpu_millis: Mapped[int | None]  # from metrics.k8s.io, summed over pods
    mem_bytes: Mapped[int | None]
    updated_at: Mapped[int] = mapped_column(default=now_ts)


class K8sPod(Base):
    __tablename__ = "k8s_pods"
    __table_args__ = (UniqueConstraint("cluster_id", "namespace", "name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    cluster_id: Mapped[int] = mapped_column(ForeignKey("k8s_clusters.id", ondelete="CASCADE"))
    namespace: Mapped[str]
    name: Mapped[str]
    phase: Mapped[str | None]
    ready: Mapped[bool | None]
    restarts: Mapped[int | None]
    node_name: Mapped[str | None]
    owner_kind: Mapped[str | None]
    owner_name: Mapped[str | None]
    # Per-container state (waiting/terminated reason, exit code, restarts) so
    # a card can say "CrashLoopBackOff" instead of just "unhealthy".
    container_states_json: Mapped[str | None]
    updated_at: Mapped[int] = mapped_column(default=now_ts)


class K8sService(Base):
    __tablename__ = "k8s_services"
    __table_args__ = (UniqueConstraint("cluster_id", "namespace", "name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    cluster_id: Mapped[int] = mapped_column(ForeignKey("k8s_clusters.id", ondelete="CASCADE"))
    namespace: Mapped[str]
    name: Mapped[str]
    type: Mapped[str | None]
    cluster_ip: Mapped[str | None]
    ports_json: Mapped[str | None]
    updated_at: Mapped[int] = mapped_column(default=now_ts)


class K8sIngress(Base):
    __tablename__ = "k8s_ingresses"
    __table_args__ = (UniqueConstraint("cluster_id", "namespace", "name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    cluster_id: Mapped[int] = mapped_column(ForeignKey("k8s_clusters.id", ondelete="CASCADE"))
    namespace: Mapped[str]
    name: Mapped[str]
    hosts_json: Mapped[str | None]
    tls: Mapped[bool] = mapped_column(default=False)
    backends_json: Mapped[str | None]  # backend service names
    updated_at: Mapped[int] = mapped_column(default=now_ts)


class K8sArgoApp(Base):
    """An ArgoCD Application as the watcher sees it. `path` is what links a
    workload to its kustomize folder in the GitOps repo (docs/control-plane.md,
    F10); sync/health are the chips on the card."""

    __tablename__ = "k8s_argo_apps"
    __table_args__ = (UniqueConstraint("cluster_id", "name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    cluster_id: Mapped[int] = mapped_column(ForeignKey("k8s_clusters.id", ondelete="CASCADE"))
    namespace: Mapped[str] = mapped_column(default="argocd")
    name: Mapped[str]
    path: Mapped[str | None]
    repo_url: Mapped[str | None]
    target_revision: Mapped[str | None]
    sync_status: Mapped[str | None]  # Synced | OutOfSync | Unknown
    health_status: Mapped[str | None]  # Healthy | Progressing | Degraded | Missing | …
    revision: Mapped[str | None]  # commit the live state was synced from
    operation_json: Mapped[str | None]  # trimmed status.operationState
    conditions_json: Mapped[str | None]
    # [{kind, namespace, name}] of its Deployments/StatefulSets/DaemonSets —
    # what a deploy diffs images over (docs/notifications.md, F16).
    resources_json: Mapped[str | None]
    updated_at: Mapped[int] = mapped_column(default=now_ts)


class K8sCronJob(Base):
    __tablename__ = "k8s_cronjobs"
    __table_args__ = (UniqueConstraint("cluster_id", "namespace", "name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    cluster_id: Mapped[int] = mapped_column(ForeignKey("k8s_clusters.id", ondelete="CASCADE"))
    namespace: Mapped[str]
    name: Mapped[str]
    schedule: Mapped[str | None]
    suspended: Mapped[bool] = mapped_column(default=False)
    last_run_ts: Mapped[int | None]
    last_result: Mapped[str | None]
    last_duration_s: Mapped[int | None]
    timezone: Mapped[str | None]
    # Backups (k8s/backups.py): bifrost.backup, or a name that says so.
    backup: Mapped[bool] = mapped_column(default=False, server_default=false())
    running: Mapped[bool] = mapped_column(default=False, server_default=false())
    created_ts: Mapped[int | None]
    # As the cluster remembers it: outlives the Jobs it keeps.
    last_success_ts: Mapped[int | None]
    updated_at: Mapped[int] = mapped_column(default=now_ts)


class K8sJobRun(Base):
    __tablename__ = "k8s_job_runs"
    __table_args__ = (UniqueConstraint("cronjob_id", "job_name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    cronjob_id: Mapped[int] = mapped_column(ForeignKey("k8s_cronjobs.id", ondelete="CASCADE"))
    job_name: Mapped[str]
    started_ts: Mapped[int | None]
    finished_ts: Mapped[int | None]
    succeeded: Mapped[bool | None]
    duration_s: Mapped[int | None]
    failure_reason: Mapped[str | None]
    # From the Job log's `bifrost.size=<bytes>` line, for backups.
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)


class EndpointCheck(Base):
    __tablename__ = "endpoint_checks"

    id: Mapped[int] = mapped_column(primary_key=True)
    node_id: Mapped[int] = mapped_column(ForeignKey("nodes.id", ondelete="CASCADE"))
    check_kind: Mapped[str]  # 'ping' | 'http' | 'tcp'
    target: Mapped[str]
    interval_s: Mapped[int] = mapped_column(default=30)
    timeout_s: Mapped[int] = mapped_column(default=5)
    expect_status: Mapped[int | None]
    last_ok: Mapped[bool | None]
    last_latency_ms: Mapped[float | None]
    last_checked: Mapped[int | None]


class Bookmark(Base):
    """Plain dashboard links — no probing, no state, just name/url/icon.
    source='file' rows mirror bookmarks.yml both ways: external file edits
    resync the rows, UI edits write through to the file. source='ui' rows
    only appear when the file isn't writable."""

    __tablename__ = "bookmarks"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]
    url: Mapped[str]
    icon: Mapped[str | None]
    group_name: Mapped[str | None]
    position: Mapped[int] = mapped_column(default=0)
    source: Mapped[str] = mapped_column(default="ui")  # 'ui' | 'file'
    created_at: Mapped[int] = mapped_column(default=now_ts)


class Widget(Base):
    __tablename__ = "widgets"

    id: Mapped[int] = mapped_column(primary_key=True)
    type: Mapped[str]
    title: Mapped[str | None]
    config_json: Mapped[str] = mapped_column(default="{}")
    enabled: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[int] = mapped_column(default=now_ts)


class Dashboard(Base):
    __tablename__ = "dashboards"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]
    layout_json: Mapped[str] = mapped_column(default="{}")


class Setting(Base):
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(primary_key=True)
    value_json: Mapped[str]


class AlertRule(Base):
    __tablename__ = "alert_rules"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]
    # Event topic to match ('node.status', 'k8s.cronjob.run', … or '*').
    kind: Mapped[str] = mapped_column(default="*")
    min_severity: Mapped[str] = mapped_column(default="warning")  # info | warning
    notifier: Mapped[str]  # 'inbox' | 'push' | 'ntfy' | 'webhook'
    target: Mapped[str]  # ntfy topic URL / webhook URL / chat id; '' for inbox
    cooldown_s: Mapped[int] = mapped_column(default=300)
    enabled: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[int] = mapped_column(default=now_ts)
    # {"cronjob": "backup"}: every key must equal the event's value; a list
    # value means any-of. NULL → no extra condition.
    match_json: Mapped[str | None]


class NotifyState(Base):
    """The last status each subject of a state topic was in (catalog
    `state=True`): what tells "went down" from "still down". Kept across
    restarts so a reboot does not announce every subject again."""

    __tablename__ = "notify_states"

    tag: Mapped[str] = mapped_column(primary_key=True)  # the subject: node:<uuid>, workload:…
    status: Mapped[str]  # ok | warn | fail | …
    topic: Mapped[str]
    since: Mapped[int] = mapped_column(default=now_ts)


class DbEvent(Base):
    __tablename__ = "events"
    __table_args__ = (Index("ix_events_ts", "ts"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[int]
    kind: Mapped[str]
    severity: Mapped[str] = mapped_column(default="info")
    node_id: Mapped[int | None]
    subject: Mapped[str | None]
    payload_json: Mapped[str | None]


class ImageTag(Base):
    """A tag the registry lists for an image, and — for tags that run
    somewhere — its manifest digest. Refreshed by the registry sweep."""

    __tablename__ = "image_tags"
    __table_args__ = (UniqueConstraint("image", "tag"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    image: Mapped[str]  # registry/repo, no tag
    tag: Mapped[str]
    digest: Mapped[str | None]
    first_seen: Mapped[int] = mapped_column(default=now_ts)
    last_seen: Mapped[int] = mapped_column(default=now_ts)


class UpdatePolicy(Base):
    """What the registry may propose for one service (`subject` = its target
    string) or for everything (`*`)."""

    __tablename__ = "update_policies"

    subject: Mapped[str] = mapped_column(primary_key=True)
    track: Mapped[str] = mapped_column(default="major")  # pinned|patch|minor|major|digest
    ignore_re: Mapped[str | None]
    updated_at: Mapped[int] = mapped_column(default=now_ts)


class GitopsCommit(Base):
    """A commit the hub made in the GitOps repo, tied to the action that asked
    for it. What makes one-click rollback possible: revert the sha, mark the
    row `reverted_by`."""

    __tablename__ = "gitops_commits"
    __table_args__ = (Index("ix_gitops_commits_target", "target"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    sha: Mapped[str] = mapped_column(unique=True)
    message: Mapped[str]
    kind: Mapped[str]  # 'image.set' | 'revert' | …
    target: Mapped[str]
    files_json: Mapped[str] = mapped_column(default="[]")
    action_id: Mapped[int | None]
    created_at: Mapped[int] = mapped_column(default=now_ts)
    reverted_by: Mapped[str | None]  # sha of the revert commit


class Action(Base):
    """One control-plane operation (docs/control-plane.md): a docker restart,
    a k8s rolling restart, a CronJob run… Rows are the timeline and the thing
    the UI subscribes to; the live log streams from memory while it runs and
    lands here (tail-truncated) when it finishes."""

    __tablename__ = "actions"
    __table_args__ = (Index("ix_actions_target", "target"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str]  # 'docker.restart' | 'k8s.restart' | 'k8s.cronjob.run' | …
    target: Mapped[str]  # 'docker:<node uuid>:<name>' | 'k8s:<cluster>:<kind>:<ns>:<name>'
    label: Mapped[str] = mapped_column(default="")
    params_json: Mapped[str] = mapped_column(default="{}")
    # queued | running | succeeded | failed | cancelled | unknown
    status: Mapped[str] = mapped_column(default="queued")
    requested_ip: Mapped[str | None]
    created_at: Mapped[int] = mapped_column(default=now_ts)
    started_at: Mapped[int | None]
    finished_at: Mapped[int | None]
    result_json: Mapped[str | None]
    error: Mapped[str | None]
    log: Mapped[str | None]


class Notification(Base):
    """One row of the inbox (docs/notifications.md): rendered once, delivered
    by any number of channels, remembered here whoever produced it."""

    __tablename__ = "notifications"
    __table_args__ = (
        Index("ix_notifications_ts", "ts"),
        Index("ix_notifications_tag", "tag"),
        Index("ux_notifications_idempotency", "producer_id", "idempotency_key", unique=True),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[int] = mapped_column(default=now_ts)
    source: Mapped[str]  # rule | producer | test
    topic: Mapped[str]
    event_seq: Mapped[int | None]
    status: Mapped[str]  # ok | fail | warn | info | ask
    category: Mapped[str]  # system | deploy | agent | action
    title: Mapped[str]
    body: Mapped[str] = mapped_column(default="")
    project: Mapped[str | None]
    host: Mapped[str | None]
    url: Mapped[str | None]
    tag: Mapped[str | None]
    # Hub-generated only: [{id, label, kind, target, params, destructive}].
    actions_json: Mapped[str] = mapped_column(default="[]")
    data_json: Mapped[str] = mapped_column(default="{}")
    producer_id: Mapped[int | None]
    source_name: Mapped[str | None]
    idempotency_key: Mapped[str | None]  # producer retries (F18), unique per producer
    read_at: Mapped[int | None]
    archived_at: Mapped[int | None]


class NotificationDelivery(Base):
    """The outbox: one row per (notification, channel, target), worked by the
    DeliveryWorker with retries and backoff."""

    __tablename__ = "notification_deliveries"
    __table_args__ = (
        UniqueConstraint("notification_id", "channel", "target"),
        Index("ix_deliveries_due", "status", "next_attempt_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # NULL for a dismiss or a test push (F19): they belong to no notification.
    notification_id: Mapped[int | None] = mapped_column(
        ForeignKey("notifications.id", ondelete="CASCADE")
    )
    kind: Mapped[str] = mapped_column(default="notification")  # notification | dismiss | test
    payload_json: Mapped[str | None]  # dismiss: {"ids": [...]}; test: {"title", "body"}
    rule_id: Mapped[int | None] = mapped_column(ForeignKey("alert_rules.id", ondelete="SET NULL"))
    channel: Mapped[str]  # push | ntfy | webhook (telegram in old rows)
    target: Mapped[str]
    status: Mapped[str] = mapped_column(default="pending")  # pending|sent|failed|gone|skipped
    attempts: Mapped[int] = mapped_column(default=0)
    next_attempt_at: Mapped[int] = mapped_column(default=now_ts)
    last_error: Mapped[str | None]
    created_at: Mapped[int] = mapped_column(default=now_ts)
    sent_at: Mapped[int | None]


class ContainerImage(Base):
    """Last image seen per container *name* on a node: what a recreate is
    compared against. Never deleted when the container goes away."""

    __tablename__ = "container_images"

    node_id: Mapped[int] = mapped_column(
        ForeignKey("nodes.id", ondelete="CASCADE"), primary_key=True
    )
    name: Mapped[str] = mapped_column(primary_key=True)
    image: Mapped[str]
    image_digest: Mapped[str | None]
    updated_at: Mapped[int] = mapped_column(default=now_ts)


class AuthSession(Base):
    """A browser signed in through OIDC (F17). The cookie carries 32 random
    bytes; only their sha256 is stored, so a leaked database opens nothing."""

    __tablename__ = "sessions"
    __table_args__ = (Index("ix_sessions_sub", "sub"),)

    id_sha256: Mapped[str] = mapped_column(primary_key=True)
    sub: Mapped[str]
    username: Mapped[str]
    display_name: Mapped[str | None]
    groups_json: Mapped[str] = mapped_column(default="[]")
    created_at: Mapped[int] = mapped_column(default=now_ts)
    last_seen_at: Mapped[int] = mapped_column(default=now_ts)
    expires_at: Mapped[int]
    revoked_at: Mapped[int | None]
    ip: Mapped[str | None]
    user_agent: Mapped[str | None]


class MachineToken(Base):
    """A bearer token for something that is not a browser: the Android app
    (device, bfd_), a bot (service, bfs_), a notification producer
    (producer, bfp_). Shown once; stored as sha256."""

    __tablename__ = "machine_tokens"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str]  # device | service | producer
    name: Mapped[str]
    token_sha256: Mapped[str] = mapped_column(unique=True)
    prefix: Mapped[str]
    scopes_json: Mapped[str] = mapped_column(default="[]")
    owner_sub: Mapped[str | None]
    owner_name: Mapped[str | None]
    created_by: Mapped[str]
    created_at: Mapped[int] = mapped_column(default=now_ts)
    last_used_at: Mapped[int | None]
    last_used_ip: Mapped[str | None]
    expires_at: Mapped[int | None]
    revoked_at: Mapped[int | None]


class OneTimeCode(Base):
    """App-login exchange codes and break-glass links. In the DB, not in
    memory, because the CLI that mints break-glass codes is another process."""

    __tablename__ = "one_time_codes"

    code_sha256: Mapped[str] = mapped_column(primary_key=True)
    purpose: Mapped[str]  # app_login | break_glass
    payload_json: Mapped[str] = mapped_column(default="{}")
    expires_at: Mapped[int]
    used_at: Mapped[int | None]


class Device(Base):
    """A phone running the app (F19): born with its bfd_ token at the app
    login, and its Web Push subscription once the app registers one."""

    __tablename__ = "devices"

    id: Mapped[int] = mapped_column(primary_key=True)
    token_id: Mapped[int] = mapped_column(
        ForeignKey("machine_tokens.id", ondelete="CASCADE"), unique=True
    )
    platform: Mapped[str] = mapped_column(default="android")
    model: Mapped[str | None]
    app_version: Mapped[str | None]
    push_endpoint: Mapped[str | None]  # a capability URL: never log more than its host
    push_p256dh: Mapped[str | None]
    push_auth: Mapped[str | None]
    push_state: Mapped[str] = mapped_column(default="none")  # none | ok | gone
    push_updated_at: Mapped[int | None]


class Threshold(Base):
    """A metric threshold (F21): `metric op value` held for `for_s` raises
    metric.threshold.breached; back past value ∓ 5 % raises .recovered."""

    __tablename__ = "thresholds"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]
    metric: Mapped[str]  # fs.used_pct | load5_per_core | mem.used_pct | disk.temp_c
    node: Mapped[str] = mapped_column(default="*")  # '*' or a node uuid
    subject: Mapped[str] = mapped_column(default="*")  # mount point, disk serial, or '*'
    op: Mapped[str] = mapped_column(default=">")  # '>' | '<'
    value: Mapped[float]
    for_s: Mapped[int] = mapped_column(default=0)
    severity: Mapped[str] = mapped_column(default="warn")  # warn | fail
    enabled: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[int] = mapped_column(default=now_ts)
