<script setup lang="ts">
import { WEB_TONE } from '@/tokens';
import { AuCard, AuChip } from 'audhumla';
import { onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';

import { api } from '@/api/client';
import type { CloneRow, GitopsInfo } from '@/api/types';
import { useLiveStore } from '@/stores/live';
import { formatDelta } from '@/utils/format';
import { shortSha } from '@/utils/gitops';

// The hub's clone of the GitOps repo (docs/control-plane.md, F10): whether
// one is configured at all, where it stands, and the last fetch error.
const { t } = useI18n();
const live = useLiveStore();

const info = ref<GitopsInfo | null>(null);
const failed = ref(false);
// The host clones the hub polls (F13): who is behind, who has hand edits.
const clones = ref<CloneRow[]>([]);

async function load(): Promise<void> {
  try {
    info.value = await api.gitops();
    failed.value = false;
  } catch {
    failed.value = true;
  }
  if (info.value?.configured) {
    try {
      clones.value = [...(await api.gitopsClones())].sort(
        (a, b) => a.node_name.localeCompare(b.node_name) || a.project.localeCompare(b.project),
      );
    } catch {
      clones.value = [];
    }
  }
}

type CloneTone = 'up' | 'warn' | 'degraded' | 'down' | 'unknown';
function cloneTone(row: CloneRow): CloneTone {
  if (row.error) return 'down';
  if (row.dirty) return 'degraded';
  if ((row.behind ?? 0) > 0) return 'warn';
  if (row.behind === 0) return 'up';
  return 'unknown';
}
function cloneText(row: CloneRow): string {
  if (row.error) return row.error;
  if (row.dirty) return t('gitops.dirty', { n: row.changes ?? 0 });
  if ((row.behind ?? 0) > 0) return t('gitops.behindN', { n: row.behind });
  if (row.behind === 0) return t('gitops.clean');
  return t('compose.unknown');
}
onMounted(load);
watch(() => live.gitopsVersion, load);

function ago(ts: number | null): string {
  if (!ts) return '—';
  return t('gitops.ago', { t: formatDelta(Math.floor(Date.now() / 1000) - ts) });
}
</script>

<template>
  <AuCard class="gitops">
    <header class="head">
      <h3 class="title">{{ t('gitops.title') }}</h3>
      <AuChip size="sm" v-if="failed" tone="neutral">{{ t('gitops.unavailable') }}</AuChip>
      <AuChip size="sm" v-else-if="!info" tone="neutral">…</AuChip>
      <AuChip size="sm" v-else-if="!info.configured" tone="neutral">{{ t('gitops.off') }}</AuChip>
      <AuChip size="sm" v-else-if="info.error" tone="warning">{{ t('gitops.error') }}</AuChip>
      <AuChip size="sm" v-else tone="success">{{ t('gitops.ok') }}</AuChip>
    </header>
    <p v-if="info && !info.configured" class="hint">{{ t('gitops.offHint') }}</p>
    <dl v-else-if="info" class="dl">
      <dt>{{ t('gitops.repo') }}</dt>
      <dd class="bf-metric">{{ info.repo ?? '—' }}</dd>
      <dt>{{ t('gitops.branch') }}</dt>
      <dd class="bf-metric">{{ info.branch ?? '—' }}</dd>
      <dt>{{ t('gitops.head') }}</dt>
      <dd class="bf-metric">{{ shortSha(info.head) }}</dd>
      <dt>{{ t('gitops.fetched') }}</dt>
      <dd class="bf-metric">{{ ago(info.fetched_at) }}</dd>
      <template v-if="info.error">
        <dt>{{ t('gitops.lastError') }}</dt>
        <dd class="error bf-metric">{{ info.error }}</dd>
      </template>
    </dl>
    <template v-if="info?.configured">
      <h4 class="sub-title">{{ t('gitops.clones') }}</h4>
      <p v-if="clones.length === 0" class="hint">{{ t('gitops.clonesEmpty') }}</p>
      <div v-else class="table-wrap">
        <table class="clones">
          <thead>
            <tr>
              <th>{{ t('gitops.node') }}</th>
              <th>{{ t('gitops.project') }}</th>
              <th>{{ t('gitops.branch') }}</th>
              <th>{{ t('gitops.head') }}</th>
              <th>{{ t('gitops.state') }}</th>
              <th>{{ t('gitops.checked') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in clones" :key="`${row.node_uuid}:${row.working_dir}`">
              <td>{{ row.node_name }}</td>
              <td class="bf-metric" :title="row.working_dir">{{ row.project }}</td>
              <td class="bf-metric">{{ row.branch ?? '—' }}</td>
              <td class="bf-metric">{{ shortSha(row.head) }}</td>
              <td><AuChip size="sm" class="bf-metric" :tone="WEB_TONE[cloneTone(row)]">{{ cloneText(row) }}</AuChip></td>
              <td class="bf-metric muted">{{ ago(row.checked_at) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>
  </AuCard>
</template>

<style scoped>
.gitops {
  display: flex;
  flex-direction: column;
  gap: 0.6rem;
}
.head {
  display: flex;
  align-items: center;
  gap: 0.6rem;
}
.title {
  margin: 0;
  font-size: 0.72rem;
  font-weight: 650;
  text-transform: uppercase;
  letter-spacing: 0.14em;
  color: var(--bf-ink-secondary);
}
.hint {
  margin: 0;
  font-size: 0.78rem;
  line-height: 1.4;
  color: var(--bf-ink-muted);
}
.dl {
  display: grid;
  grid-template-columns: max-content minmax(0, 1fr);
  gap: 0.3rem 1rem;
  margin: 0;
}
.dl dt {
  font-size: 0.66rem;
  text-transform: uppercase;
  letter-spacing: 0.1em;
  color: var(--bf-ink-muted);
  padding-top: 0.12rem;
}
.dl dd {
  margin: 0;
  font-size: 0.8rem;
  color: var(--bf-ink);
  overflow-wrap: anywhere;
}
.error {
  color: var(--bf-status-degraded);
}
.sub-title {
  margin: 0.4rem 0 0;
  font-size: 0.66rem;
  font-weight: 650;
  text-transform: uppercase;
  letter-spacing: 0.12em;
  color: var(--bf-ink-muted);
}
.table-wrap {
  overflow-x: auto;
}
.clones {
  width: 100%;
  border-collapse: collapse;
  font-size: 0.76rem;
}
.clones th {
  text-align: left;
  font-size: 0.62rem;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.1em;
  color: var(--bf-ink-faint);
  padding: 0.25rem 0.5rem 0.25rem 0;
  border-bottom: 1px solid var(--bf-line);
  white-space: nowrap;
}
.clones td {
  padding: 0.35rem 0.5rem 0.35rem 0;
  border-bottom: 1px solid var(--bf-line);
  color: var(--bf-ink);
  vertical-align: middle;
  white-space: nowrap;
}
.clones tr:last-child td {
  border-bottom: 0;
}
.muted {
  color: var(--bf-ink-muted);
}
</style>
