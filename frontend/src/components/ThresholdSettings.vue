<script setup lang="ts">
import { WEB_TONE } from '@/tokens';
import { AuButton, AuChip } from 'audhumla';
import { onMounted, reactive, ref } from 'vue';
import { useI18n } from 'vue-i18n';

import { CSRF_HEADERS } from '@/api/client';
import { useControlStore } from '@/stores/control';

// Settings → Thresholds (docs/notifications.md, F21): "this metric past
// this value for this long" raises metric.threshold.breached, which alert
// rules route like any other event. Writes need a login once the hub has
// OIDC, as alert rules do.
const { t } = useI18n();
const control = useControlStore();

type Metric = 'fs.used_pct' | 'load5_per_core' | 'mem.used_pct' | 'disk.temp_c';
interface Threshold {
  id: number;
  name: string;
  metric: Metric;
  node: string;
  subject: string;
  op: '>' | '<';
  value: number;
  for_s: number;
  severity: 'warn' | 'fail';
  enabled: boolean;
}

const METRICS: Metric[] = ['fs.used_pct', 'load5_per_core', 'mem.used_pct', 'disk.temp_c'];
const UNIT: Record<Metric, string> = {
  'fs.used_pct': '%',
  'mem.used_pct': '%',
  'disk.temp_c': ' °C',
  load5_per_core: '',
};

/** i18n keys cannot hold dots: fs.used_pct → fs_used_pct. */
const key = (metric: Metric) => metric.replace('.', '_');

const items = ref<Threshold[]>([]);
const error = ref('');
const draft = reactive({
  name: '',
  metric: 'fs.used_pct' as Metric,
  op: '>' as '>' | '<',
  value: 90,
  minutes: 5,
  subject: '',
  severity: 'warn' as 'warn' | 'fail',
});

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  if (init?.method && !(await control.ensureIdentity())) throw new Error('login');
  const response = await fetch(`/api/v1${path}`, {
    ...init,
    headers: { 'Content-Type': 'application/json', ...CSRF_HEADERS },
  });
  if (response.status === 401 && control.mode === 'oidc') control.login();
  if (!response.ok) throw new Error(String(response.status));
  return response.status === 204 ? (undefined as T) : response.json();
}

async function load(): Promise<void> {
  try {
    items.value = await call<Threshold[]>('/thresholds');
  } catch {
    items.value = [];
  }
}
onMounted(load);

async function write(path: string, init: RequestInit): Promise<void> {
  error.value = '';
  try {
    await call(path, init);
  } catch (e) {
    if ((e as Error).message !== 'login') error.value = t('thresholds.fail');
  }
  await load();
}

function add(): Promise<void> | undefined {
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
  draft.name = '';
  draft.subject = '';
  return write('/thresholds', { method: 'POST', body: JSON.stringify(body) });
}

const toggle = (item: Threshold) =>
  write(`/thresholds/${item.id}`, {
    method: 'PATCH',
    body: JSON.stringify({ enabled: !item.enabled }),
  });
const remove = (item: Threshold) => write(`/thresholds/${item.id}`, { method: 'DELETE' });

const forText = (s: number) => (s >= 60 ? `${Math.round(s / 60)} min` : `${s} s`);
</script>

<template>
  <section class="thresholds">
    <header class="section-head">
      <h2 class="title">{{ t('thresholds.title') }}</h2>
      <span v-if="error" class="error bf-metric">{{ error }}</span>
    </header>
    <p class="hint">{{ t('thresholds.hint') }}</p>

    <ul v-if="items.length" class="rows">
      <li v-for="item in items" :key="item.id" class="row" :class="{ off: !item.enabled }">
        <span class="name">{{ item.name }}</span>
        <AuChip size="sm" tone="accent">{{ t(`thresholds.metric.${key(item.metric)}`) }}</AuChip>
        <span class="rule bf-metric">
          {{ item.op }} {{ item.value }}{{ UNIT[item.metric] }} · {{ forText(item.for_s) }}
        </span>
        <AuChip size="sm" class="bf-metric" v-if="item.subject !== '*'">{{ item.subject }}</AuChip>
        <AuChip size="sm" class="bf-metric" v-if="item.node !== '*'">{{ item.node.slice(0, 8) }}</AuChip>
        <AuChip size="sm" :tone="WEB_TONE[item.severity === 'fail' ? 'down' : 'warn']">{{ item.severity }}</AuChip>
        <span class="spacer" />
        <AuButton variant="secondary" size="sm" @click="toggle(item)">
          {{ item.enabled ? t('alerts.disable') : t('alerts.enable') }}
        </AuButton>
        <AuButton variant="secondary" size="sm" :aria-label="t('thresholds.remove')" @click="remove(item)">✕</AuButton>
      </li>
    </ul>
    <p v-else class="hint">{{ t('thresholds.empty') }}</p>

    <form class="form" @submit.prevent="add">
      <input
        v-model="draft.name"
        class="field"
        :placeholder="t('thresholds.namePlaceholder')"
        required
      />
      <select v-model="draft.metric" class="field" :aria-label="t('thresholds.metricLabel')">
        <option v-for="metric in METRICS" :key="metric" :value="metric">
          {{ t(`thresholds.metric.${key(metric)}`) }}
        </option>
      </select>
      <select v-model="draft.op" class="field op" :aria-label="t('thresholds.opLabel')">
        <option value=">">&gt;</option>
        <option value="<">&lt;</option>
      </select>
      <input
        v-model.number="draft.value"
        type="number"
        step="any"
        class="field num bf-metric"
        :aria-label="t('thresholds.valueLabel')"
      />
      <label class="for">
        <input
          v-model.number="draft.minutes"
          type="number"
          min="0"
          step="1"
          class="field num bf-metric"
        />
        min
      </label>
      <input
        v-if="draft.metric === 'fs.used_pct' || draft.metric === 'disk.temp_c'"
        v-model="draft.subject"
        class="field bf-metric"
        :placeholder="t(`thresholds.subject.${key(draft.metric)}`)"
      />
      <select v-model="draft.severity" class="field" :aria-label="t('thresholds.severityLabel')">
        <option value="warn">warn</option>
        <option value="fail">fail</option>
      </select>
      <AuButton type="submit" size="sm" variant="primary">{{ t('thresholds.add') }}</AuButton>
    </form>
  </section>
</template>

<style scoped>
.thresholds {
  margin-top: 1rem;
}
.section-head {
  display: flex;
  align-items: center;
  gap: 0.75rem;
  margin: 1rem 0 0.5rem;
}
.title {
  margin: 0;
  font-size: 0.85rem;
  font-weight: 650;
  text-transform: uppercase;
  letter-spacing: 0.14em;
  color: var(--bf-ink-secondary);
}
.error {
  font-size: 0.75rem;
  color: var(--bf-status-down);
}
.hint {
  margin: 0 0 0.6rem;
  font-size: 0.75rem;
  color: var(--bf-ink-muted);
}
.rows {
  list-style: none;
  margin: 0;
  padding: 0;
  border: 1px solid var(--bf-line);
  border-radius: var(--bf-radius-card);
  background: var(--bf-surface);
}
.row {
  display: flex;
  align-items: center;
  gap: 0.55rem;
  flex-wrap: wrap;
  padding: 0.5rem 0.8rem;
  border-bottom: 1px solid var(--bf-line);
}
.row:last-child {
  border-bottom: 0;
}
.row.off {
  opacity: 0.55;
}
.name {
  font-size: 0.85rem;
  font-weight: 600;
  color: var(--bf-ink-strong);
}
.rule {
  font-size: 0.75rem;
  color: var(--bf-ink);
}
.spacer {
  flex: 1;
}
/* "Add" lives at the bottom, aligned left. */
.form {
  display: flex;
  align-items: center;
  gap: 0.4rem;
  flex-wrap: wrap;
  margin-top: 0.6rem;
}
.field {
  font: inherit;
  font-size: 0.8rem;
  padding: 0.32rem 0.6rem;
  background: var(--bf-surface-sunken);
  border: 1px solid var(--bf-line);
  border-radius: var(--bf-radius-ctl);
  color: var(--bf-ink);
}
.field:focus {
  border-color: var(--bf-brand);
  outline: none;
}
.op {
  width: 3.4rem;
}
.num {
  width: 5rem;
}
.for {
  display: inline-flex;
  align-items: center;
  gap: 0.3rem;
  font-size: 0.75rem;
  color: var(--bf-ink-muted);
}
</style>
