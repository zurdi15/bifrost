import { defineStore } from 'pinia';
import { reactive } from 'vue';

/** Points kept per node and metric: an hour of 10 s samples, never more. */
export const RING_CAPACITY = 360;

/**
 * The web's live rings: what the sparklines draw. Every metrics.live frame appends; a node page
 * seeds its last hour from history so the line is there before the next frame.
 */
export const useMetrics = defineStore('metrics', () => {
  const rings = new Map<string, number[]>();
  const versions = reactive(new Map<string, number>());
  const key = (uuid: string, metric: string) => `${uuid}:${metric}`;
  const bump = (k: string) => versions.set(k, (versions.get(k) ?? 0) + 1);

  function ingest(uuid: string, samples: Record<string, number>) {
    for (const [metric, value] of Object.entries(samples)) {
      const k = key(uuid, metric);
      const ring = rings.get(k) ?? [];
      ring.push(value);
      if (ring.length > RING_CAPACITY) ring.splice(0, ring.length - RING_CAPACITY);
      rings.set(k, ring);
      bump(k);
    }
  }

  /** Rows are [ts, value] (raw) or [ts, avg, min, max] (aggregated). */
  function seed(uuid: string, metric: string, points: number[][]) {
    const k = key(uuid, metric);
    rings.set(
      k,
      points.slice(-RING_CAPACITY).map((row) => row[1] ?? 0),
    );
    bump(k);
  }

  function series(uuid: string, metric: string): number[] {
    versions.get(key(uuid, metric));
    return [...(rings.get(key(uuid, metric)) ?? [])];
  }

  function drop(uuid: string) {
    const prefix = `${uuid}:`;
    for (const k of [...rings.keys()]) if (k.startsWith(prefix)) rings.delete(k);
    for (const k of [...versions.keys()]) if (k.startsWith(prefix)) versions.delete(k);
  }

  return { ingest, seed, series, drop };
});
