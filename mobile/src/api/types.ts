/**
 * The hub's payloads. `hub-types.ts` is a verbatim copy of the web's frontend/src/api/types.ts
 * (a test fails when they part ways: copy it over); what only the app reads lives here.
 */
import type { ActionStatus } from './hub-types';

export * from './hub-types';

export interface Health {
  status: string;
  /** Missing on hubs from before the app. */
  version?: string;
  /** Raised when the app needs something an older hub lacks. Missing on hubs before it. */
  api?: number;
}

export interface DeviceSession {
  device_id: number;
  token: string;
  owner: { sub: string; username: string };
  scopes: string[];
  hub: { version: string; api: number; vapid_public_key: string | null };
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

/** The last frame of /api/ws/actions/{id}. */
export interface ActionFinal {
  status: ActionStatus;
  error: string | null;
  result: Record<string, unknown> | null;
}

export interface SpeedtestResult {
  download_mbps?: number;
  upload_mbps?: number;
  latency_ms?: number;
  error?: string;
}
