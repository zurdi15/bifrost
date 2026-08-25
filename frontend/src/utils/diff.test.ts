import { describe, expect, it } from 'vitest';

import { diffLines, diffStats, hunks, parseUnified, splitDiff, unifiedDiff } from './diff';

const before = ['a', 'b', 'c', 'd', 'e', 'f', 'g', 'h', 'i', 'j'].join('\n') + '\n';

describe('diffLines', () => {
  it('reports no change for identical texts, trailing newline or not', () => {
    expect(diffLines(before, before).every((l) => l.kind === 'ctx')).toBe(true);
    expect(hunks(diffLines(before, before.trimEnd()))).toEqual([]);
  });

  it('finds a single replaced line with correct numbering', () => {
    const after = before.replace('\ne\n', '\nE\n');
    const lines = diffLines(before, after);
    const del = lines.find((l) => l.kind === 'del');
    const add = lines.find((l) => l.kind === 'add');
    expect(del).toEqual({ kind: 'del', text: 'e', oldNo: 5, newNo: null });
    expect(add).toEqual({ kind: 'add', text: 'E', oldNo: null, newNo: 5 });
    expect(lines.at(-1)).toEqual({ kind: 'ctx', text: 'j', oldNo: 10, newNo: 10 });
  });

  it('keeps later line numbers in step after an insertion', () => {
    const after = before.replace('\nc\n', '\nc\nc2\n');
    const lines = diffLines(before, after);
    expect(diffStats(lines)).toEqual({ added: 1, removed: 0 });
    expect(lines.find((l) => l.text === 'd')).toEqual({ kind: 'ctx', text: 'd', oldNo: 4, newNo: 5 });
  });
});

describe('hunks', () => {
  it('wraps a change in three lines of context and merges close changes', () => {
    const after = before.replace('\nb\n', '\nB\n').replace('\ni\n', '\nI\n');
    const parts = hunks(diffLines(before, after));
    expect(parts).toHaveLength(2);
    expect(parts[0].oldStart).toBe(1);
    expect(parts[0].lines.map((l) => l.text)).toEqual(['a', 'b', 'B', 'c', 'd', 'e']);
    expect(parts[1].lines.map((l) => l.text)).toEqual(['f', 'g', 'h', 'i', 'I', 'j']);

    const close = before.replace('\nd\n', '\nD\n').replace('\nf\n', '\nF\n');
    expect(hunks(diffLines(before, close))).toHaveLength(1);
  });
});

describe('unifiedDiff', () => {
  it('renders git-style headers and markers', () => {
    const text = unifiedDiff('image: a:1\nports:\n', 'image: a:2\nports:\n', 'k8s/apps/x/deployment.yaml');
    expect(text.split('\n').slice(0, 5)).toEqual([
      '--- a/k8s/apps/x/deployment.yaml',
      '+++ b/k8s/apps/x/deployment.yaml',
      '@@ -1,2 +1,2 @@',
      '-image: a:1',
      '+image: a:2',
    ]);
    expect(unifiedDiff('x\n', 'x\n', 'f')).toBe('');
  });
});


describe('splitDiff', () => {
  it('pairs a replaced line on one row and lets unpaired changes face an empty cell', () => {
    const after = before.replace('\ne\n', '\nE\nE2\n');
    const [hunk] = hunks(diffLines(before, after));
    const rows = splitDiff(hunk.lines);
    const changed = rows.filter((r) => r.left?.kind !== 'ctx' || r.right?.kind !== 'ctx');
    expect(changed).toHaveLength(2);
    expect(changed[0].left?.text).toBe('e');
    expect(changed[0].right?.text).toBe('E');
    expect(changed[1].left).toBeNull();
    expect(changed[1].right?.text).toBe('E2');
    // Context stays on both sides.
    expect(rows[0].left?.text).toBe(rows[0].right?.text);
  });
});

describe('parseUnified', () => {
  it('round-trips what unifiedDiff produced, numbers included', () => {
    const after = before.replace('\nc\n', '\nc\nc2\n').replace('\nh\n', '\n');
    const text = unifiedDiff(before, after, 'k8s/apps/x/deployment.yaml');
    const parsed = parseUnified(text);
    expect(parsed.map((h) => h.lines.map((l) => [l.kind, l.text, l.oldNo, l.newNo]))).toEqual(
      hunks(diffLines(before, after)).map((h) => h.lines.map((l) => [l.kind, l.text, l.oldNo, l.newNo])),
    );
    expect(parseUnified('')).toEqual([]);
  });
});
