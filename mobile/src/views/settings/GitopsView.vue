<script setup lang="ts">
import { AuAlert, AuCard, AuChip, AuPullToRefresh, AuSkeleton, type AuChipTone } from 'audhumla';
import { onMounted, ref, watch } from 'vue';

import { hub } from '../../api/hub';
import type { CloneRow, GitopsInfo } from '../../api/types';
import { useWebT } from '../../lib/webI18n';
import { useSnapshot } from '../../stores/snapshot';
import { formatDelta } from '../../utils/format';
import { shortSha } from '../../utils/gitops';

/** The hub's clone of the GitOps repo, and the compose clones on every host. */
const { tw } = useWebT();
const snapshot = useSnapshot();
const info = ref<GitopsInfo | null>(null);
const failed = ref(false);
const clones = ref<CloneRow[]>([]);
async function load() {
  try {
    info.value = await hub.gitops();
    failed.value = false;
  } catch {
    failed.value = true;
  }
  if (info.value?.configured)
    clones.value = [...(await hub.gitopsClones().catch(() => []))].sort(
      (a, b) => a.node_name.localeCompare(b.node_name) || a.project.localeCompare(b.project),
    );
}
onMounted(load);
watch(() => snapshot.versions.gitops, load);

function tone(row: CloneRow): AuChipTone {
  if (row.error) return 'danger';
  if (row.dirty) return 'danger';
  if ((row.behind ?? 0) > 0) return 'warning';
  return row.behind === 0 ? 'success' : 'neutral';
}
function text(row: CloneRow) {
  if (row.error) return row.error;
  if (row.dirty) return tw('gitops.dirty', { n: row.changes ?? 0 });
  if ((row.behind ?? 0) > 0) return tw('gitops.behindN', { n: row.behind });
  return row.behind === 0 ? tw('gitops.clean') : tw('compose.unknown');
}
const ago = (ts: number | null) =>
  ts ? tw('gitops.ago', { t: formatDelta(Math.floor(Date.now() / 1000) - ts) }) : '—';
</script>

<template>
  <AuPullToRefresh
    class="h-[calc(100dvh-var(--au-dock-height)-3.5rem-env(safe-area-inset-top))]"
    @refresh="load"
  >
    <div class="grid grid-cols-[minmax(0,1fr)] gap-3 p-4 pb-8">
      <AuSkeleton v-if="!info && !failed" class="h-32" />
      <AuAlert v-else-if="failed" tone="danger">{{ tw('gitops.unavailable') }}</AuAlert>
      <AuAlert v-else-if="info && !info.configured" tone="info">{{ tw('gitops.offHint') }}</AuAlert>
      <AuCard v-else-if="info">
        <div class="mb-3 flex items-center gap-2">
          <h2 class="flex-1 font-display text-base">{{ tw('gitops.title') }}</h2>
          <AuChip size="sm" :tone="info.error ? 'danger' : 'success'" dot>{{
            tw(info.error ? 'gitops.error' : 'gitops.ok')
          }}</AuChip>
        </div>
        <dl class="grid grid-cols-[minmax(0,1fr)] gap-2 text-sm">
          <div class="grid gap-0.5">
            <dt class="au-caption">{{ tw('gitops.repo') }}</dt>
            <dd class="au-metric break-all">{{ info.repo ?? '—' }}</dd>
          </div>
          <div class="grid grid-cols-3 gap-2">
            <div class="grid gap-0.5">
              <dt class="au-caption">{{ tw('gitops.branch') }}</dt>
              <dd class="au-metric">{{ info.branch ?? '—' }}</dd>
            </div>
            <div class="grid gap-0.5">
              <dt class="au-caption">{{ tw('gitops.head') }}</dt>
              <dd class="au-metric">{{ info.head ? shortSha(info.head) : '—' }}</dd>
            </div>
            <div class="grid gap-0.5">
              <dt class="au-caption">{{ tw('gitops.fetched') }}</dt>
              <dd class="au-metric">{{ ago(info.fetched_at) }}</dd>
            </div>
          </div>
          <div v-if="info.error" class="grid gap-0.5">
            <dt class="au-caption">{{ tw('gitops.lastError') }}</dt>
            <dd class="au-metric break-all text-danger">{{ info.error }}</dd>
          </div>
        </dl>
      </AuCard>
      <template v-if="info?.configured">
        <h2 class="font-display text-lg">{{ tw('gitops.clones') }}</h2>
        <p v-if="!clones.length" class="text-sm text-ink-muted">{{ tw('gitops.clonesEmpty') }}</p>
        <AuCard v-for="row in clones" :key="`${row.node_uuid}/${row.project}`" class="grid gap-1">
          <div class="flex items-center gap-2">
            <span class="min-w-0 flex-1 truncate"
              ><span class="text-ink-muted">{{ row.node_name }} /</span> {{ row.project }}</span
            >
            <AuChip size="sm" :tone="tone(row)">{{ text(row) }}</AuChip>
          </div>
          <span class="au-metric text-xs break-all text-ink-muted">
            {{ row.working_dir }}<template v-if="row.branch"> · {{ row.branch }}</template
            ><template v-if="row.head"> · {{ shortSha(row.head) }}</template> ·
            {{ ago(row.checked_at) }}
          </span>
        </AuCard>
      </template>
    </div>
  </AuPullToRefresh>
</template>
