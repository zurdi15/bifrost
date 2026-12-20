/** What the hub pushes (payload v1, docs/notifications.md F19). */
export interface PushPayload {
  v: 1;
  type: 'notification' | 'dismiss' | 'test';
  id?: number;
  ids?: number[];
  kind?: string;
  status?: string;
  category?: string;
  channel?: string;
  title?: string;
  body?: string;
  truncated?: boolean;
  project?: string;
  host?: string;
  tag?: string;
  url?: string;
  actions?: { id: string; label: string }[];
  ts?: number;
}

export type PermissionState = 'granted' | 'denied' | 'prompt';

export interface PushEndpoint {
  url: string;
  p256dh: string;
  auth: string;
}

export interface Distributor {
  id: string;
  name: string;
}

export interface Listener {
  remove(): Promise<void>;
}

export interface NativeEvents {
  pushEndpoint: PushEndpoint;
  pushRegistrationFailed: { reason: string };
  pushUnregistered: Record<string, never>;
  pushReceived: PushPayload;
}

/**
 * The app's own Android plugin (android/app/src/main/java/dev/zurdi/bifrost). A tapped
 * notification, or one of its buttons, opens dev.zurdi.bifrost://notification/<id>[?action=]:
 * it arrives as a deep link.
 */
export interface BifrostNative {
  notificationPermission(): Promise<{ state: PermissionState }>;
  requestNotificationPermission(): Promise<{ state: 'granted' | 'denied' }>;
  pushDistributors(): Promise<{ distributors: Distributor[]; current: string | null }>;
  /** The result arrives as `pushEndpoint` or `pushRegistrationFailed`. */
  pushRegister(opts: { distributor?: string; vapid: string }): Promise<void>;
  pushUnregister(): Promise<void>;
  pushStatus(): Promise<{
    registered: boolean;
    distributor: string | null;
    endpointHost: string | null;
  }>;
  /** Payloads received while the WebView was not running, oldest first; the ring empties. */
  drainReceived(): Promise<{ items: PushPayload[] }>;
  cancelNotifications(opts: { ids: number[] }): Promise<void>;
  vaultSet(opts: { key: string; value: string }): Promise<void>;
  vaultGet(opts: { key: string }): Promise<{ value: string | null }>;
  vaultDelete(opts: { key: string }): Promise<void>;
  authenticate(opts: {
    title: string;
    subtitle?: string;
  }): Promise<{ ok: boolean; error?: string }>;
  /** Device facts for the device row (`/devices/session`). */
  deviceInfo(): Promise<{ model: string; platform: string; appVersion: string }>;
  addListener<E extends keyof NativeEvents>(
    event: E,
    handler: (data: NativeEvents[E]) => void,
  ): Promise<Listener>;
}
