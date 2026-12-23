import { request } from './client';
import type {
  ActionInfo,
  AlertKind,
  ArgoApp,
  BackupRow,
  BookmarkInfo,
  CloneRow,
  ContainerInfo,
  CreatedToken,
  DeviceInfo,
  EventInfo,
  GitopsCommit,
  GitopsConfig,
  GitopsDiff,
  GitopsHistoryEntry,
  GitopsInfo,
  GitopsService,
  K8sClusterInfo,
  K8sWorkloadInfo,
  K8sYaml,
  MachineTokenInfo,
  MetricsResponse,
  NodeInfo,
  Resolution,
  ScaffoldPreview,
  ScaffoldSpec,
  SessionInfo,
  TokenKind,
  UpdateTrack,
  ControlInfo,
  DeviceMe,
  DeviceSession,
  FsMount,
  GatewayHistory,
  Health,
  InspectInfo,
  MeInfo,
  NotificationDetail,
  NotificationPage,
  Snapshot,
  SpeedtestResult,
  UpdateRow,
} from './types';
import type {
  AlertRule,
  CronJob,
  DashboardLayout,
  GatewayReport,
  JobRun,
  Threshold,
  WeatherNow,
  WidgetRow,
} from './extra';

export interface InboxQuery {
  limit?: number;
  before_id?: number | null;
  channel?: string | null;
  unread?: boolean | null;
  archived?: boolean;
  tag?: string | null;
}

/** Every endpoint the app calls, typed. Paths are relative to /api/v1. */
export const hub = {
  health: (base?: string) => request<Health>('/health', { base, auth: false, timeoutMs: 8_000 }),
  control: (base?: string) =>
    request<ControlInfo>('/control', { base, auth: false, timeoutMs: 8_000 }),
  loginUrl: (base: string, challenge: string) =>
    `${base}/api/v1/auth/oidc/login?app_challenge=${encodeURIComponent(challenge)}`,
  deviceSession: (
    base: string,
    body: {
      code: string;
      verifier: string;
      name: string;
      platform: string;
      model: string;
      app_version: string;
    },
  ) => request<DeviceSession>('/devices/session', { base, method: 'POST', body, auth: false }),
  logout: () => request<{ logout_url: string | null }>('/auth/logout', { method: 'POST' }),
  me: () => request<MeInfo>('/auth/me'),
  deviceMe: () => request<DeviceMe>('/devices/me'),
  vapid: () => request<{ public_key: string }>('/push/vapid'),
  setPush: (body: { endpoint: string; p256dh: string; auth: string }) =>
    request<void>('/devices/me/push', { method: 'PUT', body }),
  clearPush: () => request<void>('/devices/me/push', { method: 'DELETE' }),
  testPush: () => request<void>('/devices/me/test', { method: 'POST' }),

  notifications: (query: InboxQuery = {}) =>
    request<NotificationPage>('/notifications', { query: { limit: 50, ...query } }),
  notification: (id: number) => request<NotificationDetail>(`/notifications/${id}`),
  unread: () => request<{ count: number }>('/notifications/unread'),
  markRead: (body: { ids?: number[]; all_before_id?: number }) =>
    request<{ updated: number }>('/notifications/read', { method: 'POST', body }),
  archive: (id: number) => request<void>(`/notifications/${id}/archive`, { method: 'POST' }),
  unarchive: (id: number) => request<void>(`/notifications/${id}/unarchive`, { method: 'POST' }),

  snapshot: () => request<Snapshot>('/snapshot', { timeoutMs: 20_000 }),
  nodeFs: (uuid: string) => request<FsMount[]>(`/nodes/${uuid}/fs`),
  speedtest: (uuid: string) =>
    request<SpeedtestResult>(`/nodes/${uuid}/speedtest`, { method: 'POST', timeoutMs: 90_000 }),
  inspect: (target: string) =>
    request<InspectInfo>('/inspect', { query: { target }, timeoutMs: 20_000 }),
  argo: () => request<ArgoApp[]>('/k8s/argo'),
  updates: () => request<UpdateRow[]>('/updates'),
  applyUpdates: (items: { target: string; image: string }[]) =>
    request<ActionInfo>('/updates/apply', { method: 'POST', body: { items } }),
  action: (kind: string, target: string, params: Record<string, unknown> = {}) =>
    request<ActionInfo>('/actions', { method: 'POST', body: { kind, target, params } }),
  getAction: (id: number) => request<ActionInfo>(`/actions/${id}`),
  actionLog: (id: number) => request<string>(`/actions/${id}/log`),
  listActions: (query: { target?: string; kind?: string; status?: string; limit?: number } = {}) =>
    request<ActionInfo[]>('/actions', { query }),
  cancelAction: (id: number) => request<void>(`/actions/${id}/cancel`, { method: 'POST' }),

  // ── nodes ──
  node: (uuid: string) => request<NodeInfo>(`/nodes/${uuid}`),
  patchNode: (
    uuid: string,
    body: { name?: string; url?: string; approve?: boolean; ui_port?: number },
  ) => request<NodeInfo>(`/nodes/${uuid}`, { method: 'PATCH', body }),
  deleteNode: (uuid: string) => request<void>(`/nodes/${uuid}`, { method: 'DELETE' }),
  addEndpoint: (body: { name: string; checks: { kind: string; target: string }[] }) =>
    request<NodeInfo>('/nodes/endpoints', { method: 'POST', body }),
  metrics: (node: string, names: string[], from: number, to?: number, res: Resolution = 'auto') =>
    request<MetricsResponse>('/metrics', {
      query: { node, m: names.join(','), from, to, res },
      timeoutMs: 20_000,
    }),

  // ── dashboard ──
  dashboard: () => request<DashboardLayout>('/dashboard'),
  bookmarks: () => request<BookmarkInfo[]>('/bookmarks'),
  createBookmark: (body: { name: string; url: string; icon?: string; group?: string }) =>
    request<BookmarkInfo>('/bookmarks', { method: 'POST', body }),
  patchBookmark: (
    id: number,
    body: { name?: string; url?: string; icon?: string; group?: string; position?: number },
  ) => request<BookmarkInfo>(`/bookmarks/${id}`, { method: 'PATCH', body }),
  deleteBookmark: (id: number) => request<void>(`/bookmarks/${id}`, { method: 'DELETE' }),
  resolveIcons: (names: string[]) =>
    request<Record<string, string | null>>('/icons', { query: { names: names.join(',') } }),
  putServiceMeta: (
    nodeUuid: string,
    key: string,
    body: { name?: string; icon?: string; url?: string; group?: string; hide?: boolean },
  ) =>
    request<ContainerInfo>(
      `/containers/${encodeURIComponent(nodeUuid)}/${encodeURIComponent(key)}/meta`,
      { method: 'PUT', body },
    ),
  widgets: () => request<WidgetRow[]>('/widgets'),
  widgetData: <T>(id: number) => request<T>(`/widgets/${id}/data`),
  weather: (lat: number, lon: number) => request<WeatherNow>('/weather', { query: { lat, lon } }),

  // ── access ──
  sessions: () => request<SessionInfo[]>('/auth/sessions'),
  revokeSession: (id: string) => request<void>(`/auth/sessions/${id}`, { method: 'DELETE' }),
  tokens: (kind?: TokenKind) => request<MachineTokenInfo[]>('/tokens', { query: { kind } }),
  createToken: (body: { kind: 'service' | 'producer'; name: string; scopes?: string[] }) =>
    request<CreatedToken>('/tokens', { method: 'POST', body }),
  revokeToken: (id: number) => request<void>(`/tokens/${id}`, { method: 'DELETE' }),
  devices: () => request<DeviceInfo[]>('/devices'),
  revokeDevice: (id: number) => request<void>(`/devices/${id}`, { method: 'DELETE' }),

  // ── alerts ──
  alertKinds: () => request<AlertKind[]>('/alert-kinds'),
  alertRules: () => request<AlertRule[]>('/alert-rules'),
  createAlertRule: (body: Omit<AlertRule, 'id' | 'enabled' | 'cooldown_s'>) =>
    request<AlertRule>('/alert-rules', { method: 'POST', body }),
  patchAlertRule: (id: number, body: Partial<AlertRule>) =>
    request<AlertRule>(`/alert-rules/${id}`, { method: 'PATCH', body }),
  deleteAlertRule: (id: number) => request<void>(`/alert-rules/${id}`, { method: 'DELETE' }),
  testAlertRule: (id: number) => request<void>(`/alert-rules/${id}/test`, { method: 'POST' }),
  thresholds: () => request<Threshold[]>('/thresholds'),
  createThreshold: (body: Omit<Threshold, 'id' | 'enabled' | 'node'>) =>
    request<Threshold>('/thresholds', { method: 'POST', body }),
  patchThreshold: (id: number, body: Partial<Threshold>) =>
    request<Threshold>(`/thresholds/${id}`, { method: 'PATCH', body }),
  deleteThreshold: (id: number) => request<void>(`/thresholds/${id}`, { method: 'DELETE' }),
  events: (query: { from?: number; kind?: string; limit?: number } = {}) =>
    request<EventInfo[]>('/events', { query }),

  // ── k8s, jobs, gateway ──
  k8sClusters: () => request<K8sClusterInfo[]>('/k8s/clusters'),
  k8sWorkloads: () => request<K8sWorkloadInfo[]>('/k8s/workloads'),
  cronjobs: () => request<CronJob[]>('/k8s/cronjobs'),
  cronjobRuns: (id: number) => request<JobRun[]>(`/k8s/cronjobs/${id}/runs`),
  backups: () => request<BackupRow[]>('/k8s/backups', { timeoutMs: 20_000 }),
  k8sYaml: (target: string) => request<K8sYaml>('/k8s/yaml', { query: { target } }),
  gateway: () => request<GatewayReport>('/gateway/report'),
  gatewayHistory: (host: string, from: number, to: number) =>
    request<GatewayHistory>('/gateway/history', { query: { host, from, to }, timeoutMs: 20_000 }),

  // ── GitOps ──
  gitops: () => request<GitopsInfo>('/gitops'),
  gitopsCommits: (target?: string, limit?: number) =>
    request<GitopsCommit[]>('/gitops/commits', { query: { target, limit } }),
  gitopsService: (target: string) =>
    request<GitopsService>('/gitops/service', { query: { target } }),
  gitopsFile: (path: string) => request<string>('/gitops/file', { query: { path } }),
  gitopsHistory: (path: string, limit?: number) =>
    request<GitopsHistoryEntry[]>('/gitops/history', { query: { path, limit } }),
  putGitopsFile: (body: { path: string; content: string; message?: string; base_sha?: string }) =>
    request<ActionInfo>('/gitops/file', { method: 'PUT', body }),
  gitopsClones: () => request<CloneRow[]>('/gitops/clones'),
  gitopsDiff: (target: string) => request<GitopsDiff>('/gitops/diff', { query: { target } }),
  gitopsConfig: (target: string) => request<GitopsConfig>('/gitops/config', { query: { target } }),
  scaffoldPreview: (spec: ScaffoldSpec) =>
    request<ScaffoldPreview>('/gitops/scaffold/preview', { method: 'POST', body: spec }),

  // ── updates ──
  putUpdatePolicy: (subject: string, track: UpdateTrack, ignore_re?: string) =>
    request<void>('/updates/policy', { method: 'PUT', body: { subject, track, ignore_re } }),
  deleteUpdatePolicy: (subject: string) =>
    request<void>(`/updates/policy/${encodeURIComponent(subject)}`, { method: 'DELETE' }),
  sweepUpdates: () => request<void>('/updates/sweep', { method: 'POST' }),
};
