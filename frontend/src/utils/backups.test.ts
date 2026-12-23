import { describe, expect, it } from 'vitest';

import type { BackupRow } from '@/api/types';
import { backupState, formatNext } from './backups';

const run = {
  ts: 1_700_000_000,
  duration_s: 1800,
  succeeded: true,
  size_bytes: 42,
  job_name: 'x',
  failure_reason: null,
};
const base: BackupRow = {
  target: 'k8s:1:cronjob:admin:volume-backup',
  cluster_id: 1,
  name: 'volume-backup',
  namespace: 'admin',
  schedule: '0 3 5,15,25 * *',
  timezone: 'Europe/Madrid',
  suspended: false,
  running: false,
  last: run,
  last_success: run,
  last_success_ts: run.ts,
  next_ts: 1_700_500_000,
  overdue: false,
  due_ts: null,
};
const failed = { ...base, last: { ...run, succeeded: false } };

describe('backupState', () => {
  it('reads suspended, running, overdue and failed in that precedence', () => {
    expect(backupState(base)).toBe('ok');
    expect(backupState(failed)).toBe('failed');
    expect(backupState({ ...failed, overdue: true })).toBe('overdue');
    expect(backupState({ ...failed, overdue: true, running: true })).toBe('running');
    expect(backupState({ ...base, overdue: true, suspended: true })).toBe('suspended');
    expect(backupState({ ...base, last: null, last_success: null, last_success_ts: null })).toBe(
      'never',
    );
    // The cluster remembers a success whose Job is gone.
    expect(backupState({ ...base, last: null, last_success: null })).toBe('ok');
  });
});

describe('formatNext', () => {
  it('formats a future run and hides the past or unknown', () => {
    expect(formatNext(1000 + 3 * 3600, 1000)).toBe('3h 0m');
    expect(formatNext(1000 + 30, 1000)).toBe('<1m');
    expect(formatNext(900, 1000)).toBeNull();
    expect(formatNext(null, 1000)).toBeNull();
  });
});
