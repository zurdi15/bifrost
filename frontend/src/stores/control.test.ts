import { createPinia, setActivePinia } from 'pinia';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { ActionInfo, ContainerInfo, NodeInfo } from '@/api/types';

vi.mock('@/api/client', async () => {
  const actual = await vi.importActual<typeof import('@/api/client')>('@/api/client');
  return {
    ApiError: actual.ApiError,
    api: {
      control: vi.fn(),
      me: vi.fn(),
      logout: vi.fn(),
      verifyOperator: vi.fn(),
      submitAction: vi.fn(),
      listActions: vi.fn(),
      getAction: vi.fn(),
      cancelAction: vi.fn(),
    },
  };
});

import { ApiError, api } from '@/api/client';
import { getOperatorKey, setOperatorKey } from '@/api/operator';

import { useControlStore } from './control';

function action(overrides: Partial<ActionInfo> = {}): ActionInfo {
  return {
    id: 1,
    kind: 'docker.restart',
    target: 'docker:node-1:romm',
    label: 'restart romm',
    params: {},
    status: 'queued',
    requested_ip: null,
    created_at: 100,
    started_at: null,
    finished_at: null,
    result: null,
    error: null,
    log_bytes: 0,
    ...overrides,
  };
}

function card(overrides: Partial<ContainerInfo> = {}): ContainerInfo {
  return {
    id: 'c1',
    name: 'romm',
    image: null,
    state: 'running',
    health: null,
    ports: [],
    meta: {},
    started_at: 0,
    updated_at: 0,
    node_uuid: 'node-1',
    node_name: 'pi',
    source: 'docker',
    ...overrides,
  };
}

const node = (caps: string[]): NodeInfo => ({
  uuid: 'node-1',
  name: 'pi',
  kind: 'agent',
  status: 'online',
  url: null,
  os: null,
  arch: null,
  agent_version: null,
  boot_ts: null,
  labels: {},
  last_seen: null,
  created_at: 0,
  live: null,
  caps,
});

describe('control store', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    setOperatorKey(null);
    vi.mocked(api.control).mockReset();
    vi.mocked(api.verifyOperator).mockReset();
    vi.mocked(api.submitAction).mockReset();
    vi.mocked(api.listActions).mockReset().mockResolvedValue([]);
  });

  it('is off until the hub says otherwise', async () => {
    const store = useControlStore();
    expect(store.enabled).toBe(false);
    vi.mocked(api.control).mockResolvedValue({ mode: 'open', login_url: null });
    await store.load();
    expect(store.enabled).toBe(true);
    expect(store.unlocked).toBe(true);
  });

  it('re-verifies a stored key on load and drops a stale one', async () => {
    setOperatorKey('old');
    vi.mocked(api.control).mockResolvedValue({ mode: 'key', login_url: null });
    vi.mocked(api.verifyOperator).mockResolvedValue(false);
    const store = useControlStore();
    await store.load();
    expect(store.unlocked).toBe(false);
    expect(getOperatorKey()).toBeNull();
  });

  it('prompts once, verifies the key and unlocks', async () => {
    vi.mocked(api.control).mockResolvedValue({ mode: 'key', login_url: null });
    vi.mocked(api.verifyOperator).mockResolvedValueOnce(false).mockResolvedValueOnce(true);
    const store = useControlStore();
    await store.load();

    const first = store.ensureUnlocked();
    const second = store.ensureUnlocked(); // concurrent callers share the prompt
    expect(store.prompt).not.toBeNull();

    await store.submitKey('nope');
    expect(store.prompt?.error).toBe('wrong');
    expect(store.unlocked).toBe(false);

    await store.submitKey('right');
    await expect(first).resolves.toBe(true);
    await expect(second).resolves.toBe(true);
    expect(store.unlocked).toBe(true);
    expect(getOperatorKey()).toBe('right');
    expect(store.prompt).toBeNull();
  });

  it('resolves false when the prompt is cancelled', async () => {
    vi.mocked(api.control).mockResolvedValue({ mode: 'key', login_url: null });
    const store = useControlStore();
    await store.load();
    const pending = store.ensureUnlocked();
    store.cancelPrompt();
    await expect(pending).resolves.toBe(false);
    expect(store.unlocked).toBe(false);
  });

  it('runs an action and tracks it', async () => {
    vi.mocked(api.control).mockResolvedValue({ mode: 'open', login_url: null });
    vi.mocked(api.submitAction).mockResolvedValue(action({ id: 7 }));
    const store = useControlStore();
    await store.load();
    const submitted = await store.run('docker.restart', 'docker:node-1:romm', 'restart romm');
    expect(submitted?.id).toBe(7);
    expect(api.submitAction).toHaveBeenCalledWith({
      kind: 'docker.restart',
      target: 'docker:node-1:romm',
      params: {},
    });
    expect(store.isBusy('docker:node-1:romm')).toBe(true);
  });

  it('turns a 409 into a notice instead of throwing', async () => {
    vi.mocked(api.control).mockResolvedValue({ mode: 'open', login_url: null });
    vi.mocked(api.submitAction).mockRejectedValue(new ApiError(409, 'POST /actions → 409', 'no docker.control'));
    const store = useControlStore();
    await store.load();
    await expect(store.run('docker.restart', 'docker:node-1:romm')).resolves.toBeNull();
    expect(store.notices).toHaveLength(1);
    expect(store.notices[0].key).toBe('control.notice.noCapability');
  });

  it('upserts actions from bus events', async () => {
    const store = useControlStore();
    store.applyEvent('action.started', {
      id: 3,
      kind: 'k8s.restart',
      target: 'k8s:1:deployment:apps:romm',
      label: 'restart romm',
      status: 'running',
    });
    expect(store.actions.get(3)?.status).toBe('running');
    expect(store.running).toHaveLength(1);

    store.applyEvent('action.failed', { id: 3, status: 'failed', error: 'timeout' });
    const failed = store.actions.get(3)!;
    expect(failed.status).toBe('failed');
    expect(failed.error).toBe('timeout');
    expect(failed.kind).toBe('k8s.restart'); // kept from the started frame
    expect(failed.finished_at).not.toBeNull();
    expect(store.running).toHaveLength(0);

    store.applyEvent('metrics.live', { id: 9 }); // ignored
    expect(store.actions.has(9)).toBe(false);
  });

  it('gates canAct on mode, target and agent capability', async () => {
    const store = useControlStore();
    expect(store.canAct(card(), node(['docker', 'docker.control']))).toBe(false); // off
    vi.mocked(api.control).mockResolvedValue({ mode: 'key', login_url: null });
    await store.load();
    expect(store.canAct(card(), node(['docker']))).toBe(false);
    expect(store.canAct(card(), node(['docker', 'docker.control']))).toBe(true);
    expect(store.canAct(card({ source: 'node' }), node(['docker.control']))).toBe(false);
    expect(store.canAct(card({ id: 'k8s:1:deployment:apps:romm', source: 'k8s' }), null)).toBe(true);
  });
});

describe('control store with OIDC (F17)', () => {
  const OIDC = { mode: 'oidc' as const, login_url: '/api/v1/auth/oidc/login' };
  const ALICE = {
    kind: 'user' as const,
    name: 'alice',
    owner: null,
    can_operate: true,
    mode: 'oidc' as const,
    login_url: OIDC.login_url,
  };
  const assign = vi.fn();

  beforeEach(() => {
    setActivePinia(createPinia());
    vi.mocked(api.control).mockReset().mockResolvedValue(OIDC);
    vi.mocked(api.me).mockReset();
    vi.mocked(api.submitAction).mockReset();
    vi.mocked(api.listActions).mockReset().mockResolvedValue([]);
    assign.mockReset();
    vi.stubGlobal('location', {
      ...window.location,
      pathname: '/nodes',
      search: '',
      hash: '',
      assign,
    });
  });

  it('a signed-in operator is unlocked without any prompt', async () => {
    vi.mocked(api.me).mockResolvedValue(ALICE);
    const store = useControlStore();
    await store.load();
    expect(store.signedIn).toBe(true);
    expect(store.unlocked).toBe(true);
    expect(await store.ensureUnlocked()).toBe(true);
    expect(store.prompt).toBeNull();
  });

  it('no session: the first write goes to the login and comes back here', async () => {
    vi.mocked(api.me).mockResolvedValue({ ...ALICE, kind: 'none', name: null, can_operate: false });
    const store = useControlStore();
    await store.load();
    expect(await store.ensureUnlocked()).toBe(false);
    expect(assign).toHaveBeenCalledWith('/api/v1/auth/oidc/login?next=%2Fnodes');
    expect(api.submitAction).not.toHaveBeenCalled();
  });

  it('signed in without operate: a notice, no login loop', async () => {
    vi.mocked(api.me).mockResolvedValue({ ...ALICE, can_operate: false });
    const store = useControlStore();
    await store.load();
    expect(await store.ensureUnlocked()).toBe(false);
    expect(assign).not.toHaveBeenCalled();
    expect(store.notices.at(-1)?.key).toBe('control.notice.forbidden');
  });

  it('a session that ended mid-way sends the write to the login', async () => {
    vi.mocked(api.me).mockResolvedValue(ALICE);
    vi.mocked(api.submitAction).mockRejectedValue(new ApiError(401, 'POST /actions → 401'));
    const store = useControlStore();
    await store.load();
    expect(await store.run('docker.restart', 'docker:node-1:romm')).toBeNull();
    expect(assign).toHaveBeenCalledOnce();
  });

  it('alert-rule writes ask for identity only in oidc mode', async () => {
    vi.mocked(api.control).mockResolvedValue({ mode: 'key', login_url: null });
    const store = useControlStore();
    await store.load();
    expect(await store.ensureIdentity()).toBe(true);
    expect(store.prompt).toBeNull();
  });
});

describe('reading behind the login (OIDC, read_open false)', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    vi.mocked(api.listActions).mockReset().mockResolvedValue([]);
    vi.mocked(api.control)
      .mockReset()
      .mockResolvedValue({ mode: 'oidc', login_url: '/api/v1/auth/oidc/login', read_open: false });
  });

  it('nobody signed in: only the login screen', async () => {
    vi.mocked(api.me).mockReset().mockResolvedValue({
      kind: 'none',
      name: null,
      owner: null,
      can_operate: false,
      mode: 'oidc',
      login_url: '/api/v1/auth/oidc/login',
    });
    const store = useControlStore();
    expect(store.needsLogin).toBe(false); // not before the hub has answered
    await store.load();
    expect(store.needsLogin).toBe(true);
  });

  it('a 401 anywhere re-checks who we are', async () => {
    const me = vi.mocked(api.me).mockReset().mockResolvedValue({
      kind: 'user',
      name: 'alice',
      owner: null,
      can_operate: true,
      mode: 'oidc',
      login_url: '/api/v1/auth/oidc/login',
    });
    const store = useControlStore();
    await store.load();
    expect(store.needsLogin).toBe(false);
    me.mockResolvedValue({ ...(await me.getMockImplementation()!()), kind: 'none', can_operate: false });
    window.dispatchEvent(new Event('bf:unauthorized'));
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(store.needsLogin).toBe(true);
  });
});
