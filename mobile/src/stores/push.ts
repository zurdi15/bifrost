import { defineStore } from 'pinia';
import { ref } from 'vue';

import { hub } from '../api/hub';
import type { DeviceMe } from '../api/types';
import {
  native,
  type Distributor,
  type PermissionState,
  type PushEndpoint,
  type PushPayload,
} from '../native';
import { useSession } from './session';

const ENABLED_KEY = 'push-enabled';
const TEST_WAIT_MS = 30_000;

export type TestResult = 'received' | 'not-received' | 'hub-failed';

export const usePush = defineStore('push', () => {
  const permission = ref<PermissionState>('prompt');
  const distributors = ref<Distributor[]>([]);
  const current = ref<string | null>(null);
  const registered = ref(false);
  const endpointHost = ref<string | null>(null);
  const device = ref<DeviceMe | null>(null);
  const failure = ref<string | null>(null);
  const busy = ref(false);

  let waitingEndpoint: ((endpoint: PushEndpoint | null) => void) | null = null;
  let waitingTest: (() => void) | null = null;

  /** Native events: wired once, before anything registers. */
  async function listen(onPayload: (payload: PushPayload) => void) {
    await native.addListener('pushEndpoint', (endpoint) => {
      void sendEndpoint(endpoint);
      waitingEndpoint?.(endpoint);
    });
    await native.addListener('pushRegistrationFailed', ({ reason }) => {
      failure.value = reason;
      waitingEndpoint?.(null);
    });
    await native.addListener('pushUnregistered', () => {
      registered.value = false;
      // The distributor dropped us (ntfy removed, say): the hub stops pushing here.
      const session = useSession();
      if (session.saved?.token && !session.leaving) void hub.clearPush().catch(() => undefined);
    });
    await native.addListener('pushReceived', (payload) => {
      if (payload.type === 'test') waitingTest?.();
      onPayload(payload);
    });
  }

  async function sendEndpoint(endpoint: PushEndpoint) {
    try {
      await hub.setPush({ endpoint: endpoint.url, p256dh: endpoint.p256dh, auth: endpoint.auth });
      registered.value = true;
      endpointHost.value = new URL(endpoint.url).host;
    } catch {
      failure.value = 'HUB_REJECTED';
    }
  }

  async function refresh() {
    permission.value = (await native.notificationPermission()).state;
    const list = await native.pushDistributors();
    distributors.value = list.distributors;
    current.value = list.current;
    const status = await native.pushStatus();
    registered.value = status.registered;
    endpointHost.value = status.endpointHost;
    device.value = await hub.deviceMe().catch(() => null);
  }

  async function askPermission(): Promise<boolean> {
    permission.value = (await native.requestNotificationPermission()).state;
    return permission.value === 'granted';
  }

  /** Registers with the distributor and hands the endpoint to the hub; false with `failure` set. */
  async function enable(distributor?: string): Promise<boolean> {
    const session = useSession();
    failure.value = null;
    busy.value = true;
    try {
      const vapid = session.saved?.vapid ?? (await hub.vapid()).public_key;
      if (vapid !== session.saved?.vapid) await session.update({ vapid });
      const endpoint = await new Promise<PushEndpoint | null>((resolve) => {
        const timer = setTimeout(() => {
          failure.value ??= 'DISTRIBUTOR_SILENT';
          resolve(null);
        }, 20_000);
        waitingEndpoint = (value) => {
          clearTimeout(timer);
          resolve(value);
        };
        native.pushRegister({ distributor, vapid }).catch((error: Error) => {
          failure.value = error.message || 'INTERNAL_ERROR';
          waitingEndpoint?.(null);
        });
      });
      waitingEndpoint = null;
      if (!endpoint) return false;
      await sendEndpoint(endpoint);
      if (failure.value) return false;
      await native.vaultSet({ key: ENABLED_KEY, value: '1' });
      await refresh();
      return true;
    } finally {
      busy.value = false;
    }
  }

  async function disable() {
    await native.vaultDelete({ key: ENABLED_KEY });
    await native.pushUnregister();
    await hub.clearPush().catch(() => undefined);
    registered.value = false;
    endpointHost.value = null;
  }

  /**
   * Every start: register again (the distributor answers with the current endpoint, which the
   * listener sends to the hub). A rotation while the app was closed was sent natively already.
   */
  async function resync() {
    const { value } = await native.vaultGet({ key: ENABLED_KEY });
    const session = useSession();
    if (value !== '1' || !session.saved?.vapid) return;
    await native
      .pushRegister({ distributor: current.value ?? undefined, vapid: session.saved.vapid })
      .catch(() => undefined);
  }

  /** Asks the hub for a test push and waits for it to arrive here. */
  async function test(): Promise<TestResult> {
    try {
      await hub.testPush();
    } catch {
      return 'hub-failed';
    }
    return new Promise((resolve) => {
      const timer = setTimeout(() => {
        waitingTest = null;
        resolve('not-received');
      }, TEST_WAIT_MS);
      waitingTest = () => {
        clearTimeout(timer);
        waitingTest = null;
        resolve('received');
      };
    });
  }

  return {
    permission,
    distributors,
    current,
    registered,
    endpointHost,
    device,
    failure,
    busy,
    listen,
    refresh,
    askPermission,
    enable,
    disable,
    resync,
    test,
  };
});
