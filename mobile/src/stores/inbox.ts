import { defineStore } from 'pinia';
import { computed, ref } from 'vue';

import { OfflineError } from '../api/client';
import { hub } from '../api/hub';
import type { NotificationDetail, NotificationItem, NotificationSummary } from '../api/types';
import {
  itemFromPush,
  itemFromSummary,
  matchesFilter,
  mergeItems,
  type InboxFilter,
} from '../domain/inbox';
import { cacheGet, cacheSet } from '../lib/cache';
import { native, type PushPayload } from '../native';

const CACHE_KEY = 'inbox';
const CAP = 500;

export const useInbox = defineStore('inbox', () => {
  const items = ref<NotificationItem[]>([]);
  const unread = ref(0);
  const filter = ref<InboxFilter>('all');
  const loading = ref(false);
  const offline = ref(false);
  const error = ref<string | null>(null);
  const nextBefore = ref<number | null>(null);
  const loadingMore = ref(false);
  /** When the list last came from the hub (ms), for the offline note. */
  const fetchedAt = ref<number | null>(null);

  const visible = computed(() =>
    items.value.filter((item) => !item.archived_at && matchesFilter(item, filter.value)),
  );

  async function save() {
    await cacheSet(CACHE_KEY, {
      items: items.value,
      fetchedAt: fetchedAt.value,
      unread: unread.value,
    });
  }

  async function restore() {
    const cached = await cacheGet<{
      items: NotificationItem[];
      fetchedAt: number | null;
      unread: number;
    }>(CACHE_KEY);
    if (cached && !items.value.length) {
      items.value = cached.items;
      fetchedAt.value = cached.fetchedAt;
      unread.value = cached.unread;
    }
  }

  /** The first page again, merged: what pull to refresh and a resync do. */
  async function load() {
    loading.value = true;
    error.value = null;
    try {
      const [page, count] = await Promise.all([hub.notifications(), hub.unread()]);
      // The first page replaces the newest rows; older cached ones stay for offline reading.
      const newest = page.items.length ? page.items[page.items.length - 1]!.id : 0;
      items.value = mergeItems(
        items.value.filter((item) => item.id < newest),
        page.items,
        CAP,
      );
      nextBefore.value = page.next_before_id;
      unread.value = count.count;
      fetchedAt.value = Date.now();
      offline.value = false;
      void save();
    } catch (err) {
      offline.value = err instanceof OfflineError;
      error.value = offline.value ? null : String((err as Error).message);
    } finally {
      loading.value = false;
    }
  }

  async function loadMore() {
    if (nextBefore.value === null || loadingMore.value) return;
    loadingMore.value = true;
    try {
      const page = await hub.notifications({ before_id: nextBefore.value });
      items.value = mergeItems(items.value, page.items, CAP);
      nextBefore.value = page.next_before_id;
    } catch {
      // the next scroll tries again
    } finally {
      loadingMore.value = false;
    }
  }

  function setRead(ids: number[], at = Math.floor(Date.now() / 1000)) {
    const wanted = new Set(ids);
    let changed = 0;
    items.value = items.value.map((item) => {
      if (!wanted.has(item.id) || item.read_at) return item;
      changed += 1;
      return { ...item, read_at: at };
    });
    unread.value = Math.max(0, unread.value - changed);
  }

  async function markRead(ids: number[]) {
    const fresh = ids.filter((id) => items.value.find((item) => item.id === id && !item.read_at));
    if (!fresh.length) return;
    setRead(fresh);
    void native.cancelNotifications({ ids: fresh });
    await hub.markRead({ ids: fresh }).catch(() => undefined);
    void save();
  }

  async function markAllRead() {
    const newest = items.value[0]?.id;
    if (!newest) return;
    setRead(items.value.map((item) => item.id));
    unread.value = 0;
    await hub.markRead({ all_before_id: newest + 1 }).catch(() => undefined);
    void save();
  }

  async function archive(id: number) {
    items.value = items.value.map((item) =>
      item.id === id ? { ...item, archived_at: Math.floor(Date.now() / 1000) } : item,
    );
    await markRead([id]);
    await hub.archive(id).catch(() => undefined);
    void save();
  }

  async function unarchive(id: number) {
    items.value = items.value.map((item) =>
      item.id === id ? { ...item, archived_at: null } : item,
    );
    await hub.unarchive(id).catch(() => undefined);
    void save();
  }

  /** The full row with its deliveries; reading it marks it read. */
  async function detail(id: number): Promise<NotificationDetail | null> {
    try {
      const full = await hub.notification(id);
      items.value = mergeItems(items.value, [full], CAP);
      void markRead([id]);
      return full;
    } catch {
      const cached = items.value.find((item) => item.id === id);
      return cached ? { ...cached, deliveries: [] } : null;
    }
  }

  function applyEvent(topic: string, data: Record<string, unknown>) {
    if (topic === 'notify.created') {
      items.value = mergeItems(
        items.value,
        [itemFromSummary(data as unknown as NotificationSummary)],
        CAP,
      );
      unread.value += 1;
      // The summary lacks the body and actions: fetch the row behind it.
      void hub.notification(Number(data.id)).then(
        (full) => {
          items.value = mergeItems(items.value, [full], CAP);
          void save();
        },
        () => undefined,
      );
    } else if (topic === 'notify.read') {
      setRead((data.ids as number[] | undefined) ?? []);
      void save();
    }
  }

  /** A push the phone received: a row now (the full one on the next load), or a dismiss. */
  function applyPush(payload: PushPayload) {
    if (payload.type === 'dismiss') {
      setRead(payload.ids ?? []);
      return;
    }
    const item = itemFromPush(payload);
    if (!item || items.value.some((existing) => existing.id === item.id)) return;
    items.value = mergeItems(items.value, [item], CAP);
    unread.value += 1;
    void save();
  }

  function reset() {
    items.value = [];
    unread.value = 0;
    nextBefore.value = null;
    fetchedAt.value = null;
  }

  return {
    items,
    visible,
    unread,
    filter,
    loading,
    offline,
    error,
    nextBefore,
    loadingMore,
    fetchedAt,
    restore,
    load,
    loadMore,
    markRead,
    markAllRead,
    archive,
    unarchive,
    detail,
    applyEvent,
    applyPush,
    reset,
  };
});
