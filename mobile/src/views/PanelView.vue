<script setup lang="ts">
import { Boxes, EyeOff, Filter, Layers, Plus, Search } from '@lucide/vue';
import {
  AuAlert,
  AuEmptyState,
  AuIconButton,
  AuInput,
  AuMenu,
  AuPullToRefresh,
  AuSegmented,
  AuSkeleton,
  type AuMenuEntry,
} from 'audhumla';
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';
import { RouterLink } from 'vue-router';

import type { ContainerInfo } from '../api/types';
import BookmarksPanel from '../components/BookmarksPanel.vue';
import CardRow from '../components/CardRow.vue';
import OfflineNote from '../components/OfflineNote.vue';
import WeatherGlance from '../components/WeatherGlance.vue';
import { GROUP_MODES, useDashboard } from '../stores/dashboard';
import { useSnapshot } from '../stores/snapshot';

const { t } = useI18n();
const snapshot = useSnapshot();
const dash = useDashboard();

const MACHINES = new Set(['node', 'endpoint']);
const services = computed(() => snapshot.cards.filter((c) => !MACHINES.has(c.source ?? '')));
const running = computed(() => services.value.filter((c) => c.state === 'running').length);
const hasServices = computed(() => services.value.length > 0 || snapshot.hiddenCards.length > 0);

const serviceId = (c: ContainerInfo) => `${c.node_uuid}:${c.name}`;
const matches = (c: ContainerInfo) =>
  !dash.needle ||
  [c.meta.name, c.name, c.node_name, c.meta.group].some((f) =>
    f?.toLowerCase().includes(dash.needle),
  );

const filtered = computed(() =>
  [...snapshot.cards, ...(dash.showHidden ? snapshot.hiddenCards : [])].filter(
    (c) =>
      (!dash.nodeFilter || c.node_uuid === dash.nodeFilter) &&
      matches(c) &&
      (!MACHINES.has(c.source ?? '') || (dash.showHidden && !!c.meta.hide)),
  ),
);

/** Clusters whose inventory stopped syncing: grey cards mean "the hub can't see it". */
const staleClusters = computed(() => {
  const map = new Map<string, string>();
  for (const c of snapshot.snapshot?.service_cards ?? [])
    if (c.stale && !map.has(c.node_name)) map.set(c.node_name, c.stale_reason ?? '');
  return [...map.entries()].map(([cluster, reason]) => ({ cluster, reason }));
});

const groups = computed(() => {
  const map = new Map<string, ContainerInfo[]>();
  const labels = new Map<string, string>();
  const keyOf = (c: ContainerInfo) =>
    dash.groupMode === 'node'
      ? c.node_name
      : dash.groupMode === 'state'
        ? c.state === 'running'
          ? 'running'
          : 'stopped'
        : (c.meta.group ?? '').toLowerCase();
  for (const c of filtered.value) {
    const key = keyOf(c);
    if (!labels.has(key)) labels.set(key, c.meta.group ?? key);
    if (!map.has(key)) map.set(key, []);
    map.get(key)!.push(c);
  }
  if (dash.groupMode === 'node')
    return [...map.entries()]
      .sort(([a], [b]) => a.localeCompare(b))
      .map(([key, list]) => ({ key, label: key, list }));
  if (dash.groupMode === 'state')
    return (['running', 'stopped'] as const)
      .filter((key) => map.has(key))
      .map((key) => ({ key, label: t(`panel.${key}`), list: map.get(key)! }));
  return [...map.entries()]
    .sort(([a], [b]) => (a === '' ? 1 : b === '' ? -1 : a.localeCompare(b)))
    .map(([key, list]) => ({
      key,
      label: labels.get(key) || t('panel.ungrouped'),
      list: snapshot.applyOrder(`svc:${key}`, list, serviceId),
    }));
});

const sources = computed(() => {
  const seen = new Map<string, string>();
  for (const c of [...snapshot.cards, ...snapshot.hiddenCards]) seen.set(c.node_uuid, c.node_name);
  return [...seen.entries()].map(([uuid, name]) => ({ uuid, name }));
});

const groupItems = computed<AuMenuEntry[]>(() =>
  GROUP_MODES.map((mode) => ({
    label: t(`panel.groupBy.${mode}`),
    checked: dash.groupMode === mode,
    onSelect: () => (dash.groupMode = mode),
  })),
);
const filterItems = computed<AuMenuEntry[]>(() => [
  ...(snapshot.hiddenCards.length
    ? [
        {
          label: t('panel.showHidden', { n: snapshot.hiddenCards.length }),
          icon: EyeOff,
          checked: dash.showHidden,
          onSelect: () => (dash.showHidden = !dash.showHidden),
        },
        { type: 'separator' as const },
      ]
    : []),
  { type: 'label' as const, label: t('panel.byNode') },
  ...sources.value.map((s) => ({
    label: s.name,
    checked: dash.nodeFilter === s.uuid,
    onSelect: () => (dash.nodeFilter = dash.nodeFilter === s.uuid ? null : s.uuid),
  })),
]);
const filtersOn = computed(() => (dash.nodeFilter ? 1 : 0) + (dash.showHidden ? 1 : 0));
</script>

<template>
  <AuPullToRefresh
    class="h-[calc(100dvh-var(--au-dock-height)-3.5rem-env(safe-area-inset-top))]"
    @refresh="snapshot.load"
  >
    <div class="grid grid-cols-[minmax(0,1fr)] gap-3 px-4 pt-3">
      <OfflineNote v-if="snapshot.offline" :fetched-at="snapshot.fetchedAt" />
      <WeatherGlance />
      <AuSegmented
        v-model="dash.tab"
        block
        :label="t('panel.tabs')"
        :items="[
          {
            value: 'services',
            label: services.length
              ? t('panel.servicesCount', { up: running, total: services.length })
              : t('panel.services'),
          },
          { value: 'bookmarks', label: t('panel.bookmarks') },
        ]"
      />
      <div class="flex items-center gap-2">
        <AuInput
          v-model="dash.query"
          type="search"
          class="min-w-0 flex-1"
          :placeholder="
            dash.tab === 'services' ? t('panel.searchServices') : t('panel.searchBookmarks')
          "
          :aria-label="t('panel.search')"
          clearable
        >
          <template #leading><Search class="size-4 text-ink-muted" aria-hidden="true" /></template>
        </AuInput>
        <template v-if="dash.tab === 'services' && hasServices">
          <AuMenu :items="groupItems" :title="t('panel.groupByTitle')">
            <template #trigger>
              <AuIconButton :icon="Layers" :label="t('panel.groupByTitle')" variant="secondary" />
            </template>
          </AuMenu>
          <AuMenu :items="filterItems" :title="t('panel.filterTitle')">
            <template #trigger>
              <AuIconButton
                :icon="Filter"
                :label="t('panel.filterTitle')"
                :variant="filtersOn ? 'primary' : 'secondary'"
              />
            </template>
          </AuMenu>
          <AuIconButton
            :as="RouterLink"
            to="/services/new"
            :icon="Plus"
            :label="t('panel.newService')"
            variant="secondary"
          />
        </template>
      </div>
    </div>

    <template v-if="dash.tab === 'services'">
      <div
        v-if="snapshot.loading && !snapshot.snapshot"
        class="grid grid-cols-[minmax(0,1fr)] gap-2 p-4"
      >
        <AuSkeleton v-for="n in 8" :key="n" class="h-16" />
      </div>
      <template v-else>
        <div v-if="staleClusters.length" class="grid grid-cols-[minmax(0,1fr)] gap-2 px-4 pt-3">
          <AuAlert v-for="item in staleClusters" :key="item.cluster" tone="warning">
            {{ t('panel.staleNotice', { cluster: item.cluster, reason: item.reason }) }}
          </AuAlert>
        </div>
        <AuEmptyState
          v-if="!filtered.length"
          :icon="Boxes"
          :title="hasServices ? t('panel.noMatch') : t('panel.empty')"
          :description="hasServices ? undefined : t('panel.emptyHint')"
          class="py-16"
        />
        <section v-for="group in groups" :key="group.key || '_'">
          <h2 class="au-caption sticky top-0 z-10 flex bg-canvas px-4 pt-4 pb-2">
            <span class="flex-1">{{ group.label }}</span>
            <span class="au-metric">{{ group.list.length }}</span>
          </h2>
          <div class="au-stagger grid grid-cols-[minmax(0,1fr)] gap-2 px-4">
            <CardRow
              v-for="(card, i) in group.list"
              :key="card.id + card.node_uuid"
              :card="card"
              :style="{ '--i': i }"
            />
          </div>
        </section>
        <section
          v-if="snapshot.machineCards.length && !dash.needle && !dash.nodeFilter"
          class="pb-4"
        >
          <h2 class="au-caption flex px-4 pt-6 pb-2">
            <span class="flex-1">{{ t('panel.machines') }}</span>
            <span class="au-metric">{{ snapshot.machineCards.length }}</span>
          </h2>
          <div class="grid grid-cols-[minmax(0,1fr)] gap-2 px-4">
            <CardRow
              v-for="card in snapshot.machineCards"
              :key="card.id + card.node_uuid"
              :card="card"
            />
          </div>
        </section>
      </template>
    </template>
    <BookmarksPanel v-else />
  </AuPullToRefresh>
</template>
