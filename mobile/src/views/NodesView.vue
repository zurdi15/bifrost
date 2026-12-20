<script setup lang="ts">
import { Plus, Server } from '@lucide/vue';
import {
  AuButton,
  AuChip,
  AuEmptyState,
  AuListRow,
  AuPullToRefresh,
  AuSkeleton,
  AuSparkline,
  AuStatusDot,
} from 'audhumla';
import { computed, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRouter } from 'vue-router';

import type { NodeInfo } from '../api/types';
import EndpointSheet from '../components/node/EndpointSheet.vue';
import OfflineNote from '../components/OfflineNote.vue';
import { locale } from '../i18n';
import { pct } from '../lib/format';
import { useWebT } from '../lib/webI18n';
import { useMetrics } from '../stores/metrics';
import { useSnapshot } from '../stores/snapshot';

const { t } = useI18n();
const { tw } = useWebT();
const snapshot = useSnapshot();
const metrics = useMetrics();
const router = useRouter();
const adding = ref(false);

const agents = computed(() => snapshot.nodes.filter((n) => n.kind !== 'endpoint'));
const endpoints = computed(() =>
  snapshot.applyOrder(
    'endpoints',
    snapshot.nodes.filter((n) => n.kind === 'endpoint'),
    (n) => n.uuid,
  ),
);
const STATUS_TONE: Record<string, 'success' | 'danger' | 'warning' | 'neutral'> = {
  online: 'success',
  offline: 'danger',
  degraded: 'warning',
  pending: 'warning',
};
const statusLabel = (node: NodeInfo) => t(`nodes.statuses.${node.status}`, node.status);
const temp = (node: NodeInfo) => node.live?.samples['temp.cpu'];
function checkText(node: NodeInfo) {
  return (node.checks ?? [])
    .map(
      (c) =>
        `${c.kind} ${c.target}${c.last_latency_ms !== null ? ` · ${Math.round(c.last_latency_ms)} ms` : ''}`,
    )
    .join(' · ');
}
</script>

<template>
  <AuPullToRefresh
    class="h-[calc(100dvh-var(--au-dock-height)-3.5rem-env(safe-area-inset-top))]"
    @refresh="snapshot.load"
  >
    <div class="grid grid-cols-[minmax(0,1fr)] gap-2 p-4">
      <OfflineNote v-if="snapshot.offline" :fetched-at="snapshot.fetchedAt" />
      <template v-if="snapshot.loading && !snapshot.snapshot">
        <AuSkeleton v-for="n in 4" :key="n" class="h-20" />
      </template>
      <AuEmptyState
        v-else-if="!snapshot.nodes.length"
        :icon="Server"
        :title="t('nodes.empty')"
        :description="t('nodes.emptyHint')"
        class="py-16"
      />
      <template v-else>
        <AuListRow
          v-for="node in agents"
          :key="node.uuid"
          :label="node.name"
          :sublabel="statusLabel(node)"
          chevron
          @click="router.push(`/nodes/${node.uuid}`)"
        >
          <template #leading>
            <AuStatusDot :tone="STATUS_TONE[node.status] ?? 'neutral'" :label="statusLabel(node)" />
          </template>
          <template v-if="node.live" #trailing>
            <span class="grid w-28 gap-1">
              <AuSparkline
                :values="metrics.series(node.uuid, 'cpu.pct')"
                :min="0"
                :max="100"
                class="h-5 w-full"
              />
              <span class="au-metric flex justify-between gap-2 text-xs text-ink-muted">
                <span>{{ pct(node.live.samples['cpu.pct'], locale) }}</span>
                <span>{{ pct(node.live.samples['mem.pct'], locale) }}</span>
                <span v-if="temp(node) !== undefined">{{ Math.round(temp(node) ?? 0) }}°</span>
              </span>
            </span>
          </template>
          <template v-else-if="node.status === 'pending'" #trailing>
            <AuChip size="sm" tone="warning">{{ statusLabel(node) }}</AuChip>
          </template>
        </AuListRow>

        <h2 v-if="endpoints.length" class="au-caption mt-4">{{ tw('nodes.endpoints') }}</h2>
        <AuListRow
          v-for="node in endpoints"
          :key="node.uuid"
          :label="node.name"
          :sublabel="checkText(node) || statusLabel(node)"
          chevron
          @click="router.push(`/nodes/${node.uuid}`)"
        >
          <template #leading>
            <AuStatusDot :tone="STATUS_TONE[node.status] ?? 'neutral'" :label="statusLabel(node)" />
          </template>
        </AuListRow>
      </template>
      <AuButton variant="ghost" :icon="Plus" class="mt-2 justify-self-start" @click="adding = true">
        {{ t('nodes.addEndpoint') }}
      </AuButton>
    </div>
  </AuPullToRefresh>
  <EndpointSheet v-model:open="adding" />
</template>
