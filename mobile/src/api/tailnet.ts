// The tailnet feed: the types mirror frontend/src/api/tailnet.ts (the hub poller's payload).
import { request } from './client';

export const INTERNET_ID = 'internet';

export interface TailnetDevice {
  id: string;
  name: string;
  fqdn: string;
  hostname: string;
  ips: string[];
  os: string;
  user: string;
  tags: string[];
  online: boolean;
  last_seen: number;
  expires: number;
  key_expiry_disabled: boolean;
  client_version: string;
  update_available: boolean;
  authorized: boolean;
  external: boolean;
  exit_node: boolean;
  routes: string[];
  blocks_incoming: boolean;
}

export interface TailnetEdge {
  src: string;
  dst: string;
  ports: string[];
}

export interface TailnetPolicy {
  rules: number;
  groups: Record<string, number>;
  unresolved: string[];
}

export interface TailnetState {
  configured: boolean;
  error: string | null;
  source: 'api' | 'fixture' | '';
  tailnet: string;
  fetched_at: number;
  devices: TailnetDevice[];
  edges: TailnetEdge[];
  internet: boolean;
  policy: TailnetPolicy | null;
}

export const fetchTailnet = () => request<TailnetState>('/tailnet');
export const refreshTailnet = () =>
  request<TailnetState>('/tailnet/refresh', { method: 'POST', timeoutMs: 30_000 });
