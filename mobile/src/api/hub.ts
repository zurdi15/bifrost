import { request } from './client';
import type {
  ActionInfo,
  ArgoApp,
  ControlInfo,
  DeviceMe,
  DeviceSession,
  FsMount,
  Health,
  InspectInfo,
  MeInfo,
  NotificationDetail,
  NotificationPage,
  Snapshot,
  SpeedtestResult,
  UpdateRow,
} from './types';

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
};
