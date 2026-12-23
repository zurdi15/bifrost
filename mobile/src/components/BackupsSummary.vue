<script setup lang="ts">
import { AuAlert, AuCard, AuChip } from 'audhumla';
import { onMounted, onScopeDispose, ref, watch } from 'vue';
import { RouterLink } from 'vue-router';

import { hub } from '../api/hub';
import type { BackupRow } from '../api/types';
import { locale } from '../i18n';
import { bytes } from '../lib/format';
import { useWebT } from '../lib/webI18n';
import { useSnapshot } from '../stores/snapshot';
import { BACKUP_TONE, backupState, formatAt, formatNext } from '../utils/backups';
import { formatDelta } from '../utils/format';

/** The clusters' backups: the last good one, the next, and whether one is late.
 * Without a CronJob that takes backups there is nothing to show. */
const { tw } = useWebT();
const snapshot = useSnapshot();
const rows = ref<BackupRow[]>([]);
const failed = ref(false);
const now = ref(Math.floor(Date.now() / 1000));

async function load(): Promise<void> {
  try {
    rows.value = await hub.backups();
    failed.value = false;
  } catch {
    failed.value = true;
  }
  now.value = Math.floor(Date.now() / 1000);
}
defineExpose({ load });
onMounted(load);
const clock = setInterval(() => (now.value = Math.floor(Date.now() / 1000)), 30_000);
onScopeDispose(() => clearInterval(clock));
// A run started or finished, a backup went late or recovered.
watch(() => [snapshot.versions.backups, snapshot.versions.k8s], load);

const stateText = (row: BackupRow): string => {
  const state = backupState(row);
  return tw(`storage.backups.${state === 'never' ? 'neverRan' : state}`);
};
const ago = (ts: number): string =>
  tw('storage.backups.ago', { t: formatDelta(Math.max(0, now.value - ts)) });
const next = (row: BackupRow): string | null => {
  const delta = formatNext(row.next_ts, now.value);
  return delta && tw('storage.backups.in', { t: delta });
};
const failure = (row: BackupRow): string | null =>
  row.last?.succeeded === false && row.last.ts !== null
    ? tw('storage.backups.failedNote', {
        ago: ago(row.last.ts).toLowerCase(),
        reason: row.last.failure_reason ?? '—',
      })
    : null;
</script>

<template>
  <section v-if="rows.length || failed" class="grid grid-cols-[minmax(0,1fr)] gap-2">
    <h2 class="font-display text-lg">{{ tw('storage.backups.title') }}</h2>
    <AuAlert v-if="failed && !rows.length" tone="danger">{{ tw('storage.backups.error') }}</AuAlert>
    <AuCard v-for="row in rows" :key="row.target">
      <div class="flex items-center gap-2">
        <span class="min-w-0 flex-1 truncate font-medium">{{ row.name }}</span>
        <AuChip size="sm" dot :tone="BACKUP_TONE[backupState(row)]">{{ stateText(row) }}</AuChip>
      </div>
      <dl class="mt-3 grid grid-cols-2 gap-x-4 gap-y-3 text-sm">
        <div>
          <dt class="text-xs text-ink-muted">{{ tw('storage.backups.last') }}</dt>
          <dd v-if="row.last_success_ts" class="au-metric">
            {{ ago(row.last_success_ts) }}
            <span class="block text-xs text-ink-muted">{{
              formatAt(row.last_success_ts, row.timezone)
            }}</span>
          </dd>
          <dd v-else>{{ tw('storage.backups.never') }}</dd>
        </div>
        <div v-if="row.next_ts && next(row)">
          <dt class="text-xs text-ink-muted">{{ tw('storage.backups.next') }}</dt>
          <dd class="au-metric">
            {{ next(row) }}
            <span class="block text-xs text-ink-muted">{{
              formatAt(row.next_ts, row.timezone)
            }}</span>
          </dd>
        </div>
        <div v-if="row.last_success?.duration_s != null">
          <dt class="text-xs text-ink-muted">{{ tw('storage.backups.took') }}</dt>
          <dd class="au-metric">{{ formatDelta(row.last_success.duration_s) }}</dd>
        </div>
        <div v-if="row.last_success?.size_bytes != null">
          <dt class="text-xs text-ink-muted">{{ tw('storage.backups.size') }}</dt>
          <dd class="au-metric">{{ bytes(row.last_success.size_bytes, locale) }}</dd>
        </div>
      </dl>
      <AuAlert v-if="row.overdue && row.due_ts" tone="warning" class="mt-3">
        {{ tw('storage.backups.overdueNote', { at: formatAt(row.due_ts, row.timezone) }) }}
      </AuAlert>
      <AuAlert v-if="failure(row)" tone="danger" class="mt-3">{{ failure(row) }}</AuAlert>
      <RouterLink to="/jobs" class="mt-3 inline-block text-sm text-accent">{{
        tw('storage.backups.jobs')
      }}</RouterLink>
    </AuCard>
  </section>
</template>
