import { describe, expect, it } from 'vitest';

import { alignSeries, formatUptime, uptimePct } from './history';

describe('alignSeries', () => {
  it('puts several series on one axis and leaves gaps where one has no row', () => {
    const { times, lines } = alignSeries(
      [
        [[10, 1], [20, 2]],
        [[20, 5], [30, 6]],
      ],
      false,
    );
    expect(times).toEqual([10_000, 20_000, 30_000]);
    expect(lines[0].values).toEqual([1, 2, null]);
    expect(lines[1].values).toEqual([null, 5, 6]);
    expect(lines[0].min).toBeUndefined();
  });

  it('keeps the band of aggregated rows', () => {
    const { lines } = alignSeries([[[60, 2, 1, 3]]], true);
    expect(lines[0]).toEqual({ values: [2], min: [1], max: [3] });
  });

  it('shows an outage as a gap: the ruler has rows the latency does not', () => {
    const latency = [[60, 12], [180, 14]];
    const up = [[60, 1], [120, 0], [180, 1]];
    const { times, lines } = alignSeries([latency], false, up);
    expect(times).toHaveLength(3);
    expect(lines).toHaveLength(1);
    expect(lines[0].values).toEqual([12, null, 14]);
  });
});

describe('uptime', () => {
  it('is the share of probes that answered', () => {
    expect(uptimePct([[1, 1], [2, 0], [3, 1], [4, 1]])).toBe(75);
    expect(uptimePct([])).toBeNull();
  });
  it('never claims a 100% it did not have', () => {
    expect(formatUptime(100)).toBe('100%');
    expect(formatUptime(99.999)).toBe('99.99%');
    expect(formatUptime(75)).toBe('75.00%');
  });
});
