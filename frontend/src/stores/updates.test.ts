import { createPinia, setActivePinia } from 'pinia';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { ActionInfo, UpdateRow } from '@/api/types';

vi.mock('@/api/client', async () => {
  const actual = await vi.importActual<typeof import('@/api/client')>('@/api/client');
  return {
    ApiError: actual.ApiError,
    api: {
      updates: vi.fn(),
      applyUpdates: vi.fn(),
      sweepUpdates: vi.fn(),
      putUpdatePolicy: vi.fn(),
      deleteUpdatePolicy: vi.fn(),
      control: vi.fn(),
      verifyOperator: vi.fn(),
      listActions: vi.fn(),
      snapshot: vi.fn(),
    },
  };
});

import { api } from '@/api/client';
import { useControlStore } from '@/stores/control';

import { useUpdatesStore } from './updates';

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
    policy: { track: 'major', ignore_re: '(?i)(rc)', inherited: true },
    git: true,
    checked_at: 1000,
    ...overrides,
  };
}

const ROWS: UpdateRow[] = [
  row(),
  row({ target: 'k8s:1:deployment:apps:jellyfin', name: 'jellyfin', node_name: 'k3s', source: 'k8s', update: null, update_kind: null, candidates: { patch: null, minor: null, major: null, digest: null } }),
  row({ target: 'docker:node-1:portainer', name: 'portainer', git: false, update: '2.20.0', update_kind: 'minor' }),
];

describe('updates store', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.mocked(api.updates).mockReset().mockResolvedValue(ROWS);
    vi.mocked(api.applyUpdates).mockReset();
    vi.mocked(api.putUpdatePolicy).mockReset().mockResolvedValue(undefined);
    vi.mocked(api.deleteUpdatePolicy).mockReset().mockResolvedValue(undefined);
  });

  it('loads rows, counts updates and learns the default policy', async () => {
    const store = useUpdatesStore();
    await store.load();
    expect(store.rows).toHaveLength(3);
    expect(store.count).toBe(2);
    expect(store.defaultPolicy.track).toBe('major');
    expect(store.rowFor('docker:node-1:romm')?.name).toBe('romm');
  });

  it('selects the best candidate by default and a class on demand', async () => {
    const store = useUpdatesStore();
    await store.load();
    expect(store.choose('docker:node-1:romm')).toBe(true);
    expect(store.selection.get('docker:node-1:romm')).toBe('rommapp/romm:5.4.0');
    expect(store.choose('docker:node-1:romm', 'patch')).toBe(true);
    expect(store.selection.get('docker:node-1:romm')).toBe('rommapp/romm:5.2.3');
    expect(store.choose('docker:node-1:romm', 'major')).toBe(false);
    // Not in Git → never selectable, whatever the registry says.
    expect(store.choose('docker:node-1:portainer')).toBe(false);
    store.toggle('docker:node-1:romm');
    expect(store.selection.size).toBe(0);
  });

  it('applies the selection as one action and clears it', async () => {
    const control = useControlStore();
    control.mode = 'open';
    const store = useUpdatesStore();
    await store.load();
    store.choose('docker:node-1:romm', 'patch');
    const action = { id: 7, kind: 'gitops.update', target: 'gitops:batch', label: 'update 1 service', status: 'queued' } as ActionInfo;
    vi.mocked(api.applyUpdates).mockResolvedValue(action);
    expect(await store.apply()).toEqual(action);
    expect(api.applyUpdates).toHaveBeenCalledWith([
      { target: 'docker:node-1:romm', image: 'rommapp/romm:5.2.3' },
    ]);
    expect(store.selection.size).toBe(0);
    expect(control.actions.get(7)?.kind).toBe('gitops.update');
  });

  it('edits policies optimistically and falls back to inherited', async () => {
    const control = useControlStore();
    control.mode = 'open';
    const store = useUpdatesStore();
    await store.load();
    expect(await store.setPolicy('docker:node-1:romm', 'pinned')).toBe(true);
    expect(api.putUpdatePolicy).toHaveBeenCalledWith('docker:node-1:romm', 'pinned', undefined);
    expect(await store.setPolicy('docker:node-1:romm', null)).toBe(true);
    expect(api.deleteUpdatePolicy).toHaveBeenCalledWith('docker:node-1:romm');
    expect(await store.setPolicy('*', 'minor', '(?i)(rc|beta)')).toBe(true);
    expect(api.putUpdatePolicy).toHaveBeenLastCalledWith('*', 'minor', '(?i)(rc|beta)');
  });
});

describe('updates store under an event storm', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.mocked(api.updates).mockReset();
  });

  it('collapses concurrent loads into the one in flight and a single re-read', async () => {
    const pending: ((rows: UpdateRow[]) => void)[] = [];
    vi.mocked(api.updates).mockImplementation(() => new Promise((resolve) => pending.push(resolve)));
    const store = useUpdatesStore();

    const loads = Array.from({ length: 20 }, () => store.load());
    expect(api.updates).toHaveBeenCalledTimes(1);

    pending[0]!([]);
    await vi.waitFor(() => expect(api.updates).toHaveBeenCalledTimes(2));
    pending[1]!([row()]);
    await Promise.all(loads);

    expect(api.updates).toHaveBeenCalledTimes(2);
    expect(store.rows).toHaveLength(1);
  });
});
