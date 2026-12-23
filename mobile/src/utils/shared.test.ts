import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';

/** Logic the app takes from the web as is: same file, same behaviour, one place to fix. */
const SHARED: [app: string, web: string][] = [
  ['./format.ts', 'utils/format.ts'],
  ['./gitops.ts', 'utils/gitops.ts'],
  ['./diff.ts', 'utils/diff.ts'],
  ['./scaffold.ts', 'utils/scaffold.ts'],
  ['./backups.ts', 'utils/backups.ts'],
  ['./autoIcon.ts', 'utils/autoIcon.ts'],
  ['./targets.ts', 'utils/targets.ts'],
  ['./updates.ts', 'utils/updates.ts'],
  ['./events.ts', 'utils/events.ts'],
  ['./history.ts', 'utils/history.ts'],
  ['../composables/useTailnetLayout.ts', 'composables/useTailnetLayout.ts'],
];

const read = (path: string) => readFileSync(fileURLToPath(new URL(path, import.meta.url)), 'utf8');

describe('shared with the web', () => {
  it.each(SHARED)('%s is the web’s %s, byte for byte', (app, web) => {
    expect(read(app)).toBe(read(`../../../frontend/src/${web}`));
  });
});
