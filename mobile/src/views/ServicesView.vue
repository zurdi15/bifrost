<script setup lang="ts">
import { Boxes, Search } from '@lucide/vue';
import {
  AuChip,
  AuEmptyState,
  AuInput,
  AuListRow,
  AuPullToRefresh,
  AuSkeleton,
  AuStatusDot,
} from 'audhumla';
import { computed, ref } from 'vue';
import { useI18n } from 'vue-i18n';

import OfflineNote from '../components/OfflineNote.vue';
import ServiceSheet from '../components/ServiceSheet.vue';
import { CONDITION_TONE, conditionOf, type Service } from '../domain/services';
import { useSnapshot } from '../stores/snapshot';

const { t } = useI18n();
const snapshot = useSnapshot();
const query = ref('');
const selectedTarget = ref<string | null>(null);

const filtered = computed(() => {
  const q = query.value.trim().toLowerCase();
  return q
    ? snapshot.services.filter(
        (s) => s.name.toLowerCase().includes(q) || s.group.toLowerCase().includes(q),
      )
    : snapshot.services;
});
const groups = computed(() => {
  const out: { group: string; items: Service[] }[] = [];
  for (const s of filtered.value) {
    const last = out[out.length - 1];
    if (last?.group === s.group) last.items.push(s);
    else out.push({ group: s.group, items: [s] });
  }
  return out;
});
// The live list: an action that changes the state shows in the open sheet.
const selected = computed(
  () => snapshot.services.find((s) => s.target === selectedTarget.value) ?? null,
);
const tag = (image: string | null) => (image ? image.slice(image.lastIndexOf(':') + 1) : undefined);
</script>

<template>
  <AuPullToRefresh
    class="h-[calc(100dvh-var(--au-dock-height)-3.5rem-env(safe-area-inset-top))]"
    @refresh="snapshot.load"
  >
    <div class="grid grid-cols-[minmax(0,1fr)] gap-3 px-4 pt-3">
      <OfflineNote v-if="snapshot.offline" :fetched-at="snapshot.fetchedAt" />
      <AuInput
        v-model="query"
        type="search"
        :placeholder="t('services.search')"
        :aria-label="t('services.search')"
        clearable
      >
        <template #leading><Search class="size-4 text-ink-muted" aria-hidden="true" /></template>
      </AuInput>
    </div>
    <div
      v-if="snapshot.loading && !snapshot.snapshot"
      class="grid grid-cols-[minmax(0,1fr)] gap-2 p-4"
    >
      <AuSkeleton v-for="n in 8" :key="n" class="h-14" />
    </div>
    <AuEmptyState
      v-else-if="!groups.length"
      :icon="Boxes"
      :title="query ? t('services.noMatch', { query }) : t('services.empty')"
      :description="query ? undefined : t('services.emptyHint')"
      class="py-16"
    />
    <section v-for="group in groups" v-else :key="group.group">
      <h2 class="au-caption sticky top-0 z-10 flex bg-canvas px-4 pt-4 pb-2">
        <span class="flex-1">{{ group.group }}</span><span class="au-metric">{{
          group.items.length
        }}</span>
      </h2>
      <div class="grid grid-cols-[minmax(0,1fr)] gap-2 px-4">
        <AuListRow
          v-for="service in group.items"
          :key="service.target"
          :label="service.name"
          :sublabel="service.reason ?? tag(service.image)"
          chevron
          @click="selectedTarget = service.target"
        >
          <template #leading>
            <AuStatusDot
              :tone="CONDITION_TONE[conditionOf(service)]"
              :label="t(`services.conditions.${conditionOf(service)}`)"
            />
          </template>
          <template v-if="service.update" #trailing>
            <AuChip size="sm" tone="info" class="au-metric">{{ service.update }}</AuChip>
          </template>
        </AuListRow>
      </div>
    </section>
  </AuPullToRefresh>
  <ServiceSheet :service="selected" @close="selectedTarget = null" />
</template>
