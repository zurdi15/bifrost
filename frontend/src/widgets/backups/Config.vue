<script setup lang="ts">
import { AuButton, AuCheckbox } from 'audhumla';
import { onMounted, reactive, ref } from 'vue';
import { useI18n } from 'vue-i18n';


// Which CronJobs are backups, and how often one is expected: the hub turns
// silence beyond that window into an `overdue` flag and an event.
interface CronJobRow {
  cluster_id: number;
  namespace: string;
  name: string;
  schedule: string | null;
}

const props = defineProps<{ config: Record<string, unknown> }>();
const emit = defineEmits<{ save: [config: Record<string, unknown>] }>();

const { t } = useI18n();
const draft = reactive({
  cronjobs: new Set<string>((props.config.cronjobs as string[] | undefined) ?? []),
  expect_every_h: Number(props.config.expect_every_h ?? 240),
});
const available = ref<CronJobRow[]>([]);
const failed = ref(false);

const targetOf = (row: CronJobRow): string =>
  `k8s:${row.cluster_id}:cronjob:${row.namespace}:${row.name}`;

onMounted(async () => {
  try {
    const response = await fetch('/api/v1/k8s/cronjobs');
    if (!response.ok) throw new Error(String(response.status));
    available.value = ((await response.json()) as CronJobRow[]).sort(
      (a, b) => a.namespace.localeCompare(b.namespace) || a.name.localeCompare(b.name),
    );
  } catch {
    failed.value = true;
  }
});

function toggle(target: string): void {
  if (draft.cronjobs.has(target)) draft.cronjobs.delete(target);
  else draft.cronjobs.add(target);
}

function save(): void {
  emit('save', {
    cronjobs: [...draft.cronjobs],
    expect_every_h: Math.max(1, Math.round(draft.expect_every_h || 240)),
  });
}
</script>

<template>
  <form class="config" @submit.prevent="save">
    <fieldset class="list">
      <legend class="field-label">{{ t('widgets.backupsCronjobs') }}</legend>
      <p v-if="failed" class="hint">{{ t('widgets.backupsError') }}</p>
      <p v-else-if="available.length === 0" class="hint">{{ t('jobs.noCronjobs') }}</p>
      <AuCheckbox
        v-for="row in available"
        :key="targetOf(row)"
        :model-value="draft.cronjobs.has(targetOf(row))"
        class="option"
        @update:model-value="toggle(targetOf(row))"
      >
        <span class="option-name">{{ row.namespace }}/{{ row.name }}</span>
        <span v-if="row.schedule" class="option-schedule bf-metric">{{ row.schedule }}</span>
      </AuCheckbox>
    </fieldset>
    <label class="field-label">
      {{ t('widgets.backupsExpect') }}
      <input v-model.number="draft.expect_every_h" type="number" min="1" step="1" class="field bf-metric" />
    </label>
    <AuButton type="submit" size="sm" variant="primary">{{ t('widgets.save') }}</AuButton>
  </form>
</template>

<style scoped>
.config {
  display: flex;
  align-items: flex-end;
  gap: 0.6rem;
  flex-wrap: wrap;
}
.list {
  width: 100%;
  margin: 0;
  padding: 0;
  border: 0;
  display: flex;
  flex-direction: column;
  gap: 0.25rem;
}
.field-label {
  display: flex;
  flex-direction: column;
  gap: 0.2rem;
  font-size: 0.62rem;
  text-transform: uppercase;
  letter-spacing: 0.08em;
  color: var(--bf-ink-muted);
}
.option {
  display: flex;
  align-items: center;
  gap: 0.45rem;
  font-size: 0.76rem;
  color: var(--bf-ink);
  cursor: pointer;
}
.option-name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.option-schedule {
  font-size: 0.66rem;
  color: var(--bf-ink-faint);
}
.hint {
  margin: 0;
  font-size: 0.72rem;
  color: var(--bf-ink-muted);
}
.field {
  font: inherit;
  font-size: 0.78rem;
  width: 5.5rem;
  padding: 0.28rem 0.5rem;
  background: var(--bf-surface-sunken);
  border: 1px solid var(--bf-line);
  border-radius: var(--bf-radius-ctl);
  color: var(--bf-ink);
}
.field:focus {
  border-color: var(--bf-brand);
  outline: none;
}
</style>
