import { createPinia, setActivePinia } from "pinia";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { NotificationItem } from "@/api/types";

vi.mock("@/api/client", () => ({
  api: {
    notifications: vi.fn(),
    notification: vi.fn(),
    unreadCount: vi.fn(),
    markRead: vi.fn(),
    archiveNotification: vi.fn(),
  },
}));

import { api } from "@/api/client";

import { useNotificationsStore } from "./notifications";

function item(
  id: number,
  overrides: Partial<NotificationItem> = {},
): NotificationItem {
  return {
    id,
    ts: 1000 + id,
    source: "rule",
    topic: "deploy.finished",
    status: "ok",
    severity: "info",
    category: "deploy",
    channel: "deploys",
    title: `n${id}`,
    body: "",
    project: null,
    host: null,
    url: null,
    tag: null,
    actions: [],
    data: {},
    read_at: null,
    archived_at: null,
    producer: null,
    source_name: null,
    ...overrides,
  };
}

const flush = () => new Promise((resolve) => setTimeout(resolve, 0));

describe("notifications store", () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.mocked(api.notifications).mockReset();
    vi.mocked(api.notification).mockReset();
    vi.mocked(api.unreadCount).mockReset().mockResolvedValue({ count: 0 });
    vi.mocked(api.markRead).mockReset().mockResolvedValue({ updated: 1 });
  });

  it("loads a page and asks for the channel filter", async () => {
    vi.mocked(api.notifications).mockResolvedValue({
      items: [item(2), item(1)],
      next_before_id: 1,
    });
    const store = useNotificationsStore();
    await store.setFilter("alerts");
    expect(api.notifications).toHaveBeenCalledWith(
      expect.objectContaining({ channel: "alerts" }),
    );
    expect(store.items.map((i) => i.id)).toEqual([2, 1]);
    expect(store.hasMore).toBe(true);
  });

  it("merges live notifications that match the filter, once", async () => {
    vi.mocked(api.notifications).mockResolvedValue({
      items: [item(1)],
      next_before_id: null,
    });
    vi.mocked(api.notification).mockResolvedValue({
      ...item(3),
      deliveries: [],
    });
    const store = useNotificationsStore();
    await store.load();
    store.applyEvent("notify.created", {
      id: 3,
      channel: "deploys",
      title: "n3",
    });
    store.applyEvent("notify.created", {
      id: 3,
      channel: "deploys",
      title: "n3",
    });
    await flush();
    expect(store.items.map((i) => i.id)).toEqual([3, 1]);
    expect(store.unread).toBe(2); // the badge counts events; refreshUnread corrects it
  });

  it("ignores live notifications outside the filter but counts them", async () => {
    vi.mocked(api.notifications).mockResolvedValue({
      items: [],
      next_before_id: null,
    });
    const store = useNotificationsStore();
    await store.setFilter("alerts");
    store.applyEvent("notify.created", { id: 9, channel: "deploys" });
    await flush();
    expect(api.notification).not.toHaveBeenCalled();
    expect(store.unread).toBe(1);
  });

  it("notify.read marks rows read and refreshes the count", async () => {
    vi.mocked(api.notifications).mockResolvedValue({
      items: [item(2), item(1)],
      next_before_id: null,
    });
    const store = useNotificationsStore();
    await store.load();
    vi.mocked(api.unreadCount).mockResolvedValue({ count: 1 });
    store.applyEvent("notify.read", { ids: [2] });
    await flush();
    expect(store.items.find((i) => i.id === 2)?.read_at).not.toBeNull();
    expect(store.items.find((i) => i.id === 1)?.read_at).toBeNull();
    expect(store.unread).toBe(1);
  });

  it("markRead only sends unread ids", async () => {
    vi.mocked(api.notifications).mockResolvedValue({
      items: [item(2), item(1, { read_at: 5 })],
      next_before_id: null,
    });
    const store = useNotificationsStore();
    await store.load();
    store.unread = 1;
    const pending = store.markRead([1, 2]);
    expect(store.unread).toBe(0); // the badge moves before the hub answers
    await pending;
    expect(api.markRead).toHaveBeenCalledWith({ ids: [2] });
    await store.markRead([1]);
    expect(api.markRead).toHaveBeenCalledTimes(1);
  });

  it("a seq gap refetches the list and the count", async () => {
    vi.mocked(api.notifications).mockResolvedValue({
      items: [item(1)],
      next_before_id: null,
    });
    const store = useNotificationsStore();
    await store.load();
    vi.mocked(api.notifications).mockResolvedValue({
      items: [item(4), item(1)],
      next_before_id: null,
    });
    store.onGap();
    await flush();
    expect(store.items.map((i) => i.id)).toEqual([4, 1]);
    expect(api.unreadCount).toHaveBeenCalled();
  });

  it("a stale page from an older filter never overwrites a newer one", async () => {
    let resolveOld!: (v: {
      items: NotificationItem[];
      next_before_id: null;
    }) => void;
    vi.mocked(api.notifications)
      .mockImplementationOnce(() => new Promise((r) => (resolveOld = r)))
      .mockResolvedValueOnce({ items: [item(7)], next_before_id: null });
    const store = useNotificationsStore();
    const old = store.setFilter("all");
    await store.setFilter("alerts");
    resolveOld({ items: [item(1)], next_before_id: null });
    await old;
    expect(store.items.map((i) => i.id)).toEqual([7]);
  });
});
