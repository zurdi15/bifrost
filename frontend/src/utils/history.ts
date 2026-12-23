/** Stored series, as the charts take them. Shared with the app (mobile/src/utils/history.ts). */

export const RANGES = { '1h': 3600, '6h': 6 * 3600, '24h': 24 * 3600, '7d': 7 * 86400 } as const;
export type Range = keyof typeof RANGES;
export const RANGE_ITEMS = (Object.keys(RANGES) as Range[]).map((value) => ({
  value,
  label: value,
}));

/** Raw rows are [ts, value]; aggregated ones [ts, avg, min, max]. */
export type Rows = number[][];

export interface Aligned {
  /** Milliseconds, ascending: what the charts share as their x axis. */
  times: number[];
  /** One per input, in order. A timestamp a series has no row for is a gap. */
  lines: { values: (number | null)[]; min?: (number | null)[]; max?: (number | null)[] }[];
}

/**
 * Several series on one x axis: the union of their timestamps. `ruler` adds the timestamps of
 * another series without drawing it, so what is missing from the drawn ones shows as a gap.
 */
export function alignSeries(series: Rows[], aggregated: boolean, ruler: Rows = []): Aligned {
  const stamps = new Set<number>();
  for (const rows of [...series, ruler]) for (const row of rows) stamps.add(row[0] ?? 0);
  const ts = [...stamps].sort((a, b) => a - b);
  const index = new Map(ts.map((v, i) => [v, i]));
  const blank = () => new Array<number | null>(ts.length).fill(null);
  return {
    times: ts.map((x) => x * 1000),
    lines: series.map((rows) => {
      const values = blank();
      const min = aggregated ? blank() : undefined;
      const max = aggregated ? blank() : undefined;
      for (const row of rows) {
        const i = index.get(row[0] ?? 0) ?? 0;
        values[i] = row[1] ?? null;
        if (min && max) {
          min[i] = row[2] ?? null;
          max[i] = row[3] ?? null;
        }
      }
      return { values, min, max };
    }),
  };
}

/** Share of the time something answered, 0–100, from its 1/0 series; null without data. */
export function uptimePct(rows: Rows): number | null {
  if (!rows.length) return null;
  return (100 * rows.reduce((sum, row) => sum + (row[1] ?? 0), 0)) / rows.length;
}

/** "99.95%", never rounded up to a 100 % it did not have. */
export function formatUptime(pct: number): string {
  if (pct >= 100) return '100%';
  return `${(Math.floor(pct * 100) / 100).toFixed(2)}%`;
}
