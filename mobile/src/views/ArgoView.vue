<script setup lang="ts">
import { GitBranch } from '@lucide/vue';
import {
  AuChip,
  AuEmptyState,
  AuListRow,
  AuPullToRefresh,
  AuSkeleton,
  AuStatusDot,
} from 'audhumla';
import { computed, ref } from 'vue';
import { useI18n } from 'vue-i18n';

import ArgoSheet from '../components/ArgoSheet.vue';
import OfflineNote from '../components/OfflineNote.vue';
import { healthTone, shortRev, syncTone } from '../domain/argo';
import { targetsByApp } from '../domain/services';
import { useSnapshot } from '../stores/snapshot';

const { t } = useI18n();
const snapshot = useSnapshot();
const selectedName = ref<string | null>(null);

const apps = computed(() => [...snapshot.argo].sort((a, b) => a.name.localeCompare(b.name)));
const targets = computed(() => targetsByApp(snapshot.services));
const selected = computed(() => apps.value.find((a) => a.name === selectedName.value) ?? null);
</script>

<template>
  <AuPullToRefresh
    class="h-[calc(100dvh-var(--au-dock-height)-3.5rem-env(safe-area-inset-top))]"
    @refresh="snapshot.load"
  >
    <div class="grid grid-cols-[minmax(0,1fr)] gap-2 p-4">
      <OfflineNote v-if="snapshot.offline" :fetched-at="snapshot.fetchedAt" />
      <template v-if="snapshot.loading && !snapshot.snapshot">
        <AuSkeleton v-for="n in 6" :key="n" class="h-14" />
      </template>
      <AuEmptyState
        v-else-if="!apps.length"
        :icon="GitBranch"
        :title="t('argo.empty')"
        :description="t('argo.emptyHint')"
        class="py-16"
      />
      <AuListRow
        v-for="app in apps"
        v-else
        :key="`${app.cluster_id}:${app.name}`"
        :label="app.name"
        :sublabel="shortRev(app.revision)"
        chevron
        @click="selectedName = app.name"
      >
        <template #leading>
          <AuStatusDot :tone="healthTone(app.health_status)" :label="app.health_status ?? '—'" />
        </template>
        <template #trailing>
          <AuChip size="sm" :tone="syncTone(app.sync_status)">{{ app.sync_status ?? '—' }}</AuChip>
        </template>
      </AuListRow>
    </div>
  </AuPullToRefresh>
  <ArgoSheet
    :app="selected"
    :target="selected ? (targets[selected.name] ?? null) : null"
    @close="selectedName = null"
  />
</template>
