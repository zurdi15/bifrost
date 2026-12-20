import { defineStore } from 'pinia';
import { computed, reactive, ref, shallowRef } from 'vue';

import { api } from '@/api/client';
import type { ConnectionState, ContainerInfo, DiskInfo, FsMount, NodeInfo, WsEvent } from '@/api/types';
import { UiSocket } from '@/api/ws';
import { useControlStore } from '@/stores/control';
import { useMetricsStore } from '@/stores/metrics';
import { useNotificationsStore } from '@/stores/notifications';

/** Bus events kept for the timeline view; live metric frames never qualify. */
const FEED_SIZE = 300;

export const useLiveStore = defineStore('live', () => {
  const connection = ref<ConnectionState>('connecting');
  const retryAt = ref<number | null>(null);
  const nodes = reactive(new Map<string, NodeInfo>());
  const containers = reactive(new Map<string, ContainerInfo[]>());
  const serviceCards = ref<ContainerInfo[]>([]);
  const fs = reactive(new Map<string, FsMount[]>());
  const disks = reactive(new Map<string, DiskInfo[]>());
  const lastSeq = ref(0);
  // Bumped on any k8s.* event so views can refetch their REST data.
  const k8sVersion = ref(0);
  // Bumped when bookmarks.yml resyncs on the hub.
  const bookmarksVersion = ref(0);
  // Bumped on any tailnet.* event so the Tailnet view refetches its graph.
  const tailnetVersion = ref(0);
  // Bumped on any gitops.* event (commits, fetch status) so GitOps panels refetch.
  const gitopsVersion = ref(0);
  // Bumped when what the registry knows may have changed: a sweep ended, a
  // new candidate appeared, a commit moved a version, a batch update finished.
  const updatesVersion = ref(0);
  // Bumped only on updates.swept — "checking…" ends here.
  const sweepVersion = ref(0);
  // Bumped when a backup ran, went overdue or recovered (F15 widget).
  const backupsVersion = ref(0);
  const socket = shallowRef<UiSocket | null>(null);
  // Newest first. The Events view seeds itself from REST and prepends these.
  const feed = shallowRef<WsEvent[]>([]);

  const metrics = useMetricsStore();
  const control = useControlStore();
  const notifications = useNotificationsStore();

  const nodeList = computed(() =>
    [...nodes.values()].sort((a, b) => a.created_at - b.created_at),
  );
  const upCount = computed(
    () => nodeList.value.filter((n) => n.status === 'online').length,
  );
  const downNodes = computed(() =>
    nodeList.value.filter((n) => n.status === 'offline' || n.status === 'degraded'),
  );
  const allServices = computed(() => [...containers.values()].flat().concat(serviceCards.value));
  const containerList = computed(() =>
    allServices.value
      .filter((c) => !c.meta.hide)
      .sort(
        (a, b) =>
          (a.meta.group ?? '￿').localeCompare(b.meta.group ?? '￿') ||
          a.name.localeCompare(b.name),
      ),
  );
  const hiddenContainers = computed(() =>
    allServices.value
      .filter((c) => c.meta.hide)
      .sort((a, b) => a.name.localeCompare(b.name)),
  );

  // Bus bursts hit every open tab at once; one coalesced snapshot per burst
  // is enough (the hub caches server-side too, but not asking is cheaper).
  const SNAPSHOT_DEBOUNCE_MS = 400;
  let snapshotTimer: ReturnType<typeof setTimeout> | null = null;
  let snapshotInFlight = false;
  let snapshotQueued = false;

  function requestSnapshot(): void {
    if (snapshotTimer !== null) return;
    snapshotTimer = setTimeout(() => {
      snapshotTimer = null;
      if (snapshotInFlight) {
        snapshotQueued = true;
        return;
      }
      void runSnapshot();
    }, SNAPSHOT_DEBOUNCE_MS);
  }

  async function runSnapshot(): Promise<void> {
    snapshotInFlight = true;
    try {
      await snapshot();
    } finally {
      snapshotInFlight = false;
      if (snapshotQueued) {
        snapshotQueued = false;
        requestSnapshot();
      }
    }
  }

  async function snapshot(): Promise<void> {
    const snap = await api.snapshot();
    nodes.clear();
    for (const node of snap.nodes) {
      nodes.set(node.uuid, node);
      if (node.live) metrics.ingest(node.uuid, node.live.samples);
    }
    containers.clear();
    for (const [uuid, list] of Object.entries(snap.containers ?? {})) {
      containers.set(uuid, list);
    }
    serviceCards.value = snap.service_cards ?? [];
    disks.clear();
    for (const [uuid, list] of Object.entries(snap.disks ?? {})) {
      disks.set(uuid, list);
    }
    lastSeq.value = snap.seq;
  }

  function applyEvent(event: WsEvent): void {
    // A gap means the bus dropped frames for us (slow consumer) or we missed
    // messages across a reconnect: state may be stale → full re-snapshot.
    if (lastSeq.value > 0 && event.seq > lastSeq.value + 1) {
      requestSnapshot();
      notifications.onGap();
    }
    lastSeq.value = Math.max(lastSeq.value, event.seq);
    if (event.topic !== 'metrics.live') {
      feed.value = [event, ...feed.value].slice(0, FEED_SIZE);
    }

    if (event.topic.startsWith('notify.')) {
      notifications.applyEvent(event.topic, event.data);
    } else if (event.topic.startsWith('action.')) {
      control.applyEvent(event.topic, event.data);
      if (event.topic !== 'action.started' && event.data.kind === 'gitops.update') {
        updatesVersion.value += 1;
      }
    } else if (event.topic === 'updates.swept') {
      sweepVersion.value += 1;
      updatesVersion.value += 1;
      // k8s cards carry their update glyph in the snapshot payload only;
      // docker cards ride containers.updated, which the sweep re-publishes.
      requestSnapshot();
    } else if (event.topic === 'image.update') {
      updatesVersion.value += 1;
    } else if (event.topic === 'node.status') {
      const uuid = event.data.uuid as string;
      const status = event.data.status as string;
      const node = nodes.get(uuid);
      if (node) {
        node.status = status;
        node.last_seen = Math.floor(Date.now() / 1000);
      } else {
        requestSnapshot(); // unknown node appeared: fetch everything
      }
    } else if (event.topic === 'node.deleted') {
      // The node is gone from the hub: drop everything keyed by it so no
      // orphan card, service or series survives the removal.
      const uuid = event.data.uuid as string;
      nodes.delete(uuid);
      containers.delete(uuid);
      disks.delete(uuid);
      fs.delete(uuid);
      serviceCards.value = serviceCards.value.filter((s) => s.node_uuid !== uuid);
      metrics.drop(uuid);
    } else if (event.topic === 'containers.updated') {
      containers.set(event.data.uuid as string, event.data.containers as ContainerInfo[]);
    } else if (event.topic === 'disk.updated') {
      disks.set(event.data.uuid as string, event.data.disks as DiskInfo[]);
    } else if (event.topic.startsWith('k8s.')) {
      k8sVersion.value += 1;
      // Inventory changed, or the cluster stopped answering (its cards
      // degrade to unknown), or Argo sync/health moved: refresh the k8s
      // services on the dashboard.
      if (
        event.topic === 'k8s.synced' ||
        event.topic === 'k8s.stale' ||
        event.topic === 'k8s.argo.updated' ||
        event.topic === 'k8s.drift.updated'
      ) {
        requestSnapshot();
      }
      if (event.topic === 'k8s.cronjob.run') backupsVersion.value += 1;
    } else if (event.topic.startsWith('gitops.')) {
      gitopsVersion.value += 1;
      // A commit changes what the repo says → drift chips move, and the
      // version a service runs may have just been bumped.
      if (event.topic === 'gitops.commit') {
        updatesVersion.value += 1;
        requestSnapshot();
      }
      // A host clone turned dirty / fell behind / came back: the cards'
      // clone chips live in the snapshot payload.
      if (event.topic.startsWith('gitops.clone.')) requestSnapshot();
    } else if (event.topic.startsWith('backup.')) {
      backupsVersion.value += 1;
    } else if (event.topic === 'bookmarks.updated') {
      bookmarksVersion.value += 1;
    } else if (event.topic.startsWith('tailnet.')) {
      tailnetVersion.value += 1;
    } else if (event.topic === 'fs.updated') {
      fs.set(event.data.uuid as string, event.data.mounts as FsMount[]);
    } else if (event.topic === 'metrics.live') {
      const uuid = event.data.uuid as string;
      const samples = event.data.samples as Record<string, number>;
      const node = nodes.get(uuid);
      if (node) {
        node.live = { ts: event.data.ts as number, samples };
      }
      metrics.ingest(uuid, samples);
    }
  }

  function connect(): void {
    if (socket.value) return;
    connection.value = 'connecting';
    const ws = new UiSocket({
      onOpen: () => {
        connection.value = 'live';
        retryAt.value = null;
        void runSnapshot(); // first paint should not wait for the debounce
      },
      onDown: (retryInMs) => {
        connection.value = 'reconnecting';
        retryAt.value = Date.now() + retryInMs;
      },
      onEvent: applyEvent,
    });
    socket.value = ws;
    ws.connect();
  }

  function disconnect(): void {
    socket.value?.close();
    socket.value = null;
    connection.value = 'offline';
  }

  return {
    connection,
    retryAt,
    nodes,
    containers,
    serviceCards,
    fs,
    disks,
    nodeList,
    containerList,
    hiddenContainers,
    upCount,
    downNodes,
    lastSeq,
    feed,
    k8sVersion,
    bookmarksVersion,
    tailnetVersion,
    gitopsVersion,
    updatesVersion,
    sweepVersion,
    backupsVersion,
    connect,
    disconnect,
    applyEvent,
    snapshot,
    requestSnapshot,
  };
});
