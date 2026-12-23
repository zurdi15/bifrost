import type { BackupRow } from '@/api/types';
import { formatDelta } from '@/utils/format';

/** The one state a backup is in — encoded in form and color both. */
export type BackupState = 'ok' | 'running' | 'failed' | 'overdue' | 'suspended' | 'never';

export function backupState(row: BackupRow): BackupState {
  if (row.suspended) return 'suspended';
  if (row.running) return 'running';
  if (row.overdue) return 'overdue';
  if (row.last?.succeeded === false) return 'failed';
  return row.last_success_ts === null ? 'never' : 'ok';
}

/** In Audhumla's tones, as the chips take them. */
export const BACKUP_TONE = {
  ok: 'success',
  running: 'info',
  overdue: 'warning',
  failed: 'danger',
  suspended: 'neutral',
  never: 'neutral',
} as const satisfies Record<BackupState, string>;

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
