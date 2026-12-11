import { defineStore } from 'pinia';
import { computed, reactive, ref, watch } from 'vue';

import { ApiError, api } from '@/api/client';
import type { ActionInfo, UpdateKind, UpdatePolicy, UpdateRow, UpdateTrack } from '@/api/types';
import { useControlStore } from '@/stores/control';
import { useLiveStore } from '@/stores/live';
import {
  DEFAULT_IGNORE_RE,
  DEFAULT_TRACK,
  applicable,
  bestRef,
  candidateRef,
} from '@/utils/updates';

/** A sweep that never reports back (event lost, hub restarted) stops
 * showing "checking…" after this long. */
const SWEEP_GRACE_MS = 180_000;

/**
 * What the registry proposes and what this browser has picked to apply
 * (docs/control-plane.md, F11). Manual only: nothing here moves a version
 * until apply() turns the selection into one gitops.update action.
 */
export const useUpdatesStore = defineStore('updates', () => {
  const live = useLiveStore();
  const control = useControlStore();

  const rows = ref<UpdateRow[]>([]);
  const loaded = ref(false);
  const error = ref<string | null>(null);
  const sweeping = ref(false);
  let sweepTimer: ReturnType<typeof setTimeout> | null = null;

  // target → full image ref the person chose for it.
  const selection = reactive(new Map<string, string>());

  const count = computed(() => rows.value.filter((r) => !!r.update).length);
  const byTarget = computed(() => new Map(rows.value.map((r) => [r.target, r])));
  const selected = computed(() =>
    [...selection.entries()].map(([target, image]) => ({ target, image })),
  );
  // The `*` policy is not a row; every inherited row carries it.
  const builtinPolicy: UpdatePolicy = { track: DEFAULT_TRACK, ignore_re: DEFAULT_IGNORE_RE, inherited: true };
  const defaultPolicy = ref<UpdatePolicy>(builtinPolicy);

  function rowFor(target: string): UpdateRow | null {
    return byTarget.value.get(target) ?? null;
  }

  let inflight: Promise<void> | null = null;
  let stale = false;

  /** One request at a time: a sweep emits an event per outdated image, and
   * every call made while one is in flight collapses into a single re-read. */
  function load(): Promise<void> {
    if (inflight) {
      stale = true;
      return inflight;
    }
    inflight = (async () => {
      do {
        stale = false;
        await fetchRows();
      } while (stale);
    })().finally(() => (inflight = null));
    return inflight;
  }

  async function fetchRows(): Promise<void> {
    try {
      rows.value = await api.updates();
      error.value = null;
      const inherited = rows.value.find((r) => r.policy.inherited);
      if (inherited) defaultPolicy.value = { ...inherited.policy, inherited: true };
      // A selection that no longer applies (updated meanwhile, pinned) drops.
      for (const target of [...selection.keys()]) {
        const row = byTarget.value.get(target);
        if (!row || !applicable(row)) selection.delete(target);
      }
    } catch (err) {
      error.value = err instanceof Error ? err.message : String(err);
    } finally {
      loaded.value = true;
    }
  }

  /** Pick a candidate for a target: a class, or the policy's best when none
   * is given. False when the row cannot be applied. */
  function choose(target: string, kind: UpdateKind | null = null): boolean {
    const row = rowFor(target);
    if (!row || !applicable(row)) return false;
    const image = kind ? candidateRef(row, kind) : bestRef(row);
    if (!image) return false;
    selection.set(target, image);
    return true;
  }

  function unselect(target: string): void {
    selection.delete(target);
  }

  function toggle(target: string): void {
    if (selection.has(target)) selection.delete(target);
    else choose(target);
  }

  function clearSelection(): void {
    selection.clear();
  }

  /** One action for the whole selection: one commit, then the deploys. */
  async function apply(): Promise<ActionInfo | null> {
    const items = selected.value;
    if (items.length === 0) return null;
    const action = await control.submit(
      () => api.applyUpdates(items),
      `update ${items.length} service${items.length === 1 ? '' : 's'}`,
    );
    if (action) selection.clear();
    return action;
  }

  async function sweep(): Promise<void> {
    if (sweeping.value || !(await control.ensureUnlocked())) return;
    sweeping.value = true;
    try {
      await api.sweepUpdates();
      if (sweepTimer) clearTimeout(sweepTimer);
      sweepTimer = setTimeout(() => (sweeping.value = false), SWEEP_GRACE_MS);
    } catch (err) {
      sweeping.value = false;
      if (err instanceof ApiError) control.notify('control.notice.failed', err.detail ?? err.message);
      else throw err;
    }
  }

  /** Set (track) or clear (null → inherited) the policy of a subject; `*`
   * is the global default. Optimistic: the table moves at once, the hub's
   * answer reloads the truth. */
  async function setPolicy(
    subject: string,
    track: UpdateTrack | null,
    ignore_re?: string,
  ): Promise<boolean> {
    if (!(await control.ensureUnlocked())) return false;
    const before = rows.value;
    const beforeDefault = defaultPolicy.value;
    if (subject === '*') {
      defaultPolicy.value = track
        ? { track, ignore_re: ignore_re ?? beforeDefault.ignore_re, inherited: true }
        : builtinPolicy;
      rows.value = before.map((r) =>
        r.policy.inherited ? { ...r, policy: { ...defaultPolicy.value } } : r,
      );
    } else {
      rows.value = before.map((r) =>
        r.target !== subject
          ? r
          : {
              ...r,
              policy: track
                ? { track, ignore_re: ignore_re ?? r.policy.ignore_re, inherited: false }
                : { ...defaultPolicy.value },
            },
      );
    }
    try {
      if (track) await api.putUpdatePolicy(subject, track, ignore_re);
      else await api.deleteUpdatePolicy(subject);
      await load();
      return true;
    } catch (err) {
      rows.value = before;
      defaultPolicy.value = beforeDefault;
      if (err instanceof ApiError) control.notify('control.notice.failed', err.detail ?? err.message);
      else throw err;
      return false;
    }
  }

  // The bus tells us when the registry moved; the swept event ends "checking…".
  watch(
    () => live.updatesVersion,
    () => void load(),
  );
  watch(
    () => live.sweepVersion,
    () => {
      sweeping.value = false;
      if (sweepTimer) clearTimeout(sweepTimer);
    },
  );

  return {
    rows,
    loaded,
    error,
    sweeping,
    selection,
    selected,
    count,
    defaultPolicy,
    rowFor,
    load,
    choose,
    unselect,
    toggle,
    clearSelection,
    apply,
    sweep,
    setPolicy,
  };
});
