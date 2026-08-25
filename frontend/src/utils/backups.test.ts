import { describe, expect, it } from 'vitest';

import type { BackupRow } from '@/api/types';
import { backupRows, backupState, backupTone, formatNext } from './backups';

const base: BackupRow = {
  target: 'k8s:1:cronjob:admin:volume-backup',
  name: 'volume-backup',
  namespace: 'admin',
  schedule: '0 3 5,15,25 * *',
  timezone: 'Europe/Madrid',
  suspended: false,
  last: { ts: 1_700_000_000, duration_s: 1800, succeeded: true, size_bytes: 42, job_name: 'x' },
  next_ts: 1_700_500_000,
  overdue: false,
};

describe('backupState', () => {
  it('reads success, failure, overdue, suspended and never in that precedence', () => {
    expect(backupState(base)).toBe('ok');
    expect(backupState({ ...base, last: { ...base.last!, succeeded: false } })).toBe('failed');
    expect(backupState({ ...base, overdue: true })).toBe('overdue');
    expect(backupState({ ...base, overdue: true, suspended: true })).toBe('suspended');
    expect(backupState({ ...base, last: null })).toBe('never');
  });

  it('maps every state to a tone that is never neutral for trouble', () => {
    expect(backupTone('ok')).toBe('up');
    expect(backupTone('overdue')).toBe('warn');
    expect(backupTone('failed')).toBe('down');
    expect(backupTone('suspended')).toBe('unknown');
    expect(backupTone('never')).toBe('unknown');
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

describe('backupRows', () => {
  it('accepts an array or any wrapping object key the hub may use', () => {
    expect(backupRows([base])).toHaveLength(1);
    expect(backupRows({ cronjobs: [base] })).toHaveLength(1);
    expect(backupRows({ items: [base, base] })).toHaveLength(2);
    expect(backupRows({ configured: false })).toEqual([]);
    expect(backupRows(null)).toEqual([]);
  });
});
