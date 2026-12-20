// The hub's payloads the app reads (hub/app/api). Kept to the fields the app uses.

export type ControlMode = 'off' | 'key' | 'open' | 'oidc';

export interface Health {
  status: string;
  /** Missing on hubs from before the app. */
  version?: string;
  /** Raised when the app needs something an older hub lacks. Missing on hubs before it. */
  api?: number;
}

export interface ControlInfo {
  mode: ControlMode;
  login_url: string | null;
  read_open?: boolean;
}

export interface DeviceSession {
  device_id: number;
  token: string;
  owner: { sub: string; username: string };
  scopes: string[];
  hub: { version: string; api: number; vapid_public_key: string | null };
}

export interface MeInfo {
  kind: 'user' | 'device' | 'service' | 'producer' | 'operator-key' | 'open' | 'none';
  name: string | null;
  owner: string | null;
  can_operate: boolean;
  mode: ControlMode;
}

export interface DeviceMe {
  id: number;
  name: string | null;
  owner: string | null;
  platform: string;
  model: string | null;
  app_version: string | null;
  push_state: 'none' | 'ok' | 'gone';
  push_host: string | null;
}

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
  status: string;
  severity: string;
  category: string;
  channel: string;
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
  source_name: string | null;
}

export interface NotificationDelivery {
  channel: string;
  target: string;
  status: string;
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

/** `notify.created` on the live socket. */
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

export interface LiveSnapshot {
  ts: number;
  samples: Record<string, number>;
}

export interface NodeInfo {
  uuid: string;
  name: string;
  kind: 'agent' | 'endpoint';
  status: string;
  os: string | null;
  arch: string | null;
  agent_version: string | null;
  boot_ts: number | null;
  last_seen: number | null;
  live: LiveSnapshot | null;
  caps?: string[] | null;
}

export interface ContainerMeta {
  name?: string;
  url?: string;
  group?: string;
  hide?: boolean;
}

export interface ArgoInfo {
  name: string;
  sync: string | null;
  health: string | null;
  revision: string | null;
}

export interface ContainerInfo {
  id: string;
  name: string;
  image: string | null;
  state: string | null;
  health: string | null;
  meta: ContainerMeta;
  node_uuid: string;
  node_name: string;
  source?: 'docker' | 'k8s' | 'endpoint' | 'node';
  update?: string | null;
  update_kind?: string | null;
  reason?: string | null;
  stale?: boolean;
  argo?: ArgoInfo | null;
}

export interface FsMount {
  mountpoint: string;
  device: string | null;
  fstype: string | null;
  total_bytes: number | null;
  used_bytes: number | null;
  used_pct: number | null;
  stale: boolean;
}

export interface Snapshot {
  seq: number;
  nodes: NodeInfo[];
  containers: Record<string, ContainerInfo[]>;
  service_cards?: ContainerInfo[];
}

export interface ArgoApp {
  cluster_id: number;
  namespace: string | null;
  name: string;
  path: string | null;
  target_revision: string | null;
  sync_status: string | null;
  health_status: string | null;
  revision: string | null;
  operation: Record<string, unknown>;
  conditions: { type?: string; message?: string }[];
  updated_at: number;
}

export interface UpdateCandidates {
  patch: string | null;
  minor: string | null;
  major: string | null;
  digest: string | null;
}

export interface UpdateRow {
  target: string;
  name: string;
  node_name: string;
  source: 'docker' | 'k8s';
  image: string;
  current: string;
  candidates: UpdateCandidates;
  update: string | null;
  update_kind: string | null;
  git: boolean;
  checked_at: number | null;
}

export type ActionStatus = 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled' | 'unknown';

export interface ActionInfo {
  id: number;
  kind: string;
  target: string;
  label: string;
  status: ActionStatus;
  created_at: number;
  started_at: number | null;
  finished_at: number | null;
  result: Record<string, unknown> | null;
  error: string | null;
}

/** The last frame of /api/ws/actions/{id}. */
export interface ActionFinal {
  status: ActionStatus;
  error: string | null;
  result: Record<string, unknown> | null;
}

export interface InspectDocker {
  source: 'docker';
  image: string;
  ports: string[];
  restart_policy: string;
  mounts: { source: string; destination: string; mode: string }[];
  env: { name: string; value: string; masked: boolean }[];
}

export interface InspectK8sPod {
  name: string;
  phase: string;
  ready: boolean;
  restarts: number;
  node_name: string | null;
  containers: {
    name: string;
    ready: boolean;
    restarts: number;
    state: string;
    reason: string | null;
    message: string | null;
  }[];
}

export interface InspectK8s {
  source: 'k8s';
  pods: InspectK8sPod[];
  events: { ts: number; type: string; reason: string; message: string; object: string }[];
}

export type InspectInfo = InspectDocker | InspectK8s;

export interface WsEvent {
  seq: number;
  topic: string;
  data: Record<string, unknown>;
}

export interface SpeedtestResult {
  download_mbps?: number;
  upload_mbps?: number;
  latency_ms?: number;
  error?: string;
}
