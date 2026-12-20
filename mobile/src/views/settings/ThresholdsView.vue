<script setup lang="ts">
import { Gauge, Plus, Trash2 } from '@lucide/vue';
import {
  AuAlert,
  AuButton,
  AuCard,
  AuChip,
  AuEmptyState,
  AuField,
  AuIconButton,
  AuInput,
  AuNumberInput,
  AuSegmented,
  AuSelect,
  AuSkeleton,
  AuSwitch,
} from 'audhumla';
import { computed, onMounted, reactive, ref } from 'vue';
import { useI18n } from 'vue-i18n';

import type { Threshold, ThresholdMetric } from '../../api/extra';
import { hub } from '../../api/hub';
import { useWebT } from '../../lib/webI18n';

/** "This metric past this value for this long" raises an event that alert rules route. */
const { t } = useI18n();
const { tw } = useWebT();
const items = ref<Threshold[] | null>(null);
const error = ref('');
async function load() {
  try {
    items.value = await hub.thresholds();
  } catch {
    items.value ??= [];
  }
}
onMounted(load);

const METRICS: ThresholdMetric[] = ['fs.used_pct', 'load5_per_core', 'mem.used_pct', 'disk.temp_c'];
const UNIT: Record<ThresholdMetric, string> = {
  'fs.used_pct': '%',
  'mem.used_pct': '%',
  'disk.temp_c': ' °C',
  load5_per_core: '',
};
const key = (m: ThresholdMetric) => m.replace('.', '_');
const metricItems = computed(() =>
  METRICS.map((m) => ({ value: m, label: tw(`thresholds.metric.${key(m)}`) })),
);
const hasSubject = (m: ThresholdMetric) => m === 'fs.used_pct' || m === 'disk.temp_c';

const draft = reactive({
  name: '',
  metric: 'fs.used_pct' as ThresholdMetric,
  op: '>' as '>' | '<',
  value: 90,
  minutes: 5,
  subject: '',
  severity: 'warn' as 'warn' | 'fail',
});
const adding = ref(false);
async function write(fn: () => Promise<unknown>) {
  error.value = '';
  try {
    await fn();
  } catch {
    error.value = tw('thresholds.fail');
  }
  await load();
}
async function add() {
  if (!draft.name.trim() || !Number.isFinite(draft.value)) return;
  const body = {
    name: draft.name.trim(),
    metric: draft.metric,
    op: draft.op,
    value: draft.value,
    for_s: Math.max(0, Math.round(draft.minutes * 60)),
    subject: draft.subject.trim() || '*',
    severity: draft.severity,
  };
  await write(() => hub.createThreshold(body));
  draft.name = '';
  draft.subject = '';
  adding.value = false;
}
const toggle = (item: Threshold) =>
  write(() => hub.patchThreshold(item.id, { enabled: !item.enabled }));
const remove = (item: Threshold) => write(() => hub.deleteThreshold(item.id));
const forText = (s: number) => (s >= 60 ? `${Math.round(s / 60)} min` : `${s} s`);
</script>

<template>
  <div class="grid grid-cols-[minmax(0,1fr)] gap-3 p-4 pb-8">
    <p class="text-sm text-ink-muted">{{ tw('thresholds.hint') }}</p>
    <AuAlert v-if="error" tone="danger">{{ error }}</AuAlert>
    <template v-if="items === null"><AuSkeleton v-for="n in 2" :key="n" class="h-20" /></template>
    <AuEmptyState
      v-else-if="!items.length"
      :icon="Gauge"
      :title="tw('thresholds.empty')"
      class="py-12"
    />
    <AuCard
      v-for="item in items ?? []"
      :key="item.id"
      :class="item.enabled ? undefined : 'opacity-60'"
    >
      <div class="flex items-center gap-2">
        <span class="min-w-0 flex-1 truncate font-medium">{{ item.name }}</span>
        <AuSwitch
          :model-value="item.enabled"
          :aria-label="item.name"
          @update:model-value="toggle(item)"
        />
      </div>
      <p class="au-metric mt-1.5 text-sm">
        {{ tw(`thresholds.metric.${key(item.metric)}`) }} {{ item.op }} {{ item.value
        }}{{ UNIT[item.metric] }} · {{ forText(item.for_s) }}
      </p>
      <div class="mt-2 flex items-center gap-1.5">
        <AuChip size="sm" :tone="item.severity === 'fail' ? 'danger' : 'warning'">{{
          item.severity
        }}</AuChip>
        <AuChip v-if="item.subject && item.subject !== '*'" size="sm" class="au-metric">{{
          item.subject
        }}</AuChip>
        <span class="flex-1" />
        <AuIconButton
          :icon="Trash2"
          variant="ghost"
          :label="tw('thresholds.remove')"
          @click="remove(item)"
        />
      </div>
    </AuCard>

    <AuButton
      v-if="!adding"
      variant="ghost"
      :icon="Plus"
      class="justify-self-start"
      @click="adding = true"
      >{{ tw('thresholds.add') }}</AuButton
    >
    <AuCard v-else>
      <form class="grid grid-cols-[minmax(0,1fr)] gap-3" @submit.prevent="add">
        <AuField :label="tw('alerts.name')">
          <AuInput v-model="draft.name" :placeholder="tw('thresholds.namePlaceholder')" />
        </AuField>
        <AuField :label="tw('thresholds.metricLabel')">
          <AuSelect
            v-model="draft.metric"
            :label="tw('thresholds.metricLabel')"
            :items="metricItems"
          />
        </AuField>
        <div class="grid grid-cols-[auto_minmax(0,1fr)] items-end gap-2">
          <AuSegmented
            v-model="draft.op"
            :label="tw('thresholds.opLabel')"
            :items="[
              { value: '>', label: '>' },
              { value: '<', label: '<' },
            ]"
          />
          <AuNumberInput
            v-model="draft.value"
            :aria-label="tw('thresholds.valueLabel')"
            :max-fraction-digits="2"
            :suffix="UNIT[draft.metric]"
          />
        </div>
        <AuField :label="t('thresholds.minutes')">
          <AuNumberInput v-model="draft.minutes" :min="0" suffix=" min" />
        </AuField>
        <AuField
          v-if="hasSubject(draft.metric)"
          :label="tw(`thresholds.subject.${key(draft.metric)}`)"
        >
          <AuInput
            v-model="draft.subject"
            class="au-metric"
            autocapitalize="off"
            spellcheck="false"
          />
        </AuField>
        <AuSegmented
          v-model="draft.severity"
          block
          :label="tw('thresholds.severityLabel')"
          :items="[
            { value: 'warn', label: 'warn' },
            { value: 'fail', label: 'fail' },
          ]"
        />
        <div class="flex gap-2">
          <AuButton type="submit" :disabled="!draft.name.trim()">{{
            tw('thresholds.add')
          }}</AuButton>
          <AuButton variant="ghost" @click="adding = false">{{ t('common.cancel') }}</AuButton>
        </div>
      </form>
    </AuCard>
  </div>
</template>
