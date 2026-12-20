import { createPinia, setActivePinia } from 'pinia';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '../api/client';

const health = vi.fn();
const control = vi.fn();
vi.mock('../api/hub', () => ({ hub: { health: () => health(), control: () => control() } }));

const { useSession } = await import('./session');

describe('session.check', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    health.mockReset();
    control.mockReset();
  });

  it('tells an old Bifrost hub from something that is not one', async () => {
    // A hub from before the app: /health has no version or api, /control has a mode.
    health.mockResolvedValue({ status: 'ok' });
    control.mockResolvedValue({ mode: 'off' });
    expect(await useSession().check('https://hub.example')).toMatchObject({
      problem: 'too-old-no-login',
      mode: 'off',
      version: '',
    });
    control.mockResolvedValue({ mode: 'oidc' });
    expect((await useSession().check('https://hub.example')).problem).toBe('too-old');
  });

  it('is not a hub when /control does not answer like one', async () => {
    health.mockResolvedValue({ status: 'ok' });
    control.mockRejectedValue(new ApiError(404, 'not found'));
    expect((await useSession().check('https://other.example')).problem).toBe('not-bifrost');
    control.mockResolvedValue({ whatever: true });
    expect((await useSession().check('https://other.example')).problem).toBe('not-bifrost');
  });

  it('passes a current hub with a login, and names the missing login otherwise', async () => {
    health.mockResolvedValue({ status: 'ok', version: '0.35.0', api: 1 });
    control.mockResolvedValue({ mode: 'oidc' });
    expect(await useSession().check('https://hub.example')).toMatchObject({
      problem: null,
      version: '0.35.0',
    });
    control.mockResolvedValue({ mode: 'off' });
    expect((await useSession().check('https://hub.example')).problem).toBe('no-login');
  });
});
