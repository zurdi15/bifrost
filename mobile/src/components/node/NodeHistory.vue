<script setup lang="ts">
import {
  AuCard,
  AuChip,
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
import {
  alignSeries,
  formatUptime,
  RANGE_ITEMS,
  RANGES,
  uptimePct,
  type Range,
} from '../../utils/history';

/** The node's history as the web draws it: latency when it is probed; cpu, memory, temperature, load and each interface when it reports. */
const props = defineProps<{ uuid: string; interfaces: string[] }>();
const { t } = useI18n();
const { tw } = useWebT();

const range = ref<Range>('24h');

interface Spec {
  title: string;
  unit?: string;
  max?: number;
  format?: (v: number) => string;
  series: { metric: string; label: string; tone: AuSeriesTone }[];
  /** A series that marks when there should have been a value: an outage is a gap. */
  ruler?: string;
}
const specs = computed<Spec[]>(() => [
  {
    title: tw('metric.latency'),
    unit: ' ms',
    series: [{ metric: 'check.latency_ms', label: tw('metric.latency'), tone: 'chart-4' }],
    ruler: 'check.up',
  },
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
/** Only what is checked from outside has one: agents report, they are not probed. */
const uptime = ref<number | null>(null);
const window_ = ref({ start: 0, end: 0 });

async function load() {
  loading.value = true;
  try {
    const to = Math.floor(Date.now() / 1000);
    const from = to - RANGES[range.value];
    window_.value = { start: from * 1000, end: to * 1000 };
    const names = [...specs.value.flatMap((p) => p.series.map((s) => s.metric)), 'check.up'];
    const response = await hub.metrics(props.uuid, names, from, to);
    const aggregated = response.res !== 'raw';
    uptime.value = uptimePct(response.series['check.up'] ?? []);
    panels.value = specs.value
      .map((spec) => {
        const { times, lines } = alignSeries(
          spec.series.map((x) => response.series[x.metric] ?? []),
          aggregated,
          spec.ruler ? response.series[spec.ruler] : undefined,
        );
        const series = spec.series.map((x, i) => ({
          label: x.label,
          tone: x.tone,
          ...lines[i]!,
        }));
        return { spec, times, series };
      })
      .filter(
        (panel) =>
          panel.times.length > 1 && panel.series.some((x) => x.values.some((v) => v !== null)),
      );
  } catch {
    panels.value = [];
    uptime.value = null;
  } finally {
    loading.value = false;
  }
}
watch([range, () => props.interfaces.join(',')], load, { immediate: true });
</script>

<template>
  <section class="grid grid-cols-[minmax(0,1fr)] gap-3">
    <div class="flex flex-wrap items-center gap-x-3 gap-y-2">
      <h2 class="flex-1 font-display text-lg">{{ tw('detail.history') }}</h2>
      <AuChip v-if="uptime !== null" size="sm" class="au-metric shrink-0">{{
        tw('metric.uptime', { pct: formatUptime(uptime) })
      }}</AuChip>
      <AuSegmented
        v-model="range"
        size="sm"
        :label="t('nodes.range')"
        :items="RANGE_ITEMS"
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
