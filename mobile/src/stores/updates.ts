import { toast } from 'audhumla';
import { defineStore } from 'pinia';
import { computed, reactive, ref, watch } from 'vue';

import { ApiError } from '../api/client';
import { hub } from '../api/hub';
import type { UpdateKind, UpdatePolicy, UpdateRow, UpdateTrack } from '../api/types';
import { i18n } from '../i18n';
import { useActions } from './actions';
import { useSnapshot } from './snapshot';
import {
  DEFAULT_IGNORE_RE,
  DEFAULT_TRACK,
  applicable,
  bestRef,
  candidateRef,
} from '../utils/updates';

/** A sweep that never reports back stops showing "checking…" after this long. */
const SWEEP_GRACE_MS = 180_000;

/**
 * The web's updates store: what the registry proposes, the policies, and what this phone picked
 * to apply. Nothing moves a version until apply() turns the selection into one action.
 */
export const useUpdates = defineStore('updates', () => {
  const snapshot = useSnapshot();
  const actions = useActions();
  const t = i18n.global.t;
  const rows = ref<UpdateRow[]>([]);
  const loaded = ref(false);
  const loading = ref(false);
  const error = ref<string | null>(null);
  const sweeping = ref(false);
  let sweepTimer: ReturnType<typeof setTimeout> | null = null;
  const selection = reactive(new Map<string, string>());
  const count = computed(() => rows.value.filter((r) => !!r.update).length);
  const byTarget = computed(() => new Map(rows.value.map((r) => [r.target, r])));
  const selected = computed(() =>
    [...selection.entries()].map(([target, image]) => ({ target, image })),
  );
  const builtinPolicy: UpdatePolicy = {
    track: DEFAULT_TRACK,
    ignore_re: DEFAULT_IGNORE_RE,
    inherited: true,
  };
  const defaultPolicy = ref<UpdatePolicy>(builtinPolicy);

  const rowFor = (target: string): UpdateRow | null => byTarget.value.get(target) ?? null;

  let inflight: Promise<void> | null = null;
  let stale = false;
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

  async function fetchRows() {
    loading.value = true;
    try {
      rows.value = await hub.updates();
      error.value = null;
      const inherited = rows.value.find((r) => r.policy.inherited);
      if (inherited) defaultPolicy.value = { ...inherited.policy, inherited: true };
      for (const target of [...selection.keys()]) {
        const row = byTarget.value.get(target);
        if (!row || !applicable(row)) selection.delete(target);
      }
    } catch (err) {
      error.value = (err as Error).message;
    } finally {
      loaded.value = true;
      loading.value = false;
    }
  }

  function choose(target: string, kind: UpdateKind | null = null): boolean {
    const row = rowFor(target);
    if (!row || !applicable(row)) return false;
    const image = kind ? candidateRef(row, kind) : bestRef(row);
    if (!image) return false;
    selection.set(target, image);
    return true;
  }
  const unselect = (target: string) => selection.delete(target);
  const toggle = (target: string) =>
    selection.has(target) ? selection.delete(target) : choose(target);
  const clearSelection = () => selection.clear();

  async function apply() {
    const items = selected.value;
    if (!items.length) return null;
    const label = t('updates.applyLabel', { n: items.length }, items.length);
    const outcome = await actions.run('updates:apply', {
      question: t('actions.ask', { label }),
      description: items.map((i) => i.image).join('\n'),
      confirmLabel: label,
      submit: () => hub.applyUpdates(items),
    });
    if (outcome?.action) selection.clear();
    return outcome;
  }

  async function sweep() {
    if (sweeping.value) return;
    sweeping.value = true;
    try {
      await hub.sweepUpdates();
      if (sweepTimer) clearTimeout(sweepTimer);
      sweepTimer = setTimeout(() => (sweeping.value = false), SWEEP_GRACE_MS);
    } catch (err) {
      sweeping.value = false;
      toast({ title: t('actions.refused'), description: (err as Error).message, tone: 'danger' });
    }
  }

  /** Set (track) or clear (null → inherited) a subject's policy; `*` is the default. Optimistic. */
  async function setPolicy(
    subject: string,
    track: UpdateTrack | null,
    ignore_re?: string,
  ): Promise<boolean> {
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
      if (track) await hub.putUpdatePolicy(subject, track, ignore_re);
      else await hub.deleteUpdatePolicy(subject);
      await load();
      return true;
    } catch (err) {
      rows.value = before;
      defaultPolicy.value = beforeDefault;
      const description = err instanceof ApiError ? err.detail : String(err);
      toast({ title: t('actions.refused'), description, tone: 'danger' });
      return false;
    }
  }

  watch(
    () => snapshot.versions.updates,
    () => {
      sweeping.value = false;
      if (sweepTimer) clearTimeout(sweepTimer);
      void load();
    },
  );

  return {
    rows,
    loaded,
    loading,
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
