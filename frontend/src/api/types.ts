export interface LiveSnapshot {
  ts: number;
  samples: Record<string, number>;
}

export interface EndpointCheckInfo {
  id: number;
  kind: 'ping' | 'http' | 'tcp';
  target: string;
  interval_s: number;
  last_ok: boolean | null;
  last_latency_ms: number | null;
  last_checked: number | null;
}

export interface NodeInfo {
  checks?: EndpointCheckInfo[] | null;
  uuid: string;
  name: string;
  kind: 'agent' | 'endpoint';
  status: string;
  /** Optional link to the node's own UI (NAS dashboard, HAOS, …). */
  url: string | null;
  ui_port?: number | null;
  ui_url?: string | null;
  os: string | null;
  arch: string | null;
  agent_version: string | null;
  boot_ts: number | null;
  labels: Record<string, string>;
  last_seen: number | null;
  created_at: number;
  live: LiveSnapshot | null;
  /** Agent capabilities from its hello ('system', 'docker', 'docker.control', …). */
  caps?: string[] | null;
}

export interface ContainerMeta {
  /** Custom display name (UI override; the container keeps its real name). */
  name?: string;
  icon?: string;
  url?: string;
  group?: string;
  hide?: boolean;
}

export interface ContainerInfo {
  id: string;
  name: string;
  image: string | null;
  state: string | null;
  health: string | null;
  ports: string[];
  meta: ContainerMeta;
  started_at: number | null;
  /** Live usage: pct for docker, millicores for k8s; bytes for both. */
  cpu_pct?: number | null;
  mem_pct?: number | null;
  mem_bytes?: number | null;
  cpu_millis?: number | null;
  updated_at: number;
  node_uuid: string;
  node_name: string;
  /** 'docker' container, 'k8s' workload or routable 'endpoint' — all render as cards. */
  source?: 'docker' | 'k8s' | 'endpoint' | 'node';
  /** Newer tag available upstream (the best one the service's policy allows). */
  update?: string | null;
  /** Class of that candidate: patch · minor · major · digest ("new build" of a mutable tag). */
  update_kind?: UpdateKind | null;
  /** RepoDigests[0] of the running image ("repo@sha256:…"), when known. */
  image_digest?: string | null;
  /** What the bifrost.* labels/annotations say — an empty override field
   * falls back to these, so the editor can show which values are inherited. */
  label_meta?: ContainerMeta;
  /** k8s: the cluster has not synced for a while, so state is a stale
   * snapshot (rendered as unknown), not live health. */
  stale?: boolean;
  stale_reason?: string | null;
  /** k8s: why the workload is not healthy (CrashLoopBackOff, ImagePullBackOff…),
   * from the pods' container states. */
  reason?: string | null;
  /** k8s: desired replicas when the hub reports them (unknown otherwise). */
  replicas?: number | null;
  // ── GitOps (docs/control-plane.md, F10) — null when the hub has no repo
  //    configured or the service has no place in it ──
  /** Where this service lives in the GitOps repo. */
  git?: GitInfo | null;
  /** The repo says one image, the runtime runs another. */
  drift?: DriftInfo | null;
  /** k8s: the ArgoCD Application that deploys this workload. */
  argo?: ArgoInfo | null;
  /** docker: the compose project the container belongs to. */
  compose?: ComposeInfo | null;
  /** docker: the Git clone that holds the compose project on the host. */
  clone?: CloneInfo | null;
  /** k8s: the live object differs from the manifest in Git in a way ArgoCD
   * does not report (F15); null until the hub's drift sweep looked. */
  drifted?: boolean | null;
}

export interface GitInfo {
  /** Folder of the app in the repo (kustomize folder / compose folder). */
  path: string;
  /** The manifest or compose file that declares the image. */
  file: string;
  /** Image the repo declares for this service (null when it could not be found). */
  image: string | null;
  /** 1-based line of that image in `file`. */
  line: number | null;
  /** k8s: name of the ArgoCD Application, when one deploys this path. */
  argo?: string | null;
}

export interface DriftInfo {
  kind: 'image' | string;
  /** What Git says. */
  git: string;
  /** What runs. */
  running: string;
}

export interface ArgoInfo {
  name: string;
  /** Synced · OutOfSync · Unknown */
  sync: string | null;
  /** Healthy · Progressing · Degraded · Suspended · Missing · Unknown */
  health: string | null;
  /** Commit the app is synced to. */
  revision: string | null;
}

export interface ComposeInfo {
  project: string;
  service: string;
  /** Absolute on the host. */
  working_dir: string;
  /** Repo-relative compose file, when the clone is the GitOps repo. */
  file: string | null;
}

export interface CloneInfo {
  remote: string;
  head: string | null;
  branch: string | null;
  /** Commits the host clone is behind the deploy branch; null when unknown. */
  behind: number | null;
  /** The clone's remote is the hub's GitOps repo. */
  tracked: boolean;
  // ── clone health (docs/control-plane.md, F13): what the host answered to
  //    the hub's last `host.repo` — absent until the first poll ──
  /** Uncommitted changes in the working tree; a deploy refuses until reconciled. */
  dirty?: boolean | null;
  /** How many porcelain entries `git status` listed. */
  changes?: number | null;
  checked_at?: number | null;
}

/** One tracked compose clone as the hub polls it (`GET /gitops/clones`). */
export interface CloneRow {
  node_uuid: string;
  node_name: string;
  project: string;
  working_dir: string;
  head: string | null;
  branch: string | null;
  behind: number | null;
  dirty: boolean | null;
  changes: number | null;
  checked_at: number | null;
  error: string | null;
}

/** Live object vs the manifest in Git (`GET /gitops/diff`, F15). */
export interface GitopsDiff {
  file: string;
  /** Index of the manifest document inside `file`. */
  doc: number;
  live_yaml: string;
  git_yaml: string;
  /** Unified diff, "" when identical. */
  diff: string;
  drifted: boolean;
}

export interface K8sYaml {
  kind: string;
  namespace: string;
  name: string;
  /** Secrets' data values are masked. */
  yaml: string;
}

export interface GitopsInfo {
  configured: boolean;
  /** Token stripped. */
  repo: string | null;
  branch: string | null;
  head: string | null;
  fetched_at: number | null;
  error: string | null;
}

export interface GitopsCommit {
  id: number;
  sha: string;
  message: string;
  /** Action kind that produced it (gitops.image.set, gitops.revert, …). */
  kind: string;
  target: string;
  files: string[];
  action_id: number | null;
  created_at: number;
  /** sha of the revert commit, when this one was reverted. */
  reverted_by: string | null;
}

export interface GitopsFile {
  path: string;
  size: number;
}

export interface GitopsImage {
  file: string;
  line: number;
  image: string;
  /** Container (k8s) or service (compose) that runs it. */
  container: string | null;
}

export interface GitopsService {
  git: GitInfo | null;
  drift: DriftInfo | null;
  argo: ArgoInfo | null;
  files: GitopsFile[];
  images: GitopsImage[];
}

export interface GitopsHistoryEntry {
  sha: string;
  ts: number;
  author: string;
  message: string;
}

// ── updates (docs/control-plane.md, F11) ───────────────────────────────────

export type UpdateKind = 'patch' | 'minor' | 'major' | 'digest';
export type UpdateTrack = 'pinned' | UpdateKind;

export interface UpdateCandidates {
  patch: string | null;
  minor: string | null;
  major: string | null;
  /** Same tag, newer manifest digest upstream. */
  digest: string | null;
}

export interface UpdatePolicy {
  track: UpdateTrack;
  ignore_re: string;
  /** No row of its own: the global default applies. */
  inherited: boolean;
}

export interface UpdateRow {
  target: string;
  name: string;
  node_name: string;
  source: 'docker' | 'k8s';
  /** Full running ref. */
  image: string;
  /** Running tag. */
  current: string;
  image_digest: string | null;
  candidates: UpdateCandidates;
  /** Best candidate the policy allows (a tag), null when up to date or pinned. */
  update: string | null;
  update_kind: UpdateKind | null;
  policy: UpdatePolicy;
  /** The service has a place in the GitOps repo, so an update can be applied. */
  git: boolean;
  checked_at: number | null;
}

export interface ArgoApp {
  cluster_id: number;
  namespace: string | null;
  name: string;
  path: string | null;
  repo_url: string | null;
  target_revision: string | null;
  sync_status: string | null;
  health_status: string | null;
  revision: string | null;
  operation: Record<string, unknown>;
  conditions: { type?: string; message?: string }[];
  updated_at: number;
}

export interface BookmarkInfo {
  id: number;
  name: string;
  url: string;
  icon: string | null;
  group: string | null;
  position: number;
  /** 'file' rows come from bookmarks.yml and are read-only in the UI. */
  source: 'ui' | 'file';
}

export interface Snapshot {
  seq: number;
  nodes: NodeInfo[];
  containers: Record<string, ContainerInfo[]>;
  disks: Record<string, DiskInfo[]>;
  /** k8s workloads + machine cards (node UIs, endpoints), service-shaped. */
  service_cards?: ContainerInfo[];
}

export interface WsEvent {
  seq: number;
  topic: string;
  data: Record<string, unknown>;
}

export interface FsMount {
  mountpoint: string;
  device: string | null;
  fstype: string | null;
  total_bytes: number | null;
  used_bytes: number | null;
  used_pct: number | null;
  stale: boolean;
  updated_at: number;
}

export interface DiskInfo {
  device: string;
  model: string | null;
  serial: string;
  kind: string | null;
  capacity_bytes: number | null;
  smart_status: string | null;
  temp_c: number | null;
  power_on_hours: number | null;
  realloc_sectors: number | null;
  pending_sectors: number | null;
  wear_pct: number | null;
  updated_at: number;
  node_uuid: string;
  node_name: string;
}

export type Resolution = 'auto' | 'raw' | '1m' | '1h';

export interface MetricsResponse {
  node: string;
  from: number;
  to: number;
  /** raw rows: [ts, value] · aggregated rows: [ts, avg, min, max] */
  res: Exclude<Resolution, 'auto'>;
  series: Record<string, number[][]>;
}

/** What the hub's probes of a routed service left: the rows of MetricsResponse. */
export interface GatewayHistory {
  host: string;
  from: number;
  to: number;
  res: Exclude<Resolution, 'auto'>;
  /** `up` is 1 or 0 per probe; `latency_ms` has no row for a failed one. */
  series: { latency_ms: number[][]; up: number[][] };
}

export type ConnectionState = 'connecting' | 'live' | 'reconnecting' | 'offline';

// ── control plane (docs/control-plane.md) ──────────────────────────────────

export type ControlMode = 'off' | 'open' | 'oidc';

export interface ControlInfo {
  mode: ControlMode;
  login_url: string | null;
  /** False: the hub is behind the login for reading too (OIDC). */
  read_open?: boolean;
}

/** GET /auth/me (F17): who this browser is to the hub. */
export interface MeInfo {
  kind: 'user' | 'device' | 'service' | 'producer' | 'open' | 'none';
  name: string | null;
  owner: string | null;
  can_operate: boolean;
  mode: ControlMode;
  login_url: string | null;
}

export type TokenKind = 'device' | 'service' | 'producer';

export interface MachineTokenInfo {
  id: number;
  kind: TokenKind;
  name: string;
  prefix: string;
  scopes: string[];
  owner_name: string | null;
  created_by: string;
  created_at: number;
  last_used_at: number | null;
  last_used_ip: string | null;
  expires_at: number | null;
  revoked_at: number | null;
}

export interface CreatedToken extends MachineTokenInfo {
  token: string;
}

/** A phone running the app (F19). The push endpoint itself never leaves the hub. */
export interface DeviceInfo {
  id: number;
  name: string | null;
  owner: string | null;
  platform: string;
  model: string | null;
  app_version: string | null;
  push_state: 'none' | 'ok' | 'gone';
  push_host: string | null;
  push_updated_at: number | null;
  created_at: number | null;
  last_used_at: number | null;
  revoked_at: number | null;
}

export interface SessionInfo {
  id: string;
  created_at: number;
  last_seen_at: number;
  expires_at: number;
  ip: string | null;
  user_agent: string | null;
  current: boolean;
}

export type ActionStatus =
  | 'queued'
  | 'running'
  | 'succeeded'
  | 'failed'
  | 'cancelled'
  | 'unknown';

export interface ActionInfo {
  id: number;
  kind: string;
  /** docker:<node_uuid>:<container name> · k8s:<cluster>:<kind>:<ns>:<name> · node:<uuid> */
  target: string;
  label: string;
  params: Record<string, unknown>;
  status: ActionStatus;
  requested_ip: string | null;
  created_at: number;
  started_at: number | null;
  finished_at: number | null;
  result: Record<string, unknown> | null;
  error: string | null;
  log_bytes: number;
  /** Free text the requester attached ("cli:alice"), F13. */
  requested_by?: string | null;
}

/** The last probe of a hostname the gateway serves. */
export interface RouteCheck {
  ok: boolean;
  status: number | null;
  latency_ms: number | null;
  cert_days: number | null;
  checked_at: number;
}

// ── backups (docs/control-plane.md, F15) ───────────────────────────────────

export interface BackupRun {
  ts: number | null;
  duration_s: number | null;
  succeeded: boolean | null;
  /** From the Job log's `bifrost.size=<bytes>` line, when present. */
  size_bytes: number | null;
  job_name: string | null;
  failure_reason: string | null;
}

export interface BackupRow {
  target: string;
  cluster_id: number;
  name: string;
  namespace: string;
  schedule: string | null;
  timezone: string | null;
  suspended: boolean;
  running: boolean;
  last: BackupRun | null;
  last_success: BackupRun | null;
  /** Also known when the Job of that run is gone. */
  last_success_ts: number | null;
  next_ts: number | null;
  /** A scheduled run went by, with its grace, and none has succeeded since. */
  overdue: boolean;
  /** The run it missed, when overdue. */
  due_ts: number | null;
}

export interface InspectEnv {
  name: string;
  /** '•••' when the hub masked it (names matching PASS|SECRET|TOKEN|KEY|PWD). */
  value: string;
  masked: boolean;
}

export interface InspectMount {
  source: string;
  destination: string;
  mode: string;
}

export interface InspectDocker {
  source: 'docker';
  target: string;
  image: string;
  image_id: string;
  created: string | number | null;
  env: InspectEnv[];
  mounts: InspectMount[];
  ports: string[];
  network_mode: string;
  restart_policy: string;
  labels: Record<string, string>;
  cmd: string[];
  entrypoint: string[];
  user: string;
}

export interface InspectK8sContainer {
  name: string;
  ready: boolean;
  restarts: number;
  state: 'running' | 'waiting' | 'terminated' | string;
  reason: string | null;
  message: string | null;
  exit_code: number | null;
  image: string;
}

export interface InspectK8sPod {
  name: string;
  phase: string;
  ready: boolean;
  restarts: number;
  node_name: string | null;
  containers: InspectK8sContainer[];
}

export interface InspectK8sEvent {
  ts: number;
  type: string;
  reason: string;
  message: string;
  object: string;
}

export interface InspectK8s {
  source: 'k8s';
  target: string;
  pods: InspectK8sPod[];
  events: InspectK8sEvent[];
}

export type InspectInfo = InspectDocker | InspectK8s;

export function isK8sInspect(info: InspectInfo): info is InspectK8s {
  return 'pods' in info;
}

export interface EventInfo {
  id: number;
  ts: number;
  kind: string;
  severity: 'info' | 'warning' | string;
  subject: string | null;
  payload: Record<string, unknown>;
}

// ── scaffold and declarative edits (docs/control-plane.md, F12) ────────────

export type ScaffoldResources = 'S' | 'M' | 'L';

export interface ScaffoldMeta {
  group: string;
  icon: string;
  hide: boolean;
}

export interface ScaffoldVolumeK8s {
  name: string;
  mount: string;
  /** Host path; "" → the hub's volumes base for this app. */
  path: string;
}

export interface ScaffoldVolumeDocker {
  path: string;
  mount: string;
}

export interface ScaffoldSpecK8s {
  kind: 'k8s';
  cluster_id: number;
  namespace: string;
  name: string;
  image: string;
  port: number;
  /** "" = no ingress. */
  host: string;
  volumes: ScaffoldVolumeK8s[];
  env: Record<string, string>;
  /** Encrypt-only: values never come back. */
  secrets: Record<string, string>;
  resources: ScaffoldResources;
  meta: ScaffoldMeta;
  replicas: number;
}

export interface ScaffoldSpecDocker {
  kind: 'docker';
  node_uuid: string;
  /** Repo-relative project folder ("docker/paperless"). */
  project_dir: string;
  compose_file: string;
  name: string;
  image: string;
  port: number;
  env: Record<string, string>;
  volumes: ScaffoldVolumeDocker[];
  restart: string;
  labels: Record<string, string>;
}

export type ScaffoldSpec = ScaffoldSpecK8s | ScaffoldSpecDocker;

export interface ScaffoldPreview {
  /** path → content, exactly what the commit would write. */
  files: Record<string, string>;
  warnings: string[];
}

export interface GitopsConfig {
  configmap: { file: string; data: Record<string, string> } | null;
  /** sops only exposes key names; values are write-only. */
  secret: { file: string; keys: string[] } | null;
}

export interface K8sClusterInfo {
  id: number;
  name: string;
  source: string;
  status: string | null;
  enabled: boolean;
  has_credentials: boolean;
}

export interface K8sWorkloadInfo {
  cluster_id: number;
  kind: string;
  namespace: string;
  name: string;
  replicas_desired: number | null;
  replicas_ready: number | null;
  images: string[];
}

/** Notifications (docs/notifications.md, F16). */
export type NotifyStatus = 'ok' | 'fail' | 'warn' | 'info' | 'ask';
export type NotifyChannel = 'alerts' | 'deploys' | 'agents' | 'info';

export interface HubAction {
  id: string;
  label: string;
  kind: string;
  target: string;
  params: Record<string, unknown>;
  destructive: boolean;
}

export interface NotificationItem {
  id: number;
  ts: number;
  source: string;
  topic: string;
  status: NotifyStatus | string;
  severity: 'info' | 'warning' | string;
  category: string;
  channel: NotifyChannel | string;
  title: string;
  body: string;
  project: string | null;
  host: string | null;
  url: string | null;
  tag: string | null;
  actions: HubAction[];
  data: Record<string, unknown>;
  read_at: number | null;
  archived_at: number | null;
  producer: { id: number; name: string } | null;
  source_name: string | null;
}

export interface NotificationDelivery {
  channel: string;
  target: string;
  status: 'pending' | 'sending' | 'sent' | 'failed' | 'gone' | 'skipped' | string;
  attempts: number;
  last_error: string | null;
  sent_at: number | null;
}

export interface NotificationDetail extends NotificationItem {
  deliveries: NotificationDelivery[];
}

export interface NotificationPage {
  items: NotificationItem[];
  next_before_id: number | null;
}

/** What `notify.created` carries on the UI socket. */
export interface NotificationSummary {
  id: number;
  ts: number;
  status: string;
  category: string;
  channel: string;
  title: string;
  project: string | null;
  host: string | null;
  tag: string | null;
}

export interface AlertKind {
  topic: string;
  severity_hint: 'info' | 'warning';
  label: string;
}
