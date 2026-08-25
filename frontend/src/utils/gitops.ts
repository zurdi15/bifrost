import type { ArgoInfo, CloneInfo, DriftInfo } from '@/api/types';

/** "rommapp/romm:5.2.0" → "5.2.0"; a digest ref → "sha256:ab12…"; no tag → "latest". */
export function imageTag(ref: string): string {
  const at = ref.indexOf('@');
  if (at >= 0) return `${ref.slice(at + 1, at + 13)}…`;
  const slash = ref.lastIndexOf('/');
  const colon = ref.lastIndexOf(':');
  return colon > slash ? ref.slice(colon + 1) : 'latest';
}

/** "rommapp/romm:5.2.0" → "rommapp/romm" (digest and tag dropped). */
export function imageRepo(ref: string): string {
  const at = ref.indexOf('@');
  const base = at >= 0 ? ref.slice(0, at) : ref;
  const slash = base.lastIndexOf('/');
  const colon = base.lastIndexOf(':');
  return colon > slash ? base.slice(0, colon) : base;
}

/** The same repo with another tag. */
export function withTag(ref: string, tag: string): string {
  return `${imageRepo(ref)}:${tag}`;
}

/** Card-sized drift text: "git 5.3.0 · runs 5.2.0". */
export function formatDrift(drift: DriftInfo): string {
  return `git ${imageTag(drift.git)} · runs ${imageTag(drift.running)}`;
}

export type Tone = 'up' | 'warn' | 'degraded' | 'down' | 'unknown' | 'neutral' | 'brand';

/** Tone of an ArgoCD health status. */
export function argoHealthTone(health: string | null | undefined): Tone {
  switch (health) {
    case 'Healthy':
      return 'up';
    case 'Progressing':
      return 'brand';
    case 'Degraded':
      return 'down';
    case 'Suspended':
      return 'unknown';
    case 'Missing':
      return 'warn';
    default:
      return 'unknown';
  }
}

/** Tone of an ArgoCD sync status. */
export function argoSyncTone(sync: string | null | undefined): Tone {
  switch (sync) {
    case 'Synced':
      return 'up';
    case 'OutOfSync':
      return 'warn';
    default:
      return 'unknown';
  }
}

/** Argo is only worth a chip on the card when something is off. */
export function argoQuiet(argo: ArgoInfo | null | undefined): boolean {
  return !argo || (argo.sync === 'Synced' && argo.health === 'Healthy');
}

/** The one word the card shows for a not-quiet Application. */
export function argoLabel(argo: ArgoInfo): string {
  if (argo.health && argo.health !== 'Healthy') return argo.health;
  return argo.sync ?? 'Unknown';
}

export function argoTone(argo: ArgoInfo): Tone {
  if (argo.health && argo.health !== 'Healthy') return argoHealthTone(argo.health);
  return argoSyncTone(argo.sync);
}

export function shortSha(sha: string | null | undefined): string {
  return sha ? sha.slice(0, 7) : '—';
}

/** "git@github.com:o/r.git" · "https://github.com/o/r.git" → "o/r". */
export function shortRemote(remote: string | null | undefined): string {
  if (!remote) return '—';
  let out = remote.replace(/\.git$/, '');
  out = out.replace(/^[a-z+]+:\/\/[^/]+\//, '').replace(/^[^@]+@[^:]+:/, '');
  return out || remote;
}

/** Where a host clone stands, in one word the UI can key on. Precedence:
 * not a clone → another repo → dirty (hand edits block deploys) → behind →
 * up to date; unknown when the hub has not compared heads yet. */
export type CloneState = 'none' | 'foreign' | 'dirty' | 'behind' | 'current' | 'unknown';

export function cloneState(clone: CloneInfo | null | undefined): CloneState {
  if (!clone) return 'none';
  if (!clone.tracked) return 'foreign';
  if (clone.dirty) return 'dirty';
  if (clone.behind === null || clone.behind === undefined) return 'unknown';
  return clone.behind > 0 ? 'behind' : 'current';
}
