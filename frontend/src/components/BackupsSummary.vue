<script setup lang="ts">
import { AuCard, AuChip } from 'audhumla';
import { onMounted, onScopeDispose, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { RouterLink } from 'vue-router';

import { api } from '@/api/client';
import type { BackupRow } from '@/api/types';
import { useLiveStore } from '@/stores/live';
import { BACKUP_TONE, backupState, formatAt, formatNext } from '@/utils/backups';
import { formatBytes, formatDelta } from '@/utils/format';

/** The clusters' backups: the last good one, the next, and whether one is late.
 * Without a CronJob that takes backups there is nothing to show. */
const { t } = useI18n();
const live = useLiveStore();
const rows = ref<BackupRow[]>([]);
const failed = ref(false);
const now = ref(Math.floor(Date.now() / 1000));

async function load(): Promise<void> {
  try {
    rows.value = await api.backups();
    failed.value = false;
  } catch {
    failed.value = true;
  }
  now.value = Math.floor(Date.now() / 1000);
}
onMounted(load);
const clock = setInterval(() => (now.value = Math.floor(Date.now() / 1000)), 30_000);
onScopeDispose(() => clearInterval(clock));
// A run started or finished, a backup went late or recovered.
watch(() => [live.backupsVersion, live.k8sVersion], load);

const stateText = (row: BackupRow): string => {
  const state = backupState(row);
  return t(`storage.backups.${state === 'never' ? 'neverRan' : state}`);
};
const ago = (ts: number): string =>
  t('storage.backups.ago', { t: formatDelta(Math.max(0, now.value - ts)) });
const next = (row: BackupRow): string | null => {
  const delta = formatNext(row.next_ts, now.value);
  return delta && t('storage.backups.in', { t: delta });
};
const failure = (row: BackupRow): string | null =>
  row.last?.succeeded === false && row.last.ts !== null
    ? t('storage.backups.failedNote', { ago: ago(row.last.ts), reason: row.last.failure_reason ?? '—' })
    : null;
</script>

<template>
  <section v-if="rows.length || failed" class="backups">
    <h3 class="subtitle">{{ t('storage.backups.title') }}</h3>
    <p v-if="failed && !rows.length" class="error">{{ t('storage.backups.error') }}</p>
    <AuCard v-for="row in rows" :key="row.target">
      <header class="head">
        <h4 class="name">{{ row.name }}</h4>
        <AuChip size="sm" tone="neutral">{{ row.namespace }}</AuChip>
        <span class="spacer" />
        <AuChip size="sm" dot :tone="BACKUP_TONE[backupState(row)]">{{ stateText(row) }}</AuChip>
      </header>
      <dl class="facts">
        <div>
          <dt>{{ t('storage.backups.last') }}</dt>
          <dd v-if="row.last_success_ts" class="bf-metric">
            {{ ago(row.last_success_ts) }}
            <small>{{ formatAt(row.last_success_ts, row.timezone) }}</small>
          </dd>
          <dd v-else>{{ t('storage.backups.never') }}</dd>
        </div>
        <div v-if="row.last_success?.duration_s != null">
          <dt>{{ t('storage.backups.took') }}</dt>
          <dd class="bf-metric">{{ formatDelta(row.last_success.duration_s) }}</dd>
        </div>
        <div v-if="row.last_success?.size_bytes != null">
          <dt>{{ t('storage.backups.size') }}</dt>
          <dd class="bf-metric">{{ formatBytes(row.last_success.size_bytes) }}</dd>
        </div>
        <div v-if="row.next_ts && next(row)">
          <dt>{{ t('storage.backups.next') }}</dt>
          <dd class="bf-metric">
            {{ next(row) }}
            <small>{{ formatAt(row.next_ts, row.timezone) }}</small>
          </dd>
        </div>
      </dl>
      <p v-if="row.overdue && row.due_ts" class="note late">
        {{ t('storage.backups.overdueNote', { at: formatAt(row.due_ts, row.timezone) }) }}
      </p>
      <p v-if="failure(row)" class="note bad">{{ failure(row) }}</p>
      <RouterLink to="/jobs" class="more">{{ t('storage.backups.jobs') }}</RouterLink>
    </AuCard>
  </section>
</template>

<style scoped>
.backups {
  display: flex;
  flex-direction: column;
  gap: 0.6rem;
  margin-bottom: 1.4rem;
}
.subtitle {
  margin: 0;
  font-size: 0.72rem;
  font-weight: 650;
  text-transform: uppercase;
  letter-spacing: 0.12em;
  color: var(--bf-ink-muted);
}
.head {
  display: flex;
  align-items: center;
  gap: 0.6rem;
}
.name {
  margin: 0;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 1rem;
  font-weight: 650;
  color: var(--bf-ink-strong);
}
.spacer {
  flex: 1;
}
.facts {
  display: flex;
  flex-wrap: wrap;
  gap: 0.9rem 2.4rem;
  margin: 0.9rem 0 0;
}
.facts dt {
  font-size: 0.72rem;
  color: var(--bf-ink-muted);
}
.facts dt::first-letter,
.head :deep(.au-chip)::first-letter {
  text-transform: uppercase;
}
.facts dd {
  margin: 0.15rem 0 0;
  font-size: 0.95rem;
  color: var(--bf-ink-strong);
}
.facts small {
  display: block;
  font-size: 0.72rem;
  color: var(--bf-ink-muted);
}
.note,
.error {
  margin: 0.8rem 0 0;
  font-size: 0.8rem;
  overflow-wrap: anywhere;
}
.late {
  color: var(--bf-status-warn);
}
.bad,
.error {
  color: var(--bf-status-down);
}
.more {
  display: inline-block;
  margin-top: 0.8rem;
  font-size: 0.78rem;
  color: var(--bf-ink-secondary);
}
</style>
