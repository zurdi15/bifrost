<script setup lang="ts">
import {
  AuCard,
  AuSegmented,
  AuSkeleton,
  AuTimeSeries,
  type AuSeriesTone,
  type AuTimeSeriesSeries,
} from 'audhumla';
import { computed, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';

import { api } from '@/api/client';
import { METRIC_TONE } from '@/tokens';
import { formatBps } from '@/utils/format';

/** The node's history, as the app draws it: cpu, memory, temperature, load and each interface. */
const props = defineProps<{ uuid: string; interfaces: string[] }>();

const { t } = useI18n();

const RANGES = { '1h': 3600, '6h': 6 * 3600, '24h': 24 * 3600, '7d': 7 * 86400 } as const;
type Range = keyof typeof RANGES;
const range = ref<Range>('24h');
const rangeItems = (Object.keys(RANGES) as Range[]).map((value) => ({ value, label: value }));

interface Spec {
  title: string;
  unit?: string;
  max?: number;
  format?: (v: number) => string;
  series: { metric: string; label: string; tone: AuSeriesTone }[];
}

const specs = computed<Spec[]>(() => [
  {
    title: t('metric.cpu'),
    unit: '%',
    max: 100,
    series: [{ metric: 'cpu.pct', label: 'cpu', tone: METRIC_TONE.cpu }],
  },
  {
    title: t('metric.mem'),
    unit: '%',
    max: 100,
    series: [{ metric: 'mem.pct', label: 'mem', tone: METRIC_TONE.mem }],
  },
  {
    title: t('metric.temp'),
    unit: '°C',
    series: [{ metric: 'temp.cpu', label: 'temp', tone: METRIC_TONE.temp }],
  },
  { title: t('metric.load'), series: [{ metric: 'cpu.load1', label: 'load1', tone: METRIC_TONE.cpu }] },
  ...props.interfaces.map((iface) => ({
    title: `${t('metric.net')} · ${iface}`,
    format: formatBps,
    series: [
      { metric: `net.${iface}.rx_bps`, label: 'rx', tone: METRIC_TONE.netRx },
      { metric: `net.${iface}.tx_bps`, label: 'tx', tone: METRIC_TONE.netTx },
    ],
  })),
]);

interface Panel {
  spec: Spec;
  times: number[];
  series: AuTimeSeriesSeries[];
}

const panels = ref<Panel[]>([]);
const loading = ref(false);
const window_ = ref({ start: 0, end: 0 });

async function load(): Promise<void> {
  loading.value = true;
  try {
    const to = Math.floor(Date.now() / 1000);
    const from = to - RANGES[range.value];
    window_.value = { start: from * 1000, end: to * 1000 };
    const names = specs.value.flatMap((p) => p.series.map((s) => s.metric));
    const response = await api.metrics(props.uuid, names, from, to);
    const aggregated = response.res !== 'raw';
    panels.value = specs.value
      .map((spec) => {
        // One x axis per panel: the union of its series' timestamps.
        const stamps = new Set<number>();
        for (const s of spec.series)
          for (const row of response.series[s.metric] ?? []) stamps.add(row[0]);
        const ts = [...stamps].sort((a, b) => a - b);
        const index = new Map(ts.map((v, i) => [v, i]));
        const series = spec.series.map((s) => {
          const values = new Array<number | null>(ts.length).fill(null);
          const min = aggregated ? new Array<number | null>(ts.length).fill(null) : undefined;
          const max = aggregated ? new Array<number | null>(ts.length).fill(null) : undefined;
          for (const row of response.series[s.metric] ?? []) {
            const i = index.get(row[0]) ?? 0;
            values[i] = row[1];
            if (min && max) {
              min[i] = row[2] ?? null;
              max[i] = row[3] ?? null;
            }
          }
          return { label: s.label, tone: s.tone, values, min, max };
        });
        return { spec, times: ts.map((x) => x * 1000), series };
      })
      .filter((panel) => panel.times.length > 1);
  } catch {
    panels.value = [];
  } finally {
    loading.value = false;
  }
}

watch([range, () => props.interfaces.join(',')], load, { immediate: true });
</script>

<template>
  <section class="history">
    <header class="head">
      <h2 class="title">{{ t('detail.history') }}</h2>
      <AuSegmented v-model="range" size="sm" :label="t('detail.range')" :items="rangeItems" />
    </header>

    <div class="grid" :class="{ dimmed: loading && panels.length }">
      <template v-if="loading && !panels.length">
        <AuSkeleton v-for="n in 3" :key="n" class="h-44" />
      </template>
      <p v-else-if="!panels.length" class="empty">{{ t('detail.noHistory') }}</p>
      <AuCard v-for="panel in panels" :key="panel.spec.title">
        <AuTimeSeries
          :times="panel.times"
          :series="panel.series"
          :label="panel.spec.title"
          :unit="panel.spec.unit"
          :format="panel.spec.format"
          :min="0"
          :max="panel.spec.max"
          :start="window_.start"
          :end="window_.end"
          plot-class="h-40"
        />
      </AuCard>
    </div>
  </section>
</template>

<style scoped>
.history {
  margin-top: 2rem;
}
.head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 1rem;
  margin-bottom: 1rem;
}
.title {
  margin: 0;
  font-size: 0.85rem;
  font-weight: 650;
  text-transform: uppercase;
  letter-spacing: 0.14em;
  color: var(--bf-ink-secondary);
}
.grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(340px, 100%), 1fr));
  gap: 1rem;
  transition: opacity var(--bf-dur-150);
}
.grid.dimmed {
  opacity: 0.6;
}
.empty {
  color: var(--bf-ink-muted);
  font-size: 0.85rem;
}
</style>
