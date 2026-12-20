<script setup lang="ts">
import { Clock, Pause, Play } from '@lucide/vue';
import {
  AuAlert,
  AuButton,
  AuCard,
  AuChip,
  AuEmptyState,
  AuPullToRefresh,
  AuSkeleton,
  AuStatusDot,
} from 'audhumla';
import { computed, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';

import type { CronJob, JobRun } from '../api/extra';
import { hub } from '../api/hub';
import type { K8sClusterInfo } from '../api/types';
import { useRunAction } from '../lib/runAction';
import { useWebT } from '../lib/webI18n';
import { useSnapshot } from '../stores/snapshot';
import { formatDelta } from '../utils/format';

/** The clusters' CronJobs: their last runs, run one now (ephemeral), suspend or resume (a commit). */
const { t } = useI18n();
const { tw } = useWebT();
const snapshot = useSnapshot();
const { run, busy } = useRunAction();

const clusters = ref<K8sClusterInfo[]>([]);
const cronjobs = ref<CronJob[]>([]);
const runs = ref(new Map<number, JobRun[]>());
const loaded = ref(false);
const error = ref('');
async function load() {
  try {
    [clusters.value, cronjobs.value] = await Promise.all([hub.k8sClusters(), hub.cronjobs()]);
    const pairs = await Promise.all(
      cronjobs.value.map(async (c): Promise<[number, JobRun[]]> => [
        c.id,
        await hub.cronjobRuns(c.id).catch(() => []),
      ]),
    );
    runs.value = new Map(pairs);
    error.value = '';
  } catch (e) {
    error.value = (e as Error).message;
  } finally {
    loaded.value = true;
  }
}
onMounted(load);
watch(() => snapshot.versions.k8s, load);
const ordered = computed(() => snapshot.applyOrder('jobs', cronjobs.value, (c) => String(c.id)));
const clusterName = (id: number) => clusters.value.find((c) => c.id === id)?.name ?? `#${id}`;

const targetOf = (c: CronJob) => `k8s:${c.cluster_id}:cronjob:${c.namespace}:${c.name}`;
function jobTone(c: CronJob) {
  if (c.suspended) return 'neutral' as const;
  if (c.last_result === 'failed') return 'danger' as const;
  if (c.last_result === 'ok') return 'success' as const;
  return 'info' as const;
}
function clusterTone(c: K8sClusterInfo) {
  if (!c.enabled) return 'neutral' as const;
  if (c.status === 'ok') return 'success' as const;
  if (c.status?.startsWith('error')) return 'danger' as const;
  return 'warning' as const;
}
function duration(seconds: number | null) {
  if (seconds === null) return '—';
  const m = Math.floor(seconds / 60);
  return m > 0 ? `${m}m ${seconds % 60}s` : `${seconds}s`;
}
const ago = (ts: number | null) => (ts ? formatDelta(Math.floor(Date.now() / 1000) - ts) : '—');

function runNow(c: CronJob) {
  void run({
    kind: 'k8s.cronjob.run',
    target: targetOf(c),
    label: tw('jobs.runLabel', { name: c.name }),
  });
}
function toggleSuspend(c: CronJob) {
  const suspended = !c.suspended;
  void run({
    kind: 'k8s.cronjob.suspend',
    target: targetOf(c),
    label: tw(suspended ? 'jobs.suspendLabel' : 'jobs.resumeLabel', { name: c.name }),
    params: { suspended },
    confirm: true,
    note: tw(suspended ? 'jobs.suspendConfirm' : 'jobs.resumeConfirm'),
  });
}
</script>

<template>
  <AuPullToRefresh
    class="h-[calc(100dvh-var(--au-dock-height)-3.5rem-env(safe-area-inset-top))]"
    @refresh="load"
  >
    <div class="grid grid-cols-[minmax(0,1fr)] gap-3 p-4 pb-8">
      <div v-if="clusters.length" class="flex flex-wrap gap-1.5">
        <AuChip v-for="c in clusters" :key="c.id" size="sm" :tone="clusterTone(c)" dot>
          {{ c.name }}<template v-if="!c.has_credentials"> · {{ tw('jobs.needsCreds') }}</template>
        </AuChip>
      </div>
      <AuAlert v-if="error" tone="danger">{{ error }}</AuAlert>
      <template v-if="!loaded"><AuSkeleton v-for="n in 3" :key="n" class="h-28" /></template>
      <AuEmptyState
        v-else-if="!clusters.length"
        :icon="Clock"
        :title="tw('jobs.noClusters')"
        class="py-16"
      />
      <AuEmptyState
        v-else-if="!cronjobs.length"
        :icon="Clock"
        :title="tw('jobs.noCronjobs')"
        class="py-16"
      />
      <AuCard v-for="c in ordered" :key="c.id">
        <div class="flex items-center gap-2">
          <AuStatusDot :tone="jobTone(c)" :label="c.last_result ?? ''" />
          <span class="min-w-0 flex-1 truncate font-medium">{{ c.name }}</span>
          <AuChip v-if="c.suspended" size="sm" tone="neutral">{{ t('jobs.suspended') }}</AuChip>
        </div>
        <p class="au-metric mt-1 text-xs text-ink-muted">
          {{ clusterName(c.cluster_id) }} · {{ c.namespace }} · {{ c.schedule ?? '—' }}
        </p>
        <p class="au-metric mt-0.5 text-xs text-ink-muted">
          {{ t('jobs.last', { ago: ago(c.last_run_ts), duration: duration(c.last_duration_s) }) }}
        </p>
        <div
          v-if="(runs.get(c.id) ?? []).length"
          class="mt-2 flex flex-wrap gap-1"
          :aria-label="t('jobs.runs')"
        >
          <AuStatusDot
            v-for="(r, i) in (runs.get(c.id) ?? []).slice(0, 20)"
            :key="i"
            size="sm"
            :tone="r.succeeded === null ? 'info' : r.succeeded ? 'success' : 'danger'"
            :label="`${r.job_name} · ${duration(r.duration_s)}${r.failure_reason ? ` · ${r.failure_reason}` : ''}`"
          />
        </div>
        <p v-else class="mt-2 text-xs text-ink-muted">{{ tw('jobs.noRuns') }}</p>
        <div class="mt-3 flex flex-wrap gap-2">
          <AuButton
            size="sm"
            variant="secondary"
            :icon="Play"
            :loading="busy(targetOf(c))"
            @click="runNow(c)"
            >{{ tw('jobs.runNow') }}</AuButton
          >
          <AuButton
            size="sm"
            variant="ghost"
            :icon="c.suspended ? Play : Pause"
            :disabled="busy(targetOf(c))"
            @click="toggleSuspend(c)"
          >
            {{ tw(c.suspended ? 'jobs.resume' : 'jobs.suspend') }}
          </AuButton>
        </div>
      </AuCard>
    </div>
  </AuPullToRefresh>
</template>
