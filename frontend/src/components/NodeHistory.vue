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

import { api } from '@/api/client';
import { METRIC_TONE } from '@/tokens';
import { formatBps } from '@/utils/format';
import {
  alignSeries,
  formatUptime,
  RANGE_ITEMS,
  RANGES,
  uptimePct,
  type Range,
} from '@/utils/history';

/** The node's history, as the app draws it: latency when it is probed; cpu, memory, temperature, load and each interface when it reports. */
const props = defineProps<{ uuid: string; interfaces: string[] }>();

const { t } = useI18n();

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
    title: t('metric.latency'),
    unit: ' ms',
    series: [{ metric: 'check.latency_ms', label: t('metric.latency'), tone: METRIC_TONE.netRx }],
    ruler: 'check.up',
  },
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
/** Only what is checked from outside has one: agents report, they are not probed. */
const uptime = ref<number | null>(null);
const window_ = ref({ start: 0, end: 0 });

async function load(): Promise<void> {
  loading.value = true;
  try {
    const to = Math.floor(Date.now() / 1000);
    const from = to - RANGES[range.value];
    window_.value = { start: from * 1000, end: to * 1000 };
    const names = [...specs.value.flatMap((p) => p.series.map((s) => s.metric)), 'check.up'];
    const response = await api.metrics(props.uuid, names, from, to);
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
  <section class="history">
    <header class="head">
      <h2 class="title">{{ t('detail.history') }}</h2>
      <AuChip v-if="uptime !== null" size="sm" class="bf-metric uptime">{{
        t('metric.uptime', { pct: formatUptime(uptime) })
      }}</AuChip>
      <AuSegmented v-model="range" size="sm" :label="t('detail.range')" :items="RANGE_ITEMS" />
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
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 0.6rem 1rem;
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
.uptime {
  flex: none;
  margin-right: auto;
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
