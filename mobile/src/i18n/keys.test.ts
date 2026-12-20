import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

import webEn from '../../../frontend/src/i18n/en.json';
import webEs from '../../../frontend/src/i18n/es.json';
import en from './en';
import es from './es';

// Every literal key a screen asks for exists in both languages: the app's own with t('…'),
// the web's with tw('…') under `web.`. Keys built at runtime are not checked here.
const SRC = join(__dirname, '..');
// Verbatim copies of the web's modules translate through the web's strings.
const SHARED = /[\\/](utils|composables)[\\/]/;

function files(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return files(path);
    return /\.(vue|ts)$/.test(name) && !name.endsWith('.test.ts') && !SHARED.test(path)
      ? [path]
      : [];
  });
}

function has(messages: unknown, key: string): boolean {
  let node: unknown = messages;
  for (const part of key.split('.')) {
    if (typeof node !== 'object' || node === null || !(part in node)) return false;
    node = (node as Record<string, unknown>)[part];
  }
  return typeof node === 'string';
}

function keys(pattern: RegExp): string[] {
  const out = new Set<string>();
  for (const file of files(SRC)) {
    for (const match of readFileSync(file, 'utf8').matchAll(pattern)) out.add(match[1]!);
  }
  return [...out].sort();
}

describe('translations', () => {
  it("has every t('…') key in Spanish and English", () => {
    const used = keys(/(?<![\w.])t\(\s*'([a-zA-Z][\w-]*(?:\.[\w-]+)+)'/g);
    expect(used.filter((k) => !has(es, k))).toEqual([]);
    expect(used.filter((k) => !has(en, k))).toEqual([]);
  });

  it("has every tw('…') key in the web's Spanish and English", () => {
    const used = keys(/\btw\(\s*'([a-zA-Z][\w-]*(?:\.[\w-]+)+)'/g);
    expect(used.filter((k) => !has(webEs, k))).toEqual([]);
    expect(used.filter((k) => !has(webEn, k))).toEqual([]);
  });
});
