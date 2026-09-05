import { describe, expect, it } from 'vitest';

import type { UpdateRow } from '@/api/types';

import {
  applicable,
  availableKinds,
  bestRef,
  candidateRef,
  regexError,
  shortRef,
} from './updates';

function row(overrides: Partial<UpdateRow> = {}): UpdateRow {
  return {
    target: 'docker:node-1:romm',
    name: 'romm',
    node_name: 'pi',
    source: 'docker',
    image: 'rommapp/romm:5.2.0',
    current: '5.2.0',
    image_digest: null,
    candidates: { patch: '5.2.3', minor: '5.4.0', major: null, digest: null },
    update: '5.4.0',
    update_kind: 'minor',
    policy: { track: 'major', ignore_re: '', inherited: true },
    git: true,
    checked_at: 1000,
    ...overrides,
  };
}

describe('update helpers', () => {
  it('lists candidate kinds smallest step first', () => {
    expect(availableKinds(row())).toEqual(['patch', 'minor']);
    expect(availableKinds(row({ candidates: { patch: null, minor: null, major: null, digest: null } }))).toEqual([]);
  });

  it('builds full refs for candidates and keeps the tag for a new build', () => {
    expect(candidateRef(row(), 'patch')).toBe('rommapp/romm:5.2.3');
    expect(candidateRef(row(), 'major')).toBeNull();
    const mutable = row({
      image: 'pihole/pihole:latest',
      current: 'latest',
      candidates: { patch: null, minor: null, major: null, digest: 'sha256:abc' },
      update: 'latest',
      update_kind: 'digest',
    });
    expect(candidateRef(mutable, 'digest')).toBe('pihole/pihole:latest');
  });

  it('bestRef follows the hub-chosen update', () => {
    expect(bestRef(row())).toBe('rommapp/romm:5.4.0');
    expect(bestRef(row({ update: null, update_kind: null }))).toBeNull();
  });

  it('only rows in Git with candidates can be applied', () => {
    expect(applicable(row())).toBe(true);
    expect(applicable(row({ git: false }))).toBe(false);
    expect(applicable(row({ candidates: { patch: null, minor: null, major: null, digest: null } }))).toBe(false);
  });

  it('validates ignore patterns, tolerating the Python inline flag', () => {
    expect(regexError('(?i)(rc|beta)')).toBeNull();
    expect(regexError('(rc|beta')).not.toBeNull();
  });
});

describe('shortRef', () => {
  it('collapses digest-like refs and keeps normal tags', () => {
    expect(shortRef('b93f574cd101b17ce968e8578089cf12637b12c0d09885acf3da734ef0a3f588')).toBe(
      'b93f574cd101…',
    );
    expect(shortRef('sha256:b93f574cd101b17ce968e8578089cf12637b12c0d09885acf3da734ef0a3f588')).toBe(
      'b93f574cd101…',
    );
    expect(shortRef('2.6.0')).toBe('2.6.0');
    expect(shortRef('2026.6.0-alpine')).toBe('2026.6.0-alpine');
  });
});
