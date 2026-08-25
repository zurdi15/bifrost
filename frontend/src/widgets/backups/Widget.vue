<script setup lang="ts">
import { computed, onMounted, onScopeDispose, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';

import type { BackupRow } from '@/api/types';
import BfChip from '@/lib/primitives/BfChip.vue';
import BfStatusDot from '@/lib/data/BfStatusDot.vue';
import BfSkeleton from '@/lib/structural/BfSkeleton.vue';
import { useLiveStore } from '@/stores/live';
import { backupRows, backupState, backupTone, formatAt, formatNext, type BackupState } from '@/utils/backups';
import { formatBytes, formatDelta } from '@/utils/format';

// One tile per backup CronJob (docs/control-plane.md, F15): the last run
// with its size and duration, the next scheduled one, and — the reason the
// widget exists — an unmistakable "overdue" when a backup went silent.
const props = defineProps<{ widgetId: number; config: Record<string, unknown> }>();

const { t } = useI18n();
const live = useLiveStore();
const rows = ref<BackupRow[] | null>(null);
const failed = ref(false);
const now = ref(Math.floor(Date.now() / 1000));

async function load(): Promise<void> {
  try {
    const response = await fetch(`/api/v1/widgets/${props.widgetId}/data`);
    if (!response.ok) throw new Error(String(response.status));
    rows.value = backupRows((await response.json()).data);
    failed.value = false;
  } catch {
    failed.value = true;
  }
}

onMounted(load);
const timer = setInterval(load, 5 * 60 * 1000);
const clock = setInterval(() => (now.value = Math.floor(Date.now() / 1000)), 30 * 1000);
onScopeDispose(() => {
  clearInterval(timer);
  clearInterval(clock);
});
// A run finished, a backup went overdue or recovered: refresh right away.
watch(() => live.backupsVersion, load);
watch(() => props.config, load, { deep: true });

const configured = computed(() => ((props.config.cronjobs as string[] | undefined) ?? []).length > 0);

const dotStatus: Record<BackupState, string> = {
  ok: 'online',
  failed: 'offline',
  overdue: 'degraded',
  suspended: 'disabled',
  never: 'unknown',
};

function lastText(row: BackupRow): string {
  if (!row.last || row.last.ts === null) return t('widgets.backupNever');
  const parts = [t('gitops.ago', { t: formatDelta(now.value - row.last.ts) })];
  if (row.last.duration_s !== null) parts.push(formatDelta(row.last.duration_s));
  if (row.last.size_bytes !== null) parts.push(formatBytes(row.last.size_bytes));
  return parts.join(' · ');
}
function nextText(row: BackupRow): string {
  if (row.suspended) return t('widgets.backupSuspended');
  const next = formatNext(row.next_ts, now.value);
  return next ? t('widgets.backupIn', { t: next }) : '—';
}
function nextTip(row: BackupRow): string | undefined {
  if (!row.next_ts) return undefined;
  const zone = row.timezone ? ` (${row.timezone})` : '';
  return `${formatAt(row.next_ts, row.timezone)}${zone}`;
}
</script>

<template>
  <div class="backups">
    <p v-if="failed" class="hint">{{ t('widgets.backupsError') }}</p>
    <p v-else-if="!configured" class="hint">{{ t('widgets.backupsEmpty') }}</p>
    <template v-else-if="rows">
      <p v-if="rows.length === 0" class="hint">{{ t('widgets.backupsNone') }}</p>
      <ul v-else class="tiles">
        <li
          v-for="row in rows"
          :key="row.target"
          class="tile"
          :class="[backupState(row), { overdue: backupState(row) === 'overdue' }]"
        >
          <div class="head">
            <BfStatusDot :status="dotStatus[backupState(row)]" :desync-id="row.target" :size="8" />
            <span class="name" :title="row.namespace">{{ row.name }}</span>
            <BfChip v-if="backupState(row) === 'overdue'" tone="warn" mono>{{ t('widgets.backupOverdue') }}</BfChip>
            <BfChip v-else-if="backupState(row) === 'failed'" tone="down" mono>{{ t('widgets.backupFailed') }}</BfChip>
            <BfChip v-else-if="row.suspended" tone="unknown" mono>{{ t('widgets.backupSuspended') }}</BfChip>
          </div>
          <dl class="facts">
            <dt>{{ t('widgets.backupLast') }}</dt>
            <dd class="bf-metric">{{ lastText(row) }}</dd>
            <dt>{{ t('widgets.backupNext') }}</dt>
            <dd class="bf-metric bf-tip-bl" :data-bf-tip="nextTip(row)">{{ nextText(row) }}</dd>
          </dl>
          <p v-if="row.schedule" class="schedule bf-metric">{{ row.schedule }}</p>
        </li>
      </ul>
    </template>
    <div v-else class="loading">
      <BfSkeleton width="100%" height="0.9rem" />
      <BfSkeleton width="70%" height="0.9rem" />
    </div>
  </div>
</template>

<style scoped>
.backups {
  min-height: 3rem;
  display: flex;
  flex-direction: column;
  justify-content: center;
}
.hint {
  margin: 0;
  font-size: 0.72rem;
  color: var(--bf-ink-muted);
}
.tiles {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(11rem, 1fr));
  gap: 0.6rem;
}
/* State is a stripe on the tile's edge, a dot and a chip — never the color
   of the stripe alone. */
.tile {
  display: flex;
  flex-direction: column;
  gap: 0.3rem;
  padding: 0.45rem 0.6rem;
  border-left: 2px solid var(--bf-line-strong);
  border-radius: var(--bf-radius-ctl);
  background: var(--bf-surface-sunken);
  min-width: 0;
}
.tile.ok {
  border-left-color: var(--bf-status-up);
}
.tile.overdue {
  border-left-color: var(--bf-status-warn);
  background: var(--bf-status-warn-tint);
}
.tile.failed {
  border-left-color: var(--bf-status-down);
}
.head {
  display: flex;
  align-items: center;
  gap: 0.4rem;
  min-width: 0;
}
.name {
  flex: 1;
  min-width: 0;
  font-size: 0.8rem;
  font-weight: 600;
  color: var(--bf-ink-strong);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.facts {
  display: grid;
  grid-template-columns: max-content minmax(0, 1fr);
  gap: 0.15rem 0.5rem;
  margin: 0;
}
.facts dt {
  font-size: 0.6rem;
  text-transform: uppercase;
  letter-spacing: 0.1em;
  color: var(--bf-ink-faint);
  padding-top: 0.1rem;
}
.facts dd {
  margin: 0;
  font-size: 0.72rem;
  color: var(--bf-ink);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.schedule {
  margin: 0;
  font-size: 0.62rem;
  color: var(--bf-ink-faint);
}
.loading {
  display: flex;
  flex-direction: column;
  gap: 0.4rem;
}
</style>
