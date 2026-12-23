<script setup lang="ts">
import {
  AuChip,
  AuDialog,
  AuSegmented,
  AuSkeleton,
  AuTimeSeries,
  type AuTimeSeriesSeries,
} from 'audhumla';
import { computed, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';

import { api } from '@/api/client';
import { METRIC_TONE } from '@/tokens';
import {
  alignSeries,
  formatUptime,
  RANGE_ITEMS,
  RANGES,
  uptimePct,
  type Range,
} from '@/utils/history';

/** How a routed service has answered the hub's probes: latency, with outages as gaps. */
const props = defineProps<{ host: string | null }>();
const emit = defineEmits<{ close: [] }>();

const { t } = useI18n();

const open = computed({
  get: () => props.host !== null,
  set: (value) => {
    if (!value) emit('close');
  },
});
// The dialog animates out after the host is gone: it keeps the last one's name.
const shown = ref('');
const range = ref<Range>('24h');
const loading = ref(false);
const uptime = ref<number | null>(null);
const chart = ref<{ times: number[]; series: AuTimeSeriesSeries[] } | null>(null);
const span = ref({ start: 0, end: 0 });

async function load(): Promise<void> {
  const host = props.host;
  if (!host) return;
  if (host !== shown.value) {
    shown.value = host;
    chart.value = null;
    uptime.value = null;
  }
  loading.value = true;
  const to = Math.floor(Date.now() / 1000);
  const from = to - RANGES[range.value];
  try {
    const { res, series } = await api.gatewayHistory(host, from, to);
    if (host !== props.host) return;
    const { times, lines } = alignSeries([series.latency_ms], res !== 'raw', series.up);
    span.value = { start: from * 1000, end: to * 1000 };
    uptime.value = uptimePct(series.up);
    chart.value =
      times.length > 1
        ? { times, series: [{ label: t('metric.latency'), tone: METRIC_TONE.netRx, ...lines[0]! }] }
        : null;
  } catch {
    chart.value = null;
    uptime.value = null;
  } finally {
    loading.value = false;
  }
}
watch([() => props.host, range], load, { immediate: true });
</script>

<template>
  <AuDialog v-model:open="open" :title="shown" :description="t('gateway.history')" size="lg">
    <div class="grid grid-cols-[minmax(0,1fr)] gap-4">
      <div class="flex flex-wrap items-center gap-3">
        <AuSegmented v-model="range" size="sm" :label="t('detail.range')" :items="RANGE_ITEMS" />
        <AuChip
          v-if="uptime !== null"
          size="sm"
          class="bf-metric"
          :tone="uptime >= 99 ? 'success' : 'warning'"
        >
          {{ t('metric.uptime', { pct: formatUptime(uptime) }) }}
        </AuChip>
      </div>
      <AuTimeSeries
        v-if="chart"
        :times="chart.times"
        :series="chart.series"
        :label="t('metric.latency')"
        unit=" ms"
        :min="0"
        :start="span.start"
        :end="span.end"
        plot-class="h-48"
      />
      <AuSkeleton v-else-if="loading" class="h-52" />
      <p v-else class="py-8 text-center text-sm text-ink-muted">{{ t('gateway.noHistory') }}</p>
    </div>
  </AuDialog>
</template>
