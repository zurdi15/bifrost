import type { BackupRow } from '@/api/types';
import { formatDelta } from '@/utils/format';

/** The one state a backup tile is in — encoded in form and color both. */
export type BackupState = 'ok' | 'failed' | 'overdue' | 'suspended' | 'never';

export function backupState(row: BackupRow): BackupState {
  if (row.suspended) return 'suspended';
  if (row.overdue) return 'overdue';
  if (!row.last || row.last.ts === null) return 'never';
  return row.last.succeeded === false ? 'failed' : 'ok';
}

export type BackupTone = 'up' | 'warn' | 'down' | 'unknown';

export function backupTone(state: BackupState): BackupTone {
  switch (state) {
    case 'ok':
      return 'up';
    case 'overdue':
      return 'warn';
    case 'failed':
      return 'down';
    default:
      return 'unknown';
  }
}

/** "in 2d 3h" / "in 5m" / "now" for a future timestamp; null when unknown or past. */
export function formatNext(nextTs: number | null | undefined, now = Date.now() / 1000): string | null {
  if (!nextTs) return null;
  const delta = nextTs - now;
  if (delta <= 0) return null;
  return formatDelta(Math.floor(delta));
}

/** Absolute date-time in the CronJob's own timezone, for tooltips. */
export function formatAt(ts: number, timeZone: string | null | undefined): string {
  try {
    return new Date(ts * 1000).toLocaleString([], {
      dateStyle: 'medium',
      timeStyle: 'short',
      timeZone: timeZone || undefined,
    });
  } catch {
    return new Date(ts * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });
  }
}

/** Lenient reader for the widget payload: an array, or an object holding one. */
export function backupRows(data: unknown): BackupRow[] {
  if (Array.isArray(data)) return data as BackupRow[];
  if (data && typeof data === 'object') {
    const obj = data as Record<string, unknown>;
    for (const key of ['cronjobs', 'items', 'rows', 'backups']) {
      if (Array.isArray(obj[key])) return obj[key] as BackupRow[];
    }
  }
  return [];
}
