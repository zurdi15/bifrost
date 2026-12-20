// The Telegram bot's test cases (telegram_bot/tests/test_hub.py), ported, plus the app's own.
import { describe, expect, it } from 'vitest';

import type { NotificationItem, Snapshot, UpdateRow } from '../api/types';
import { deploysOf, rollbackOf } from './argo';
import { groupByDay, itemFromPush, matchesFilter, mergeItems } from './inbox';
import { actionsFor, conditionOf, servicesFromSnapshot, targetsByApp } from './services';
import { applicableUpdates, classifyUpdates, withTag } from './updates';

const SNAPSHOT = {
  seq: 1,
  nodes: [],
  containers: {
    n1: [
      {
        name: 'pihole',
        state: 'running',
        health: null,
        node_name: 'pigateway',
        meta: { url: 'https://pihole.example.net' },
        image: 'pihole/pihole:2024.07.0',
        update: '2025.02.1',
      },
      { name: 'bifrost-agent', state: 'running', node_name: 'pigateway', meta: { hide: true } },
      { name: 'caddy', state: 'exited', node_name: 'pigateway', meta: {} },
    ],
  },
  service_cards: [
    {
      id: 'k8s:1:deployment:apps:romm',
      name: 'romm',
      source: 'k8s',
      state: 'running',
      health: 'unhealthy',
      reason: 'CrashLoopBackOff',
      node_name: 'k3s@ginnugagap',
      meta: { url: 'https://romm.example.net' },
      image: 'rommapp/romm:5.2.0',
      argo: { name: 'romm', sync: 'Synced', health: 'Degraded', revision: 'abcdef1234' },
    },
    { id: 'endpoint:x', name: 'haos', source: 'endpoint', state: 'running', meta: {} },
  ],
} as unknown as Snapshot;

describe('services (bot port)', () => {
  it('flattens docker and k8s with their targets, hidden ones out', () => {
    const services = servicesFromSnapshot(SNAPSHOT);
    expect(services.map((s) => [s.group, s.name, s.target])).toEqual([
      ['k3s@ginnugagap', 'romm', 'k8s:1:deployment:apps:romm'],
      ['pigateway', 'caddy', 'docker:n1:caddy'],
      ['pigateway', 'pihole', 'docker:n1:pihole'],
    ]);
    expect(services[0]?.reason).toBe('CrashLoopBackOff');
    expect(services[0]?.argo?.name).toBe('romm');
    expect(conditionOf(services[0]!)).toBe('crashing');
    expect(conditionOf(services[1]!)).toBe('down');
    expect(targetsByApp(services)).toEqual({ romm: 'k8s:1:deployment:apps:romm' });
  });

  it('offers the actions the state allows', () => {
    expect(actionsFor({ source: 'k8s', state: 'running' })).toEqual([['k8s.restart', 'restart']]);
    expect(actionsFor({ source: 'docker', state: 'running' }).map(([k]) => k)).toEqual([
      'docker.restart',
      'docker.stop',
    ]);
    expect(actionsFor({ source: 'docker', state: 'exited' })[0]?.[0]).toBe('docker.start');
    expect(actionsFor({ source: 'docker', state: 'paused' })[0]?.[0]).toBe('docker.unpause');
  });
});

describe('updates (bot port)', () => {
  it('keeps a registry port when swapping the tag', () => {
    expect(withTag('ghcr.io/x/y:1.2', '1.3')).toBe('ghcr.io/x/y:1.3');
    expect(withTag('registry:5000/x/y:1.2', '1.3')).toBe('registry:5000/x/y:1.3');
    expect(withTag('registry:5000/x/y', '1.3')).toBe('registry:5000/x/y:1.3');
  });

  it('classifies rows and builds the apply items', () => {
    const rows = [
      {
        target: 'docker:n1:pihole',
        name: 'pihole',
        image: 'pihole/pihole:2024.07.0',
        current: '2024.07.0',
        update: '2025.02.1',
        update_kind: 'major',
        git: true,
        candidates: {},
      },
      {
        target: 'docker:n1:caddy',
        name: 'caddy',
        image: 'caddy:2.8.4',
        current: '2.8.4',
        update: '2.9.1',
        git: false,
        candidates: {},
      },
      {
        target: 'docker:n1:x',
        name: 'x',
        image: 'x:1.0',
        current: '1.0',
        update: null,
        git: true,
        candidates: { patch: null },
      },
      {
        target: 'docker:n1:y',
        name: 'y',
        image: 'y:latest',
        current: 'latest',
        update: null,
        git: true,
        candidates: { digest: 'sha256:1' },
      },
      {
        target: 'docker:n1:z',
        name: 'z',
        image: 'z:bookworm',
        current: 'bookworm',
        update: null,
        git: true,
        candidates: {},
      },
    ] as unknown as UpdateRow[];
    const groups = classifyUpdates(rows);
    expect(groups.update.map((r) => r.name)).toEqual(['pihole', 'caddy']);
    expect(groups.current.map((r) => r.name)).toEqual(['x']);
    expect(groups.mutable.map((r) => r.name)).toEqual(['y']);
    expect(groups.unversioned.map((r) => r.name)).toEqual(['z']);
    expect(applicableUpdates(groups.update)).toEqual([
      { target: 'docker:n1:pihole', image: 'pihole/pihole:2025.02.1' },
    ]);
  });
});

const item = (over: Partial<NotificationItem>): NotificationItem => ({
  id: 1,
  ts: 1_766_234_567,
  source: 'hub',
  topic: 'deploy.finished',
  status: 'ok',
  severity: 'info',
  category: 'deploy',
  channel: 'deploys',
  title: 't',
  body: '',
  project: null,
  host: null,
  url: null,
  tag: null,
  actions: [],
  data: {},
  read_at: null,
  archived_at: null,
  source_name: null,
  ...over,
});

describe('inbox', () => {
  it('filters by the hub channel', () => {
    expect(matchesFilter(item({ channel: 'alerts' }), 'alerts')).toBe(true);
    expect(matchesFilter(item({ channel: 'deploys' }), 'alerts')).toBe(false);
    expect(matchesFilter(item({ channel: 'info' }), 'all')).toBe(true);
  });

  it('groups by local day, newest first', () => {
    const noon = new Date(2026, 11, 20, 12).getTime() / 1000;
    const groups = groupByDay([
      item({ id: 3, ts: noon }),
      item({ id: 2, ts: noon - 3600 }),
      item({ id: 1, ts: noon - 86_400 }),
    ]);
    expect(groups.map((g) => [g.day, g.items.length])).toEqual([
      ['2026-12-20', 2],
      ['2026-12-19', 1],
    ]);
  });

  it('merges without letting a push row replace a full one', () => {
    const full = item({ id: 5, body: 'full body', read_at: 10 });
    const pushed = itemFromPush({ v: 1, type: 'notification', id: 5, title: 'x' })!;
    const merged = mergeItems(
      [full],
      [pushed, itemFromPush({ v: 1, type: 'notification', id: 6, title: 'new' })!],
    );
    expect(merged.map((m) => m.id)).toEqual([6, 5]);
    expect(merged[1]?.body).toBe('full body');
    expect(itemFromPush({ v: 1, type: 'dismiss', ids: [5] })).toBeNull();
  });
});

describe('argo', () => {
  it('offers the rollback of a failed last deploy only', () => {
    const failed = item({
      id: 9,
      tag: 'deploy:romm:5.3.0',
      status: 'fail',
      data: {
        rollback: {
          kind: 'gitops.revert',
          target: 'k8s:1:deployment:apps:romm',
          params: { commit: 'abc' },
        },
      },
    });
    const older = item({ id: 8, tag: 'deploy:romm:5.2.0', status: 'ok' });
    const other = item({ id: 10, tag: 'deploy:other:1.0', status: 'ok' });
    const deploys = deploysOf('romm', [older, other, failed]);
    expect(deploys.map((d) => d.id)).toEqual([9, 8]);
    expect(rollbackOf(deploys)).toEqual({
      kind: 'gitops.revert',
      target: 'k8s:1:deployment:apps:romm',
      params: { commit: 'abc' },
    });
    expect(rollbackOf([older])).toBeNull();
  });
});
