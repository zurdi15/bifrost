/** A line diff for the config editor's preview (docs/control-plane.md, F14):
 * LCS over lines, then unified hunks with context. Files here are YAML and
 * compose files — hundreds of lines, so the quadratic table is fine; beyond
 * a sanity bound the middle is reported as one replaced block. */

export type DiffKind = 'ctx' | 'add' | 'del';

export interface DiffLine {
  kind: DiffKind;
  text: string;
  /** 1-based line numbers; null on the side the line does not exist. */
  oldNo: number | null;
  newNo: number | null;
}

export interface Hunk {
  oldStart: number;
  oldLines: number;
  newStart: number;
  newLines: number;
  lines: DiffLine[];
}

const MAX_CELLS = 4_000_000;

function splitLines(text: string): string[] {
  if (text === '') return [];
  const lines = text.split('\n');
  // A trailing newline is not an extra empty line.
  if (lines[lines.length - 1] === '') lines.pop();
  return lines;
}

/** Edit script between two texts, line by line. */
export function diffLines(oldText: string, newText: string): DiffLine[] {
  const a = splitLines(oldText);
  const b = splitLines(newText);
  const out: DiffLine[] = [];

  // Common prefix and suffix never enter the table.
  let start = 0;
  while (start < a.length && start < b.length && a[start] === b[start]) start += 1;
  let endA = a.length;
  let endB = b.length;
  while (endA > start && endB > start && a[endA - 1] === b[endB - 1]) {
    endA -= 1;
    endB -= 1;
  }
  for (let i = 0; i < start; i += 1) {
    out.push({ kind: 'ctx', text: a[i]!, oldNo: i + 1, newNo: i + 1 });
  }

  const midA = a.slice(start, endA);
  const midB = b.slice(start, endB);
  const ops: DiffKind[] = [];
  if (midA.length * midB.length > MAX_CELLS) {
    for (let i = 0; i < midA.length; i += 1) ops.push('del');
    for (let i = 0; i < midB.length; i += 1) ops.push('add');
  } else {
    // lcs[i][j] = length of the LCS of midA[i:] and midB[j:].
    const n = midA.length;
    const m = midB.length;
    const lcs: Uint32Array[] = [];
    for (let i = 0; i <= n; i += 1) lcs.push(new Uint32Array(m + 1));
    for (let i = n - 1; i >= 0; i -= 1) {
      for (let j = m - 1; j >= 0; j -= 1) {
        const row = lcs[i]!;
        const next = lcs[i + 1]!;
        row[j] = midA[i] === midB[j] ? next[j + 1]! + 1 : Math.max(next[j]!, row[j + 1]!);
      }
    }
    let i = 0;
    let j = 0;
    while (i < n && j < m) {
      if (midA[i] === midB[j]) {
        ops.push('ctx');
        i += 1;
        j += 1;
      } else if (lcs[i + 1]![j]! >= lcs[i]![j + 1]!) {
        ops.push('del');
        i += 1;
      } else {
        ops.push('add');
        j += 1;
      }
    }
    while (i < n) {
      ops.push('del');
      i += 1;
    }
    while (j < m) {
      ops.push('add');
      j += 1;
    }
  }

  let ia = start;
  let ib = start;
  for (const op of ops) {
    if (op === 'ctx') {
      out.push({ kind: 'ctx', text: a[ia]!, oldNo: ia + 1, newNo: ib + 1 });
      ia += 1;
      ib += 1;
    } else if (op === 'del') {
      out.push({ kind: 'del', text: a[ia]!, oldNo: ia + 1, newNo: null });
      ia += 1;
    } else {
      out.push({ kind: 'add', text: b[ib]!, oldNo: null, newNo: ib + 1 });
      ib += 1;
    }
  }
  for (let k = endA; k < a.length; k += 1) {
    out.push({ kind: 'ctx', text: a[k]!, oldNo: k + 1, newNo: k - endA + endB + 1 });
  }
  return out;
}

/** Group an edit script into unified hunks with `context` lines around
 * every change; touching hunks merge. Empty when nothing changed. */
export function hunks(lines: DiffLine[], context = 3): Hunk[] {
  const changed = lines.map((l) => l.kind !== 'ctx');
  if (!changed.some(Boolean)) return [];
  const out: Hunk[] = [];
  let i = 0;
  while (i < lines.length) {
    if (!changed[i]) {
      i += 1;
      continue;
    }
    const from = Math.max(0, i - context);
    let to = i;
    // Extend through changes that fall within 2×context of each other.
    let last = i;
    let j = i;
    while (j < lines.length && j - last <= context * 2) {
      if (changed[j]) last = j;
      j += 1;
    }
    to = Math.min(lines.length, last + context + 1);
    const slice = lines.slice(from, to);
    const oldNos = slice.map((l) => l.oldNo).filter((n): n is number => n !== null);
    const newNos = slice.map((l) => l.newNo).filter((n): n is number => n !== null);
    out.push({
      oldStart: oldNos[0] ?? (slice[0]?.oldNo ?? 1),
      oldLines: oldNos.length,
      newStart: newNos[0] ?? (slice[0]?.newNo ?? 1),
      newLines: newNos.length,
      lines: slice,
    });
    i = to;
  }
  return out;
}

/** `git diff`-style text for one file. */
export function unifiedDiff(oldText: string, newText: string, path: string, context = 3): string {
  const parts = hunks(diffLines(oldText, newText), context);
  if (parts.length === 0) return '';
  const head = [`--- a/${path}`, `+++ b/${path}`];
  for (const h of parts) {
    head.push(`@@ -${h.oldStart},${h.oldLines} +${h.newStart},${h.newLines} @@`);
    for (const l of h.lines) {
      head.push((l.kind === 'add' ? '+' : l.kind === 'del' ? '-' : ' ') + l.text);
    }
  }
  return head.join('\n') + '\n';
}

/** Counts for the editor's summary chip. */
export function diffStats(lines: DiffLine[]): { added: number; removed: number } {
  let added = 0;
  let removed = 0;
  for (const l of lines) {
    if (l.kind === 'add') added += 1;
    else if (l.kind === 'del') removed += 1;
  }
  return { added, removed };
}

/** One row of a side-by-side view: the old line on the left, the new one on
 * the right; context on both, a deletion paired with the insertion that
 * replaced it, unpaired changes facing an empty cell. */
export interface SplitRow {
  left: DiffLine | null;
  right: DiffLine | null;
}

/** Pair a hunk's lines into side-by-side rows: every run of deletions is
 * zipped with the insertions that follow it. */
export function splitDiff(lines: DiffLine[]): SplitRow[] {
  const out: SplitRow[] = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i]!;
    if (line.kind === 'ctx') {
      out.push({ left: line, right: line });
      i += 1;
      continue;
    }
    const dels: DiffLine[] = [];
    const adds: DiffLine[] = [];
    while (i < lines.length && lines[i]!.kind !== 'ctx') {
      const change = lines[i]!;
      (change.kind === 'del' ? dels : adds).push(change);
      i += 1;
    }
    for (let k = 0; k < Math.max(dels.length, adds.length); k += 1) {
      out.push({ left: dels[k] ?? null, right: adds[k] ?? null });
    }
  }
  return out;
}

/** Parse `git diff`-style text back into hunks (what the hub sends for the
 * live-vs-Git view). Headers (`---`/`+++`) are skipped; `\ No newline`
 * markers too. */
export function parseUnified(text: string): Hunk[] {
  const out: Hunk[] = [];
  let current: Hunk | null = null;
  let oldNo = 0;
  let newNo = 0;
  for (const raw of text.split('\n')) {
    if (raw.startsWith('--- ') || raw.startsWith('+++ ') || raw.startsWith('\\')) continue;
    const head = /^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@/.exec(raw);
    if (head) {
      current = {
        oldStart: Number(head[1]),
        oldLines: Number(head[2] ?? 1),
        newStart: Number(head[3]),
        newLines: Number(head[4] ?? 1),
        lines: [],
      };
      oldNo = current.oldStart;
      newNo = current.newStart;
      out.push(current);
      continue;
    }
    if (!current || raw === '') continue;
    const mark = raw[0];
    const text = raw.slice(1);
    if (mark === '+') {
      current.lines.push({ kind: 'add', text, oldNo: null, newNo });
      newNo += 1;
    } else if (mark === '-') {
      current.lines.push({ kind: 'del', text, oldNo, newNo: null });
      oldNo += 1;
    } else {
      current.lines.push({ kind: 'ctx', text, oldNo, newNo });
      oldNo += 1;
      newNo += 1;
    }
  }
  return out;
}
