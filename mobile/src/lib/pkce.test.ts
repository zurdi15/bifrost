import { describe, expect, it } from 'vitest';

import { normalizeHubUrl } from '../api/client';
import { parseLink } from '../native/links';
import { challengeOf, newVerifier } from './pkce';

describe('pkce', () => {
  it('makes the RFC 7636 challenge', async () => {
    // RFC 7636 appendix B
    expect(await challengeOf('dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk')).toBe(
      'E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM',
    );
    expect(newVerifier()).toMatch(/^[A-Za-z0-9_-]{43}$/);
  });
});

describe('links and hub URLs', () => {
  it('reads the three deep links and nothing else', () => {
    expect(parseLink('dev.zurdi.bifrost://auth?code=abc')).toEqual({
      kind: 'auth',
      code: 'abc',
      error: null,
    });
    expect(parseLink('dev.zurdi.bifrost://auth?error=forbidden')).toEqual({
      kind: 'auth',
      code: null,
      error: 'forbidden',
    });
    expect(parseLink('dev.zurdi.bifrost://notification/42?action=rollback')).toEqual({
      kind: 'notification',
      id: 42,
      action: 'rollback',
    });
    expect(parseLink('dev.zurdi.bifrost://connect?hub=https%3A%2F%2Fhub.example')).toEqual({
      kind: 'connect',
      hub: 'https://hub.example',
    });
    expect(parseLink('dev.zurdi.bifrost://connect?hub=javascript:alert(1)')).toBeNull();
    expect(parseLink('https://evil.example/auth?code=x')).toBeNull();
  });

  it('normalizes what the user types as the hub', () => {
    expect(normalizeHubUrl(' hub.example/ ')).toBe('https://hub.example');
    expect(normalizeHubUrl('http://192.168.1.5:8000')).toBe('http://192.168.1.5:8000');
    expect(normalizeHubUrl('https://example.org/bifrost/')).toBe('https://example.org/bifrost');
    expect(normalizeHubUrl('ftp://x')).toBeNull();
    expect(normalizeHubUrl('https://user:pw@hub.example')).toBeNull();
    expect(normalizeHubUrl('')).toBeNull();
  });
});
