import { describe, expect, it } from 'vitest';

import {
  argoLabel,
  argoQuiet,
  argoTone,
  cloneState,
  formatDrift,
  imageRepo,
  imageTag,
  shortRemote,
  withTag,
} from './gitops';

describe('image refs', () => {
  it('splits tags from repos, registry ports included', () => {
    expect(imageTag('rommapp/romm:5.2.0')).toBe('5.2.0');
    expect(imageTag('ghcr.io/zurdi15/bifrost-hub:0.33.1')).toBe('0.33.1');
    expect(imageTag('localhost:5000/x/y:1.0')).toBe('1.0');
    expect(imageTag('localhost:5000/x/y')).toBe('latest');
    expect(imageTag('nginx')).toBe('latest');
    expect(imageRepo('localhost:5000/x/y:1.0')).toBe('localhost:5000/x/y');
    expect(imageRepo('nginx')).toBe('nginx');
    expect(withTag('rommapp/romm:5.2.0', '5.3.0')).toBe('rommapp/romm:5.3.0');
  });

  it('shows digests as a short hash', () => {
    expect(imageTag('nginx@sha256:abcdef0123456789')).toBe('sha256:abcde…');
    expect(imageRepo('nginx@sha256:abcdef')).toBe('nginx');
  });

  it('formats drift for the card', () => {
    expect(formatDrift({ kind: 'image', git: 'a/b:2.0', running: 'a/b:1.0' })).toBe(
      'git 2.0 · runs 1.0',
    );
  });
});

describe('argo', () => {
  it('stays quiet when synced and healthy, speaks otherwise', () => {
    expect(argoQuiet(null)).toBe(true);
    expect(argoQuiet({ name: 'x', sync: 'Synced', health: 'Healthy', revision: null })).toBe(true);
    const out = { name: 'x', sync: 'OutOfSync', health: 'Healthy', revision: null };
    expect(argoQuiet(out)).toBe(false);
    expect(argoLabel(out)).toBe('OutOfSync');
    expect(argoTone(out)).toBe('warn');
    const bad = { name: 'x', sync: 'Synced', health: 'Degraded', revision: null };
    expect(argoLabel(bad)).toBe('Degraded');
    expect(argoTone(bad)).toBe('down');
    expect(argoTone({ name: 'x', sync: 'Synced', health: 'Progressing', revision: null })).toBe(
      'brand',
    );
  });
});

describe('clones', () => {
  it('shortens remotes of both syntaxes', () => {
    expect(shortRemote('git@github.com:zurdi15/ginnugagap.git')).toBe('zurdi15/ginnugagap');
    expect(shortRemote('https://github.com/zurdi15/ginnugagap.git')).toBe('zurdi15/ginnugagap');
    expect(shortRemote(null)).toBe('—');
  });

  it('classifies clone state', () => {
    expect(cloneState(null)).toBe('none');
    expect(cloneState({ remote: 'x', head: null, branch: null, behind: null, tracked: false })).toBe(
      'foreign',
    );
    expect(cloneState({ remote: 'x', head: 'a', branch: 'main', behind: 3, tracked: true })).toBe(
      'behind',
    );
    expect(cloneState({ remote: 'x', head: 'a', branch: 'main', behind: 0, tracked: true })).toBe(
      'current',
    );
    expect(cloneState({ remote: 'x', head: 'a', branch: 'main', behind: null, tracked: true })).toBe(
      'unknown',
    );
  });
});
