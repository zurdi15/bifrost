import { readFileSync } from 'node:fs';

import { beforeEach, describe, expect, it, vi } from 'vitest';

describe('useScheme', () => {
  beforeEach(() => {
    vi.resetModules();
    const store = new Map<string, string>();
    vi.stubGlobal('localStorage', {
      getItem: (key: string) => store.get(key) ?? null,
      setItem: (key: string, value: string) => void store.set(key, value),
    });
    delete document.documentElement.dataset.scheme;
  });

  it('is dark until someone says otherwise, whatever the system prefers', async () => {
    const { useScheme } = await import('./useScheme');
    expect(useScheme().preference.value).toBe('dark');
    expect(document.documentElement.dataset.scheme).toBe('dark');
  });

  it('keeps an explicit choice, and "system" leaves it to the media query', async () => {
    const { SCHEME_KEY, useScheme } = await import('./useScheme');
    const { setPreference } = useScheme();
    setPreference('light');
    expect(localStorage.getItem(SCHEME_KEY)).toBe('light');
    expect(document.documentElement.dataset.scheme).toBe('light');
    setPreference('system');
    expect(localStorage.getItem(SCHEME_KEY)).toBe('system');
    expect(document.documentElement.dataset.scheme).toBeUndefined();
  });

  it('is applied before the first paint by the same key', async () => {
    const { SCHEME_KEY } = await import('./useScheme');
    const html = readFileSync('index.html', 'utf8');
    const script = /<script>(.*?)<\/script>/s.exec(html)?.[1] ?? '';
    expect(script).toContain(`'${SCHEME_KEY}'`);
    const run = () => new Function(script)();
    run();
    expect(document.documentElement.dataset.scheme).toBe('dark');
    localStorage.setItem(SCHEME_KEY, 'light');
    run();
    expect(document.documentElement.dataset.scheme).toBe('light');
    localStorage.setItem(SCHEME_KEY, 'system');
    run();
    expect(document.documentElement.dataset.scheme).toBeUndefined();
  });
});
