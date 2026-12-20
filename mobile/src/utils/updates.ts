import type { UpdateKind, UpdateRow, UpdateTrack } from '@/api/types';

import { withTag } from './gitops';

export const UPDATE_KINDS: UpdateKind[] = ['patch', 'minor', 'major', 'digest'];
export const UPDATE_TRACKS: UpdateTrack[] = ['pinned', 'patch', 'minor', 'major', 'digest'];

/** What the hub applies when no `*` policy row exists (docs/control-plane.md, F11). */
export const DEFAULT_TRACK: UpdateTrack = 'major';
export const DEFAULT_IGNORE_RE = '(?i)(rc|beta|alpha|dev|nightly|preview)';

/** Candidate classes the registry found for a row, smallest step first. */
export function availableKinds(row: UpdateRow): UpdateKind[] {
  return UPDATE_KINDS.filter((kind) => !!row.candidates[kind]);
}

/** Full image ref of one candidate class; a digest candidate keeps the tag
 * (the "new build" of a mutable tag is the same ref, pulled again). */
export function candidateRef(row: UpdateRow, kind: UpdateKind): string | null {
  if (!row.candidates[kind]) return null;
  return withTag(row.image, kind === 'digest' ? row.current : row.candidates[kind]!);
}

/** The best candidate the row's policy allows — what the hub put in `update`. */
export function bestRef(row: UpdateRow): string | null {
  return row.update ? withTag(row.image, row.update) : null;
}

/** An update can be applied only through Git, and only when there is one. */
export function applicable(row: UpdateRow): boolean {
  return row.git && availableKinds(row).length > 0;
}

/** Error text for an ignore pattern, null when it compiles. Python's inline
 * `(?i)` flag is not JavaScript — strip it before checking the rest. */
export function regexError(source: string): string | null {
  const body = source.replace(/^\(\?i\)/, '');
  try {
    new RegExp(body);
    return null;
  } catch (error) {
    return (error as Error).message;
  }
}

/** A displayable tag: long hex digests collapse to their first 12 chars. */
export function shortRef(ref: string): string {
  const hex = /^(sha256:)?[0-9a-f]{32,}$/i;
  if (hex.test(ref)) return `${ref.replace(/^sha256:/i, '').slice(0, 12)}…`;
  return ref.length > 32 ? `${ref.slice(0, 29)}…` : ref;
}
