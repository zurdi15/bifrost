import type { NotificationItem } from '../api/types';
import type { Tone } from './services';

const SYNC_TONE: Record<string, Tone> = { Synced: 'success', OutOfSync: 'warning' };
const HEALTH_TONE: Record<string, Tone> = {
  Healthy: 'success',
  Progressing: 'info',
  Degraded: 'danger',
  Missing: 'danger',
  Suspended: 'neutral',
};

export const syncTone = (sync: string | null | undefined): Tone =>
  SYNC_TONE[sync ?? ''] ?? 'neutral';
export const healthTone = (health: string | null | undefined): Tone =>
  HEALTH_TONE[health ?? ''] ?? 'neutral';

/** The app's deploy notifications (tag `deploy:<app>:<version>`), newest first. */
export function deploysOf(app: string, items: NotificationItem[]): NotificationItem[] {
  const prefix = `deploy:${app}:`;
  return items.filter((item) => item.tag?.startsWith(prefix)).sort((a, b) => b.id - a.id);
}

export interface Rollback {
  kind: string;
  target: string;
  params: Record<string, unknown>;
}

/** The hub offers a revert when the last deploy failed after a commit it can undo. */
export function rollbackOf(deploys: NotificationItem[]): Rollback | null {
  const last = deploys[0];
  if (!last || last.status !== 'fail') return null;
  const rollback = last.data?.rollback as Partial<Rollback> | null | undefined;
  if (!rollback?.kind || !rollback.target) return null;
  return { kind: rollback.kind, target: rollback.target, params: rollback.params ?? {} };
}

/** Short commit for a revision ("abcdef1"). */
export const shortRev = (revision: string | null | undefined) =>
  revision ? revision.slice(0, 7) : '—';
