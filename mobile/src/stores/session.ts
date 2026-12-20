import { Browser } from '@capacitor/browser';
import { defineStore } from 'pinia';
import { computed, ref } from 'vue';

import { ApiError, configure, whenUnauthorized } from '../api/client';
import { hub } from '../api/hub';
import type { ControlMode, Health } from '../api/types';
import { cacheClear } from '../lib/cache';
import { challengeOf, newVerifier } from '../lib/pkce';
import { isAndroid, native } from '../native';

/** The API level this app needs from the hub (hub/app/api/health.py API_LEVEL). */
export const NEEDS_API = 1;

// 'key': a hub before 0.36, when the operator key still existed. Still Bifrost, no login.
const MODES: readonly string[] = ['off', 'key', 'open', 'oidc'];

const KEYS = { session: 'session', pending: 'pending-login' } as const;

interface Saved {
  hubUrl: string;
  token: string | null;
  deviceId: number | null;
  owner: string | null;
  mode: ControlMode;
  hubVersion: string | null;
  vapid: string | null;
}

export type HubProblem =
  'unreachable' | 'not-bifrost' | 'too-old' | 'too-old-no-login' | 'no-login' | 'insecure-login';

export interface HubCheck {
  url: string;
  mode: ControlMode;
  version: string;
  problem: HubProblem | null;
}

export const useSession = defineStore('session', () => {
  const saved = ref<Saved | null>(null);
  const ready = ref(false);
  const loginError = ref<string | null>(null);
  const loggingIn = ref(false);
  /** Set when the hub refused the token (revoked from the dashboard). */
  const revoked = ref(false);
  /** Signing out: the hub already forgets this phone's push, nobody needs telling. */
  const leaving = ref(false);

  const signedIn = computed(
    () => !!saved.value && (saved.value.mode === 'open' || !!saved.value.token),
  );
  const hubUrl = computed(() => saved.value?.hubUrl ?? '');
  const insecure = computed(() => hubUrl.value.startsWith('http://'));

  function apply(value: Saved | null) {
    saved.value = value;
    configure({ baseUrl: value?.hubUrl ?? '', token: value?.token ?? null });
  }

  async function persist(value: Saved | null) {
    apply(value);
    if (value) await native.vaultSet({ key: KEYS.session, value: JSON.stringify(value) });
    else await native.vaultDelete({ key: KEYS.session });
  }

  async function load() {
    const { value } = await native.vaultGet({ key: KEYS.session });
    if (value) {
      try {
        apply(JSON.parse(value) as Saved);
      } catch {
        apply(null);
      }
    }
    whenUnauthorized(() => {
      if (saved.value?.token) revoked.value = true;
    });
    ready.value = true;
  }

  /**
   * What the onboarding needs to know about a URL before logging in there. A Bifrost hub is
   * told apart by its two open endpoints together: /health says ok and /control names a mode.
   * Hubs from before the app answer /health without `version` or `api`: they are still Bifrost,
   * just too old, and the person should hear that rather than "not a hub".
   */
  async function check(url: string): Promise<HubCheck> {
    const base: HubCheck = { url, mode: 'off', version: '', problem: null };
    let health: Health;
    try {
      health = await hub.health(url);
    } catch (error) {
      return { ...base, problem: error instanceof ApiError ? 'not-bifrost' : 'unreachable' };
    }
    if (health?.status !== 'ok') return { ...base, problem: 'not-bifrost' };
    let mode: ControlMode;
    try {
      mode = (await hub.control(url)).mode;
    } catch {
      return { ...base, problem: 'not-bifrost' };
    }
    if (!MODES.includes(mode)) return { ...base, problem: 'not-bifrost' };
    const version = typeof health.version === 'string' ? health.version : '';
    const canLogin = mode === 'oidc' || mode === 'open';
    if ((health.api ?? 0) < NEEDS_API)
      return { ...base, mode, version, problem: canLogin ? 'too-old' : 'too-old-no-login' };
    if (!canLogin) return { ...base, mode, version, problem: 'no-login' };
    return { ...base, mode, version };
  }

  /** Open mode: nothing to log into; the app reads and writes like any browser would. */
  async function connectOpen(check: HubCheck) {
    await persist({
      hubUrl: check.url,
      token: null,
      deviceId: null,
      owner: null,
      mode: 'open',
      hubVersion: check.version,
      vapid: null,
    });
  }

  /** OIDC: the login runs in the browser; the hub sends it back as dev.zurdi.bifrost://auth. */
  async function startLogin(url: string) {
    loginError.value = null;
    const verifier = newVerifier();
    await native.vaultSet({
      key: KEYS.pending,
      value: JSON.stringify({ url, verifier, at: Date.now() }),
    });
    loggingIn.value = true;
    const target = hub.loginUrl(url, await challengeOf(verifier));
    if (isAndroid) await Browser.open({ url: target });
    else window.open(target, '_blank', 'noopener');
  }

  async function finishLogin(code: string | null, error: string | null): Promise<boolean> {
    loggingIn.value = false;
    if (isAndroid) await Browser.close().catch(() => undefined);
    const { value } = await native.vaultGet({ key: KEYS.pending });
    await native.vaultDelete({ key: KEYS.pending });
    if (error || !code) {
      loginError.value = error ?? 'failed';
      return false;
    }
    if (!value) {
      loginError.value = 'expired';
      return false;
    }
    const pending = JSON.parse(value) as { url: string; verifier: string; at: number };
    if (Date.now() - pending.at > 10 * 60_000) {
      loginError.value = 'expired';
      return false;
    }
    try {
      const info = await native.deviceInfo();
      const answer = await hub.deviceSession(pending.url, {
        code,
        verifier: pending.verifier,
        name: info.model,
        platform: info.platform,
        model: info.model,
        app_version: info.appVersion,
      });
      revoked.value = false;
      await persist({
        hubUrl: pending.url,
        token: answer.token,
        deviceId: answer.device_id,
        owner: answer.owner.username,
        mode: 'oidc',
        hubVersion: answer.hub.version,
        vapid: answer.hub.vapid_public_key,
      });
      return true;
    } catch (err) {
      loginError.value =
        err instanceof ApiError ? (err.status === 403 ? 'forbidden' : 'failed') : 'unreachable';
      return false;
    }
  }

  async function update(patch: Partial<Saved>) {
    if (saved.value) await persist({ ...saved.value, ...patch });
  }

  /** Sign out here: the hub revokes this phone's token (and its push) first, if it can. */
  async function logout() {
    leaving.value = true;
    try {
      if (saved.value?.token && !revoked.value) await hub.logout().catch(() => undefined);
      await native.pushUnregister().catch(() => undefined);
      await cacheClear();
      revoked.value = false;
      await persist(null);
    } finally {
      leaving.value = false;
    }
  }

  return {
    saved,
    ready,
    loginError,
    loggingIn,
    revoked,
    leaving,
    signedIn,
    hubUrl,
    insecure,
    load,
    check,
    connectOpen,
    startLogin,
    finishLogin,
    update,
    logout,
  };
});
