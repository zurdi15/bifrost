import { defineStore } from "pinia";
import { computed, ref } from "vue";

import { api } from "@/api/client";
import type { NotificationItem, NotificationSummary } from "@/api/types";

/** The inbox filter: a channel, or everything. */
export type InboxFilter = "all" | "alerts" | "deploys" | "agents";
export const INBOX_FILTERS: readonly InboxFilter[] = [
  "all",
  "alerts",
  "deploys",
  "agents",
];

const PAGE = 50;

/**
 * The hub's inbox (docs/notifications.md, F16). Seeded from REST, kept live
 * by `notify.created` / `notify.read` on the UI socket; the live store hands
 * those over (and tells us about seq gaps) so this store never imports it.
 */
export const useNotificationsStore = defineStore("notifications", () => {
  const items = ref<NotificationItem[]>([]);
  const filter = ref<InboxFilter>("all");
  const unreadOnly = ref(false);
  const nextBeforeId = ref<number | null>(null);
  const unread = ref(0);
  const loaded = ref(false);
  const loading = ref(false);
  const error = ref<string | null>(null);
  // Bumped per load: a reply to an older load (filter changed meanwhile)
  // must not overwrite the newer one.
  let generation = 0;

  const hasMore = computed(() => nextBeforeId.value !== null);

  function params(beforeId?: number) {
    return {
      limit: PAGE,
      before_id: beforeId,
      channel: filter.value === "all" ? undefined : filter.value,
      unread: unreadOnly.value ? true : undefined,
    };
  }

  async function refreshUnread(): Promise<void> {
    try {
      unread.value = (await api.unreadCount()).count;
    } catch {
      /* the badge is a nicety */
    }
  }

  async function load(): Promise<void> {
    const mine = ++generation;
    loading.value = true;
    try {
      const page = await api.notifications(params());
      if (mine !== generation) return;
      items.value = page.items;
      nextBeforeId.value = page.next_before_id;
      error.value = null;
    } catch (e) {
      if (mine === generation)
        error.value = e instanceof Error ? e.message : String(e);
    } finally {
      if (mine === generation) {
        loading.value = false;
        loaded.value = true;
      }
    }
  }

  async function loadMore(): Promise<void> {
    if (nextBeforeId.value === null || loading.value) return;
    const mine = generation;
    loading.value = true;
    try {
      const page = await api.notifications(params(nextBeforeId.value));
      if (mine !== generation) return;
      const known = new Set(items.value.map((i) => i.id));
      items.value = [
        ...items.value,
        ...page.items.filter((i) => !known.has(i.id)),
      ];
      nextBeforeId.value = page.next_before_id;
    } finally {
      if (mine === generation) loading.value = false;
    }
  }

  function setFilter(
    next: InboxFilter,
    onlyUnread = unreadOnly.value,
  ): Promise<void> {
    filter.value = next;
    unreadOnly.value = onlyUnread;
    return load();
  }

  function matches(n: Pick<NotificationSummary, "channel">): boolean {
    return filter.value === "all" || n.channel === filter.value;
  }

  async function applyCreated(summary: NotificationSummary): Promise<void> {
    unread.value += 1;
    if (!loaded.value || !matches(summary)) return;
    if (items.value.some((i) => i.id === summary.id)) return;
    try {
      const full = await api.notification(summary.id);
      if (items.value.some((i) => i.id === full.id)) return;
      const { deliveries: _deliveries, ...item } = full;
      items.value = [item, ...items.value].sort((a, b) => b.id - a.id);
    } catch {
      /* the next load picks it up */
    }
  }

  /** Marks loaded rows read; returns how many were unread here. */
  function markLocal(ids: number[]): number {
    const set = new Set(ids);
    const now = Math.floor(Date.now() / 1000);
    let changed = 0;
    items.value = items.value
      .map((i) => {
        if (!set.has(i.id) || i.read_at !== null) return i;
        changed += 1;
        return { ...i, read_at: now };
      })
      .filter((i) => !(unreadOnly.value && set.has(i.id)));
    return changed;
  }

  function applyRead(ids: number[]): void {
    markLocal(ids);
    void refreshUnread();
  }

  function applyEvent(topic: string, data: Record<string, unknown>): void {
    if (topic === "notify.created")
      void applyCreated(data as unknown as NotificationSummary);
    else if (topic === "notify.read" && Array.isArray(data.ids))
      applyRead(data.ids as number[]);
  }

  /** The socket dropped frames: counts and the list may be stale. */
  function onGap(): void {
    void refreshUnread();
    if (loaded.value) void load();
  }

  async function markRead(ids: number[]): Promise<void> {
    const pending = ids.filter(
      (id) => items.value.find((i) => i.id === id)?.read_at === null,
    );
    if (pending.length === 0) return;
    // Optimistic: the row and the badge move now; the count is re-read once
    // the hub has it (asking before the POST lands would undo the badge).
    unread.value = Math.max(0, unread.value - markLocal(pending));
    await api.markRead({ ids: pending });
    await refreshUnread();
  }

  async function markAllRead(): Promise<void> {
    const newest = items.value[0]?.id;
    if (newest === undefined) return;
    await api.markRead({ all_before_id: newest });
    applyRead(items.value.map((i) => i.id));
  }

  async function archive(id: number): Promise<void> {
    await api.archiveNotification(id, true);
    items.value = items.value.filter((i) => i.id !== id);
    void refreshUnread();
  }

  return {
    items,
    filter,
    unreadOnly,
    unread,
    loaded,
    loading,
    error,
    hasMore,
    load,
    loadMore,
    setFilter,
    refreshUnread,
    applyEvent,
    onGap,
    markRead,
    markAllRead,
    archive,
  };
});
