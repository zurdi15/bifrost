<script setup lang="ts">
import { Server } from '@lucide/vue';
import { AuEmptyState, AuListRow, AuPullToRefresh, AuSkeleton, AuStatusDot } from 'audhumla';
import { computed, ref } from 'vue';
import { useI18n } from 'vue-i18n';

import NodeSheet from '../components/NodeSheet.vue';
import OfflineNote from '../components/OfflineNote.vue';
import type { NodeInfo } from '../api/types';
import { locale } from '../i18n';
import { pct } from '../lib/format';
import { useSnapshot } from '../stores/snapshot';

const { t } = useI18n();
const snapshot = useSnapshot();
const selectedUuid = ref<string | null>(null);
const selected = computed(() => snapshot.nodes.find((n) => n.uuid === selectedUuid.value) ?? null);

const STATUS_TONE: Record<string, 'success' | 'danger' | 'warning' | 'neutral'> = {
  online: 'success',
  offline: 'danger',
  degraded: 'warning',
};
const statusLabel = (node: NodeInfo) => t(`nodes.statuses.${node.status}`, node.status);
</script>

<template>
  <AuPullToRefresh
    class="h-[calc(100dvh-var(--au-dock-height)-3.5rem-env(safe-area-inset-top))]"
    @refresh="snapshot.load"
  >
    <div class="grid grid-cols-[minmax(0,1fr)] gap-2 p-4">
      <OfflineNote v-if="snapshot.offline" :fetched-at="snapshot.fetchedAt" />
      <template v-if="snapshot.loading && !snapshot.snapshot">
        <AuSkeleton v-for="n in 4" :key="n" class="h-14" />
      </template>
      <AuEmptyState
        v-else-if="!snapshot.nodes.length"
        :icon="Server"
        :title="t('nodes.empty')"
        :description="t('nodes.emptyHint')"
        class="py-16"
      />
      <AuListRow
        v-for="node in snapshot.nodes"
        v-else
        :key="node.uuid"
        :label="node.name"
        :sublabel="statusLabel(node)"
        chevron
        @click="selectedUuid = node.uuid"
      >
        <template #leading>
          <AuStatusDot :tone="STATUS_TONE[node.status] ?? 'neutral'" :label="statusLabel(node)" />
        </template>
        <template v-if="node.live" #trailing>
          <span class="au-metric grid text-end text-xs text-ink-muted">
            <span>{{ t('nodes.cpu') }} {{ pct(node.live.samples['cpu.pct'], locale) }}</span>
            <span>{{ t('nodes.mem') }} {{ pct(node.live.samples['mem.pct'], locale) }}</span>
          </span>
        </template>
      </AuListRow>
    </div>
  </AuPullToRefresh>
  <NodeSheet :node="selected" @close="selectedUuid = null" />
</template>
