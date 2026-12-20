import { defineStore } from 'pinia';
import { computed, reactive, ref } from 'vue';

import { ApiError, api } from '@/api/client';
import { getOperatorKey, setOperatorKey } from '@/api/operator';
import { UNAUTHORIZED_EVENT } from '@/api/unauthorized';
import type {
  ActionInfo,
  ActionStatus,
  ContainerInfo,
  ControlMode,
  MeInfo,
  NodeInfo,
} from '@/api/types';
import { wsUrl } from '@/api/ws';
import { targetFor } from '@/utils/targets';

/** Finished actions linger in the tray this long before they age out. */
export const TRAY_LINGER_S = 45;

export interface OperatorPromptState {
  error: 'wrong' | 'unavailable' | null;
  busy: boolean;
}

export interface ControlNotice {
  id: number;
  /** i18n key. */
  key: string;
  detail: string | null;
  ts: number;
}

/** Where a login sends the browser back to: this very page. */
function hereForLogin(): string {
  return `${location.pathname}${location.search}${location.hash}`;
}

/**
 * The control plane, client side (docs/control-plane.md): the hub's control
 * mode, who this browser is (an OIDC session, F17) or the deprecated operator
 * key handshake, and the actions this browser is watching. Writes never
 * happen elsewhere — every button ends up in `run()`.
 */
export const useControlStore = defineStore('control', () => {
  const mode = ref<ControlMode>('off');
  const loaded = ref(false);
  // Key accepted by the hub this session (or restored from sessionStorage
  // and re-verified on load).
  const verified = ref(false);

  // Who the hub says we are (GET /auth/me). In 'oidc' mode this alone
  // decides whether writes go through.
  const me = ref<MeInfo | null>(null);
  const loginUrl = ref<string | null>(null);
  const readOpen = ref(true);

  const enabled = computed(() => mode.value !== 'off');
  const unlocked = computed(
    () =>
      mode.value === 'open' ||
      (mode.value === 'key' && verified.value) ||
      (mode.value === 'oidc' && !!me.value?.can_operate),
  );
  const signedIn = computed(() => me.value?.kind === 'user');
  /** OIDC with reading closed and nobody signed in: only the login screen. */
  const needsLogin = computed(
    () => loaded.value && mode.value === 'oidc' && !readOpen.value && !me.value?.can_operate,
  );

  /** Off to the identity provider; it brings the browser back here. */
  function login(): void {
    const url = loginUrl.value ?? '/api/v1/auth/oidc/login';
    location.assign(`${url}?next=${encodeURIComponent(hereForLogin())}`);
  }

  async function logout(): Promise<void> {
    try {
      const { logout_url: next } = await api.logout();
      if (next) {
        location.assign(next);
        return;
      }
    } catch {
      /* the cookie may already be gone: refresh who we are either way */
    }
    await refreshMe();
  }

  async function refreshMe(): Promise<void> {
    try {
      me.value = await api.me();
    } catch {
      me.value = null;
    }
  }

  /** Alert rules and other identity-gated writes that never needed the
   * operator key: only a login is asked for, and only in 'oidc' mode. */
  function ensureIdentity(): Promise<boolean> {
    if (mode.value !== 'oidc') return Promise.resolve(true);
    return ensureUnlocked();
  }

  // ── operator prompt ──
  // The prompt component renders when `prompt` is set and resolves the
  // pending promise through submitKey()/cancelPrompt().
  const prompt = ref<OperatorPromptState | null>(null);
  let resolvePrompt: ((ok: boolean) => void) | null = null;
  let pending: Promise<boolean> | null = null;

  function ensureUnlocked(): Promise<boolean> {
    if (!enabled.value) return Promise.resolve(false);
    if (unlocked.value) return Promise.resolve(true);
    if (mode.value === 'oidc') {
      // Signed in but not an operator: a login would change nothing.
      if (me.value?.kind === 'user') notify('control.notice.forbidden');
      else login();
      return Promise.resolve(false);
    }
    if (!pending) {
      pending = new Promise<boolean>((resolve) => {
        resolvePrompt = resolve;
        prompt.value = { error: null, busy: false };
      }).finally(() => {
        pending = null;
        resolvePrompt = null;
        prompt.value = null;
      });
    }
    return pending;
  }

  async function submitKey(key: string): Promise<void> {
    const state = prompt.value;
    if (!state || state.busy) return;
    state.busy = true;
    state.error = null;
    try {
      const ok = await api.verifyOperator(key.trim());
      if (ok) {
        setOperatorKey(key.trim());
        verified.value = true;
        resolvePrompt?.(true);
      } else {
        state.error = 'wrong';
      }
    } catch (error) {
      // 404: the control plane was switched off under us.
      if (error instanceof ApiError && error.status === 404) mode.value = 'off';
      state.error = 'unavailable';
    } finally {
      if (prompt.value === state) state.busy = false;
    }
  }

  function cancelPrompt(): void {
    resolvePrompt?.(false);
  }

  function forget(): void {
    setOperatorKey(null);
    verified.value = false;
  }

  // ── actions this browser watches ──
  const actions = reactive(new Map<number, ActionInfo>());
  const recent = computed(() =>
    [...actions.values()].sort((a, b) => b.created_at - a.created_at || b.id - a.id),
  );
  const running = computed(() =>
    recent.value.filter((a) => a.status === 'queued' || a.status === 'running'),
  );
  // Rows the user dismissed from the tray (history keeps them).
  const dismissed = reactive(new Set<number>());
  // The action whose log the tray shows expanded.
  const expanded = ref<number | null>(null);

  const notices = ref<ControlNotice[]>([]);
  let noticeSeq = 0;
  function notify(key: string, detail: string | null = null): void {
    notices.value = [
      ...notices.value,
      { id: ++noticeSeq, key, detail, ts: Math.floor(Date.now() / 1000) },
    ];
  }
  function dismissNotice(id: number): void {
    notices.value = notices.value.filter((n) => n.id !== id);
  }

  function isBusy(target: string): boolean {
    return running.value.some((a) => a.target === target);
  }

  function canAct(card: ContainerInfo, node?: NodeInfo | null): boolean {
    if (!enabled.value || !targetFor(card)) return false;
    if (card.source === 'k8s') return true;
    return !!node?.caps?.includes('docker.control');
  }

  // Any 401 from the API means the session is gone: ask who we are again
  // (needsLogin then brings the login screen back when reading is closed).
  if (typeof window !== 'undefined') {
    window.addEventListener(UNAUTHORIZED_EVENT, () => {
      if (mode.value === 'oidc') void refreshMe();
    });
  }

  async function load(): Promise<void> {
    try {
      const info = await api.control();
      mode.value = info.mode;
      loginUrl.value = info.login_url ?? null;
      readOpen.value = info.read_open ?? true;
    } catch {
      mode.value = 'off';
    }
    if (mode.value === 'oidc') await refreshMe();
    loaded.value = true;
    // The hub sends failed logins back as ?login_error=… (App.vue then
    // drops it from the address bar so a reload doesn't repeat it).
    const loginError = new URLSearchParams(location.search).get('login_error');
    if (loginError) {
      const known = ['forbidden', 'expired'].includes(loginError) ? loginError : 'failed';
      notify(`control.notice.login.${known}`);
    }
    if (mode.value === 'key') {
      const stored = getOperatorKey();
      if (stored) {
        try {
          verified.value = await api.verifyOperator(stored);
        } catch {
          verified.value = false;
        }
        if (!verified.value) setOperatorKey(null);
      }
    }
    if (enabled.value && !needsLogin.value) {
      // Whatever was in flight before this page loaded belongs in the tray.
      try {
        const now = Math.floor(Date.now() / 1000);
        for (const action of await api.listActions({ limit: 20 })) {
          const live = action.status === 'queued' || action.status === 'running';
          const fresh = (action.finished_at ?? 0) > now - TRAY_LINGER_S;
          if (live || fresh) actions.set(action.id, action);
        }
      } catch {
        /* history is a nicety */
      }
    }
  }

  /** Submit an action; asks for the operator key first when needed. Returns
   * null when the user cancelled the prompt. */
  function run(
    kind: string,
    target: string,
    label?: string,
    params: Record<string, unknown> = {},
  ): Promise<ActionInfo | null> {
    return submit(() => api.submitAction({ kind, target, params }), label ?? kind);
  }

  /** The shared path of every write: unlock, call, track the action in the
   * tray, turn the hub's refusals into notices. Any endpoint that answers
   * with an action (POST /actions, POST /updates/apply) goes through here. */
  async function submit(
    request: () => Promise<ActionInfo>,
    label?: string,
    retried = false,
  ): Promise<ActionInfo | null> {
    if (!(await ensureUnlocked())) return null;
    try {
      const action = await request();
      actions.set(action.id, { ...action, label: action.label || label || action.kind });
      dismissed.delete(action.id);
      return action;
    } catch (error) {
      if (error instanceof ApiError) {
        // The key stopped being accepted (rotated on the hub): ask again once.
        if ((error.status === 401 || error.status === 403) && mode.value === 'key' && !retried) {
          forget();
          return submit(request, label, true);
        }
        // The session ended (expired, revoked elsewhere): log in again.
        if (error.status === 401 && mode.value === 'oidc') {
          me.value = null;
          login();
          return null;
        }
        if (error.status === 404) {
          mode.value = 'off';
          notify('control.notice.off');
        } else if (error.status === 409) {
          notify('control.notice.noCapability', error.detail);
        } else {
          notify('control.notice.failed', error.detail ?? error.message);
        }
        return null;
      }
      throw error;
    }
  }

  async function cancel(id: number): Promise<void> {
    if (!(await ensureUnlocked())) return;
    try {
      await api.cancelAction(id);
    } catch (error) {
      if (error instanceof ApiError) notify('control.notice.failed', error.detail ?? error.message);
      else throw error;
    }
  }

  /** Bus events (`action.*`) keep the tray live without polling. */
  function applyEvent(topic: string, data: Record<string, unknown>): void {
    if (!topic.startsWith('action.')) return;
    const id = Number(data.id);
    if (!Number.isFinite(id)) return;
    const prev = actions.get(id);
    const now = Math.floor(Date.now() / 1000);
    const fallback: ActionStatus =
      topic === 'action.started' ? 'running' : topic === 'action.failed' ? 'failed' : 'succeeded';
    const status = (typeof data.status === 'string' ? data.status : fallback) as ActionStatus;
    const terminal = status !== 'queued' && status !== 'running';
    actions.set(id, {
      id,
      kind: String(data.kind ?? prev?.kind ?? ''),
      target: String(data.target ?? prev?.target ?? ''),
      label: String(data.label ?? prev?.label ?? ''),
      params: prev?.params ?? {},
      status,
      requested_ip: prev?.requested_ip ?? null,
      created_at: prev?.created_at ?? now,
      started_at: prev?.started_at ?? (status === 'queued' ? null : now),
      finished_at: terminal ? (prev?.finished_at ?? now) : null,
      result: (data.result as Record<string, unknown> | undefined) ?? prev?.result ?? null,
      error: typeof data.error === 'string' ? data.error : terminal ? (prev?.error ?? null) : null,
      log_bytes: prev?.log_bytes ?? 0,
    });
  }

  function dismiss(id: number): void {
    dismissed.add(id);
    if (expanded.value === id) expanded.value = null;
  }

  /** Show an action's log in the tray (fetching the row when unknown). */
  async function openLog(id: number, known?: ActionInfo): Promise<void> {
    if (known) actions.set(id, known);
    else if (!actions.has(id)) {
      try {
        actions.set(id, await api.getAction(id));
      } catch {
        return;
      }
    }
    dismissed.delete(id);
    expanded.value = id;
  }

  /** Live log of one action over /api/ws/actions/{id}. The buffered log is
   * replayed first, then chunks stream until the terminal status frame.
   * Returns the cleanup. */
  function subscribeLog(
    id: number,
    onChunk: (chunk: string) => void,
    onDone: (status: ActionStatus, error: string | null) => void,
  ): () => void {
    const socket = new WebSocket(wsUrl(`/api/ws/actions/${id}`));
    let done = false;
    socket.onmessage = (raw: MessageEvent<string>) => {
      try {
        const frame = JSON.parse(raw.data);
        if (typeof frame.log === 'string') onChunk(frame.log);
        if (typeof frame.status === 'string') {
          done = true;
          onDone(frame.status as ActionStatus, typeof frame.error === 'string' ? frame.error : null);
        }
      } catch {
        /* junk frame */
      }
    };
    socket.onclose = () => {
      if (!done) {
        done = true;
        onDone(actions.get(id)?.status ?? 'unknown', null);
      }
    };
    return () => {
      done = true;
      socket.close();
    };
  }

  return {
    mode,
    loaded,
    verified,
    enabled,
    unlocked,
    me,
    signedIn,
    needsLogin,
    readOpen,
    login,
    logout,
    refreshMe,
    ensureIdentity,
    prompt,
    actions,
    recent,
    running,
    dismissed,
    expanded,
    notices,
    load,
    ensureUnlocked,
    submitKey,
    cancelPrompt,
    forget,
    isBusy,
    canAct,
    run,
    submit,
    cancel,
    applyEvent,
    dismiss,
    notify,
    dismissNotice,
    openLog,
    subscribeLog,
  };
});
