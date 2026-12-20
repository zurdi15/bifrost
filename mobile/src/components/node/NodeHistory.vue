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

import { hub } from '../../api/hub';
import { useWebT } from '../../lib/webI18n';
import { formatBps } from '../../utils/format';

/** The node's history as the web draws it: cpu, memory, temperature, load and each interface. */
const props = defineProps<{ uuid: string; interfaces: string[] }>();
const { t } = useI18n();
const { tw } = useWebT();

const RANGES = { '1h': 3600, '6h': 6 * 3600, '24h': 24 * 3600, '7d': 7 * 86400 } as const;
type Range = keyof typeof RANGES;
const range = ref<Range>('24h');

interface Spec {
  title: string;
  unit?: string;
  max?: number;
  format?: (v: number) => string;
  series: { metric: string; label: string; tone: AuSeriesTone }[];
}
const specs = computed<Spec[]>(() => [
  {
    title: tw('metric.cpu'),
    unit: '%',
    max: 100,
    series: [{ metric: 'cpu.pct', label: 'cpu', tone: 'chart-1' }],
  },
  {
    title: tw('metric.mem'),
    unit: '%',
    max: 100,
    series: [{ metric: 'mem.pct', label: 'mem', tone: 'chart-2' }],
  },
  {
    title: tw('metric.temp'),
    unit: '°C',
    series: [{ metric: 'temp.cpu', label: 'temp', tone: 'chart-3' }],
  },
  { title: tw('metric.load'), series: [{ metric: 'cpu.load1', label: 'load1', tone: 'chart-1' }] },
  ...props.interfaces.map((iface) => ({
    title: `${tw('metric.net')} · ${iface}`,
    format: formatBps,
    series: [
      { metric: `net.${iface}.rx_bps`, label: 'rx', tone: 'chart-4' as const },
      { metric: `net.${iface}.tx_bps`, label: 'tx', tone: 'chart-5' as const },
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

async function load() {
  loading.value = true;
  try {
    const to = Math.floor(Date.now() / 1000);
    const from = to - RANGES[range.value];
    window_.value = { start: from * 1000, end: to * 1000 };
    const names = specs.value.flatMap((p) => p.series.map((s) => s.metric));
    const response = await hub.metrics(props.uuid, names, from, to);
    const aggregated = response.res !== 'raw';
    panels.value = specs.value
      .map((spec) => {
        // One x axis per panel: the union of its series' timestamps.
        const stamps = new Set<number>();
        for (const s of spec.series)
          for (const row of response.series[s.metric] ?? []) stamps.add(row[0] ?? 0);
        const ts = [...stamps].sort((a, b) => a - b);
        const index = new Map(ts.map((v, i) => [v, i]));
        const series = spec.series.map((s) => {
          const values = new Array<number | null>(ts.length).fill(null);
          const min = aggregated ? new Array<number | null>(ts.length).fill(null) : undefined;
          const max = aggregated ? new Array<number | null>(ts.length).fill(null) : undefined;
          for (const row of response.series[s.metric] ?? []) {
            const i = index.get(row[0] ?? 0) ?? 0;
            values[i] = row[1] ?? null;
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
  <section class="grid grid-cols-[minmax(0,1fr)] gap-3">
    <div class="flex items-center gap-3">
      <h2 class="flex-1 font-display text-lg">{{ tw('detail.history') }}</h2>
      <AuSegmented
        v-model="range"
        size="sm"
        :label="t('nodes.range')"
        :items="Object.keys(RANGES).map((value) => ({ value: value as Range, label: value }))"
      />
    </div>
    <template v-if="loading && !panels.length">
      <AuSkeleton v-for="n in 3" :key="n" class="h-44" />
    </template>
    <p v-else-if="!panels.length" class="text-sm text-ink-muted">{{ tw('detail.noHistory') }}</p>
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
        plot-class="h-36"
      />
    </AuCard>
  </section>
</template>
