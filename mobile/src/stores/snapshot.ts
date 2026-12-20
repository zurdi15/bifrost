import { defineStore } from 'pinia';
import { computed, ref } from 'vue';

import { OfflineError } from '../api/client';
import { hub } from '../api/hub';
import type { ArgoApp, NodeInfo, Snapshot } from '../api/types';
import { servicesFromSnapshot } from '../domain/services';
import { cacheGet, cacheSet } from '../lib/cache';

const CACHE_KEY = 'snapshot';

/** Topics after which the services or nodes on screen are out of date. */
const RELOAD_TOPICS = new Set([
  'node.status',
  'node.deleted',
  'containers.updated',
  'container.event',
  'k8s.synced',
  'k8s.argo.updated',
  'k8s.workload.failing',
  'k8s.workload.recovered',
  'action.finished',
  'deploy.finished',
  'deploy.failed',
  'deploy.synced',
  'updates.swept',
  'image.update',
]);

export const useSnapshot = defineStore('snapshot', () => {
  const snapshot = ref<Snapshot | null>(null);
  const argo = ref<ArgoApp[]>([]);
  const fetchedAt = ref<number | null>(null);
  const loading = ref(false);
  const offline = ref(false);
  const error = ref<string | null>(null);
  let timer: ReturnType<typeof setTimeout> | null = null;

  const services = computed(() => (snapshot.value ? servicesFromSnapshot(snapshot.value) : []));
  const nodes = computed<NodeInfo[]>(() =>
    [...(snapshot.value?.nodes ?? [])].sort((a, b) => a.name.localeCompare(b.name)),
  );

  async function restore() {
    const cached = await cacheGet<{ snapshot: Snapshot; argo: ArgoApp[]; fetchedAt: number }>(
      CACHE_KEY,
    );
    if (cached && !snapshot.value) {
      snapshot.value = cached.snapshot;
      argo.value = cached.argo ?? [];
      fetchedAt.value = cached.fetchedAt;
    }
  }

  async function load() {
    loading.value = true;
    error.value = null;
    try {
      const [snap, apps] = await Promise.all([hub.snapshot(), hub.argo().catch(() => argo.value)]);
      snapshot.value = snap;
      argo.value = apps;
      fetchedAt.value = Date.now();
      offline.value = false;
      void cacheSet(CACHE_KEY, { snapshot: snap, argo: apps, fetchedAt: fetchedAt.value });
    } catch (err) {
      offline.value = err instanceof OfflineError;
      error.value = offline.value ? null : String((err as Error).message);
    } finally {
      loading.value = false;
    }
  }

  /** Many events arrive in bursts: one reload a moment after the last. */
  function reloadSoon() {
    if (timer) clearTimeout(timer);
    timer = setTimeout(() => {
      timer = null;
      void load();
    }, 1500);
  }

  function applyEvent(topic: string, data: Record<string, unknown>) {
    if (topic === 'metrics.live' && snapshot.value) {
      const node = snapshot.value.nodes.find((n) => n.uuid === data.uuid);
      if (node)
        node.live = { ts: Number(data.ts), samples: data.samples as Record<string, number> };
      return;
    }
    if (RELOAD_TOPICS.has(topic)) reloadSoon();
  }

  function reset() {
    snapshot.value = null;
    argo.value = [];
    fetchedAt.value = null;
  }

  return {
    snapshot,
    argo,
    fetchedAt,
    loading,
    offline,
    error,
    services,
    nodes,
    restore,
    load,
    reloadSoon,
    applyEvent,
    reset,
  };
});
