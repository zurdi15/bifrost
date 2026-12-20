import { defineStore } from 'pinia';
import { computed, reactive, ref, shallowRef } from 'vue';

import { OfflineError } from '../api/client';
import { hub } from '../api/hub';
import type {
  ArgoApp,
  ContainerInfo,
  DiskInfo,
  FsMount,
  NodeInfo,
  Snapshot,
  WsEvent,
} from '../api/types';
import { servicesFromSnapshot } from '../domain/services';
import { cacheGet, cacheSet } from '../lib/cache';
import { useMetrics } from './metrics';

const CACHE_KEY = 'snapshot';
const FEED_SIZE = 300;

/** Topics after which the cards or nodes on screen are out of date. */
const RELOAD_TOPICS = new Set([
  'node.status',
  'node.deleted',
  'container.event',
  'k8s.synced',
  'k8s.stale',
  'k8s.argo.updated',
  'k8s.drift.updated',
  'k8s.workload.failing',
  'k8s.workload.recovered',
  'action.finished',
  'deploy.finished',
  'deploy.failed',
  'deploy.synced',
  'updates.swept',
  'gitops.commit',
]);

const MACHINE_SOURCES = new Set(['node', 'endpoint']);

/** What the web's live store holds, for the app: the snapshot, kept current by the socket. */
export const useSnapshot = defineStore('snapshot', () => {
  const snapshot = ref<Snapshot | null>(null);
  const argo = ref<ArgoApp[]>([]);
  const orders = ref<Record<string, string[]>>({});
  const fs = reactive(new Map<string, FsMount[]>());
  const fetchedAt = ref<number | null>(null);
  const loading = ref(false);
  const offline = ref(false);
  const error = ref<string | null>(null);
  /** Bus events, newest first, for the Events screen; metric frames never qualify. */
  const feed = shallowRef<WsEvent[]>([]);
  /** Bumped per family so screens with their own REST data reload when it moves. */
  const versions = reactive({
    k8s: 0,
    gitops: 0,
    updates: 0,
    bookmarks: 0,
    tailnet: 0,
    backups: 0,
  });
  let timer: ReturnType<typeof setTimeout> | null = null;

  const services = computed(() => (snapshot.value ? servicesFromSnapshot(snapshot.value) : []));
  const nodes = computed<NodeInfo[]>(() =>
    applyOrder(
      'nodes',
      [...(snapshot.value?.nodes ?? [])].sort((a, b) => a.created_at - b.created_at),
      (n) => n.uuid,
    ),
  );
  const allCards = computed<ContainerInfo[]>(() => [
    ...Object.values(snapshot.value?.containers ?? {}).flat(),
    ...(snapshot.value?.service_cards ?? []),
  ]);
  const cards = computed(() =>
    allCards.value
      .filter((c) => !c.meta.hide)
      .sort(
        (a, b) =>
          (a.meta.group ?? '\uffff').localeCompare(b.meta.group ?? '\uffff') ||
          a.name.localeCompare(b.name),
      ),
  );
  const hiddenCards = computed(() =>
    allCards.value.filter((c) => c.meta.hide).sort((a, b) => a.name.localeCompare(b.name)),
  );
  /** Node UIs and endpoints: machines, shown apart from the services. */
  const machineCards = computed(() =>
    cards.value.filter((c) => MACHINE_SOURCES.has(c.source ?? '')),
  );
  const disks = computed<Record<string, DiskInfo[]>>(() => snapshot.value?.disks ?? {});

  function node(uuid: string): NodeInfo | null {
    return snapshot.value?.nodes.find((n) => n.uuid === uuid) ?? null;
  }

  function card(target: string): ContainerInfo | null {
    for (const c of allCards.value) {
      if (c.source === 'k8s' ? c.id === target : `docker:${c.node_uuid}:${c.name}` === target)
        return c;
    }
    return null;
  }

  /** The web's saved drag order for a list; ids it does not know keep their place at the end. */
  function applyOrder<T>(key: string, items: T[], idOf: (item: T) => string): T[] {
    const order = orders.value[key];
    if (!order?.length) return items;
    const rank = new Map(order.map((id, index) => [id, index]));
    return [...items].sort(
      (a, b) => (rank.get(idOf(a)) ?? order.length) - (rank.get(idOf(b)) ?? order.length),
    );
  }

  async function restore() {
    const cached = await cacheGet<{
      snapshot: Snapshot;
      argo: ArgoApp[];
      orders?: Record<string, string[]>;
      fetchedAt: number;
    }>(CACHE_KEY);
    if (cached && !snapshot.value) {
      snapshot.value = { ...cached.snapshot, disks: cached.snapshot.disks ?? {} };
      argo.value = cached.argo ?? [];
      orders.value = cached.orders ?? {};
      fetchedAt.value = cached.fetchedAt;
    }
  }

  async function load() {
    loading.value = true;
    error.value = null;
    try {
      const [snap, apps, layout] = await Promise.all([
        hub.snapshot(),
        hub.argo().catch(() => argo.value),
        hub.dashboard().catch(() => ({ orders: orders.value })),
      ]);
      snapshot.value = { ...snap, disks: snap.disks ?? {} };
      argo.value = apps;
      orders.value = layout.orders ?? {};
      fetchedAt.value = Date.now();
      offline.value = false;
      void cacheSet(CACHE_KEY, {
        snapshot: snap,
        argo: apps,
        orders: orders.value,
        fetchedAt: fetchedAt.value,
      });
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

  function applyEvent(event: WsEvent) {
    const { topic, data } = event;
    if (topic !== 'metrics.live') feed.value = [event, ...feed.value].slice(0, FEED_SIZE);
    const snap = snapshot.value;
    if (topic === 'metrics.live') {
      const n = snap?.nodes.find((x) => x.uuid === data.uuid);
      const samples = data.samples as Record<string, number>;
      if (n) n.live = { ts: Number(data.ts), samples };
      useMetrics().ingest(data.uuid as string, samples);
      return;
    }
    if (topic === 'containers.updated' && snap) {
      snap.containers = {
        ...snap.containers,
        [data.uuid as string]: data.containers as ContainerInfo[],
      };
      return;
    }
    if (topic === 'disk.updated' && snap) {
      snap.disks = { ...snap.disks, [data.uuid as string]: data.disks as DiskInfo[] };
      return;
    }
    if (topic === 'fs.updated') {
      fs.set(data.uuid as string, data.mounts as FsMount[]);
      return;
    }
    if (topic.startsWith('k8s.')) {
      versions.k8s += 1;
      if (topic === 'k8s.cronjob.run') versions.backups += 1;
    } else if (topic.startsWith('gitops.')) {
      versions.gitops += 1;
      if (topic === 'gitops.commit') versions.updates += 1;
      if (topic.startsWith('gitops.clone.')) reloadSoon();
    } else if (topic === 'image.update' || topic === 'updates.swept') {
      versions.updates += 1;
    } else if (topic.startsWith('action.') && data.kind === 'gitops.update') {
      versions.updates += 1;
    } else if (topic === 'bookmarks.updated') {
      versions.bookmarks += 1;
    } else if (topic.startsWith('tailnet.')) {
      versions.tailnet += 1;
    } else if (topic.startsWith('backup.')) {
      versions.backups += 1;
    }
    if (RELOAD_TOPICS.has(topic)) reloadSoon();
  }

  function reset() {
    snapshot.value = null;
    argo.value = [];
    orders.value = {};
    fs.clear();
    feed.value = [];
    fetchedAt.value = null;
  }

  return {
    snapshot,
    argo,
    orders,
    fs,
    fetchedAt,
    loading,
    offline,
    error,
    feed,
    versions,
    services,
    nodes,
    cards,
    hiddenCards,
    machineCards,
    disks,
    node,
    card,
    applyOrder,
    restore,
    load,
    reloadSoon,
    applyEvent,
    reset,
  };
});
