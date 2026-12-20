import type { BifrostNative, Listener, NativeEvents, PushPayload } from './types';

type Handler = (data: never) => void;

/**
 * The browser stand-in (npm run dev): no push, the vault is localStorage, a confirm()
 * stands in for the fingerprint. `emit` lets tests and the dev console fake native events.
 */
export class WebNative implements BifrostNative {
  private handlers = new Map<string, Set<Handler>>();
  private registered = false;
  readonly received: PushPayload[] = [];

  emit<E extends keyof NativeEvents>(event: E, data: NativeEvents[E]): void {
    for (const handler of this.handlers.get(event) ?? [])
      (handler as (d: NativeEvents[E]) => void)(data);
  }

  async addListener<E extends keyof NativeEvents>(
    event: E,
    handler: (data: NativeEvents[E]) => void,
  ): Promise<Listener> {
    const set = this.handlers.get(event) ?? new Set();
    set.add(handler as Handler);
    this.handlers.set(event, set);
    return { remove: async () => void set.delete(handler as Handler) };
  }

  async notificationPermission() {
    return { state: 'granted' as const };
  }

  async requestNotificationPermission() {
    return { state: 'granted' as const };
  }

  async pushDistributors() {
    return { distributors: [], current: null };
  }

  async pushRegister(): Promise<void> {
    this.emit('pushRegistrationFailed', { reason: 'NO_DISTRIBUTOR' });
  }

  async pushUnregister(): Promise<void> {
    this.registered = false;
    this.emit('pushUnregistered', {});
  }

  async pushStatus() {
    return { registered: this.registered, distributor: null, endpointHost: null };
  }

  async drainReceived() {
    return { items: this.received.splice(0) };
  }

  async cancelNotifications(): Promise<void> {}

  async vaultSet({ key, value }: { key: string; value: string }) {
    localStorage.setItem(`bf-vault:${key}`, value);
  }

  async vaultGet({ key }: { key: string }) {
    return { value: localStorage.getItem(`bf-vault:${key}`) };
  }

  async vaultDelete({ key }: { key: string }) {
    localStorage.removeItem(`bf-vault:${key}`);
  }

  async authenticate({ title }: { title: string }) {
    return { ok: window.confirm(title) };
  }

  async deviceInfo() {
    return {
      model: navigator.userAgent.slice(0, 80),
      platform: 'web',
      appVersion: __APP_VERSION__,
    };
  }
}
