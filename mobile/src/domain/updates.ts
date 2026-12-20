// Ported from the GitOps repo's Telegram bot (telegram_bot/bot/hub.py).
import type { UpdateRow } from '../api/types';

const SEMVER = /^v?\d+(\.\d+)*/;
const MUTABLE = new Set(['latest', 'stable', 'edge', 'nightly']);

/** "ghcr.io/x/y:1.2" + "1.3" → "ghcr.io/x/y:1.3" (a registry port survives). */
export function withTag(image: string, tag: string): string {
  const at = image.lastIndexOf(':');
  if (at >= 0 && !image.slice(at + 1).includes('/')) return `${image.slice(0, at)}:${tag}`;
  return `${image}:${tag}`;
}

export function looksSemver(tag: string | null | undefined): boolean {
  return SEMVER.test(tag ?? '');
}

export interface UpdateGroups {
  update: UpdateRow[];
  current: UpdateRow[];
  mutable: UpdateRow[];
  unversioned: UpdateRow[];
}

export function classifyUpdates(rows: UpdateRow[]): UpdateGroups {
  const groups: UpdateGroups = { update: [], current: [], mutable: [], unversioned: [] };
  for (const row of rows) {
    const current = row.current ?? '';
    const candidates: Partial<UpdateRow['candidates']> = row.candidates ?? {};
    if (row.update) groups.update.push(row);
    else if (looksSemver(current)) groups.current.push(row);
    else if (
      (candidates.digest !== null && candidates.digest !== undefined) ||
      MUTABLE.has(current)
    ) {
      groups.mutable.push(row);
    } else groups.unversioned.push(row);
  }
  return groups;
}

/** Rows the hub can apply through Git: `{target, image}` items for /updates/apply. */
export function applicableUpdates(rows: UpdateRow[]): { target: string; image: string }[] {
  return rows
    .filter((row) => row.update && row.git && row.image)
    .map((row) => ({ target: row.target, image: withTag(row.image, row.update as string) }));
}
