import type { NotificationItem, NotificationSummary } from '../api/types';
import type { PushPayload } from '../native';
import type { Tone } from './services';

export type InboxFilter = 'all' | 'alerts' | 'deploys' | 'agents';

/** The filter chips are the hub's channels (catalog.channel_of): alerts are fail/warn. */
export function matchesFilter(
  item: Pick<NotificationItem, 'channel'>,
  filter: InboxFilter,
): boolean {
  return filter === 'all' || item.channel === filter;
}

export const STATUS_TONE: Record<string, Tone> = {
  ok: 'success',
  fail: 'danger',
  warn: 'warning',
  info: 'info',
  ask: 'accent',
};

export function toneOf(status: string): Tone {
  return STATUS_TONE[status] ?? 'neutral';
}

/** "2026-12-20" in the phone's zone: the day heading a row sits under. */
export function dayKey(ts: number): string {
  const d = new Date(ts * 1000);
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

export interface DayGroup<T> {
  day: string;
  items: T[];
}

/** Newest first, grouped by day (input already newest first). */
export function groupByDay<T extends { ts: number }>(items: T[]): DayGroup<T>[] {
  const groups: DayGroup<T>[] = [];
  for (const item of items) {
    const day = dayKey(item.ts);
    const last = groups[groups.length - 1];
    if (last && last.day === day) last.items.push(item);
    else groups.push({ day, items: [item] });
  }
  return groups;
}

/** A row from a live summary or a push payload, until the full item is fetched. */
export function itemFromSummary(summary: NotificationSummary): NotificationItem {
  return {
    ...summary,
    source: '',
    topic: '',
    severity: 'info',
    body: '',
    url: null,
    actions: [],
    data: {},
    read_at: null,
    archived_at: null,
    source_name: null,
    producer: null,
  };
}

export function itemFromPush(payload: PushPayload): NotificationItem | null {
  if (payload.type !== 'notification' || typeof payload.id !== 'number') return null;
  return {
    id: payload.id,
    ts: payload.ts ?? Math.floor(Date.now() / 1000),
    source: '',
    topic: payload.kind ?? '',
    status: payload.status ?? 'info',
    severity: 'info',
    category: payload.category ?? '',
    channel: payload.channel ?? 'info',
    title: payload.title ?? '',
    body: payload.body ?? '',
    project: payload.project ?? null,
    host: payload.host ?? null,
    url: payload.url ?? null,
    tag: payload.tag ?? null,
    actions: [],
    data: {},
    read_at: null,
    archived_at: null,
    source_name: null,
    producer: null,
  };
}

/** Merge newer rows into a list, newest first, one row per id, at most `cap`. */
export function mergeItems(
  list: NotificationItem[],
  incoming: NotificationItem[],
  cap = 500,
): NotificationItem[] {
  const byId = new Map(list.map((item) => [item.id, item]));
  for (const item of incoming) {
    const old = byId.get(item.id);
    // A summary or push row never overwrites a full row the app already has.
    byId.set(
      item.id,
      old && !item.source && old.source ? { ...old, read_at: old.read_at ?? item.read_at } : item,
    );
  }
  return [...byId.values()].sort((a, b) => b.id - a.id).slice(0, cap);
}
