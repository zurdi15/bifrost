import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';

describe('hub types', () => {
  it('are the web client’s, byte for byte', () => {
    const here = (path: string) =>
      readFileSync(fileURLToPath(new URL(path, import.meta.url)), 'utf8');
    expect(here('./hub-types.ts')).toBe(here('../../../frontend/src/api/types.ts'));
  });
});
