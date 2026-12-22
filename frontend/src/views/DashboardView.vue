<script setup lang="ts">
import { AuMenu, type AuMenuEntry, AuTabs } from 'audhumla';
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRoute, useRouter } from 'vue-router';
import {
  ChevronDown,
  EyeOff,
  Filter,
  Layers,
  Plus,
} from '@lucide/vue';

import BookmarksSection from '@/components/BookmarksSection.vue';
import ContainerCard from '@/components/ContainerCard.vue';
import ExpandingSearch from '@/components/ExpandingSearch.vue';
import ServicesSection from '@/components/ServicesSection.vue';
import BfIcon from '@/lib/primitives/BfIcon.vue';
import { useControlStore } from '@/stores/control';
import { GROUP_MODES, useDashboardStore } from '@/stores/dashboard';
import { useLiveStore } from '@/stores/live';
import { useUiStore } from '@/stores/ui';

const { t } = useI18n();
const route = useRoute();
const router = useRouter();

// The active tab lives in the URL (/#bookmarks) so both are deep-linkable.
const tab = computed<'services' | 'bookmarks'>({
  get: () => (route.hash === '#bookmarks' ? 'bookmarks' : 'services'),
  set: (value) =>
    void router.replace({ hash: value === 'bookmarks' ? '#bookmarks' : '' }),
});

// Switching tabs slides the panel in from the side you moved toward
// (bookmarks sits to the right of services, like its tab).
const swap = ref<'left' | 'right'>('right');
watch(tab, (next) => {
  swap.value = next === 'bookmarks' ? 'right' : 'left';
});

// The machines rail re-aligns whenever the main column relayouts.
let railObserver: ResizeObserver | null = null;
onMounted(() => {
  railObserver = new ResizeObserver(alignRail);
  if (mainEl.value) railObserver.observe(mainEl.value);
});
onBeforeUnmount(() => railObserver?.disconnect());

// ── machines rail alignment ──
// The first machine card sits level with the first service card whatever the
// group mode renders above the grid (heading or not): measured via offsetTop
// (transform-free, so entrance animations can't skew it), self-correcting on
// any relayout through the shared ResizeObserver.
const mainEl = ref<HTMLElement | null>(null);
const railStackEl = ref<HTMLElement | null>(null);
const railNudge = ref(16);

function docTop(el: HTMLElement): number {
  let y = 0;
  let cursor: HTMLElement | null = el;
  while (cursor) {
    y += cursor.offsetTop;
    cursor = cursor.offsetParent as HTMLElement | null;
  }
  return y;
}

function alignRail(): void {
  const serviceCard = mainEl.value?.querySelector<HTMLElement>('.grid > *');
  const railCard = railStackEl.value?.firstElementChild as HTMLElement | null;
  if (!serviceCard || !railCard) return;
  const delta = docTop(serviceCard) - docTop(railCard);
  if (Math.abs(delta) < 1) return;
  railNudge.value = Math.max(10, railNudge.value + delta);
}

const ui = useUiStore();
const live = useLiveStore();
const dash = useDashboardStore();
const control = useControlStore();
// Machines live in their own right-hand rail — node-UI cards AND endpoint
// cards (an endpoint is a node too); every count and grid below is services
// only.
const MACHINE_SOURCES = new Set(['node', 'endpoint']);
const nodeCards = computed(() =>
  live.containerList.filter((c) => MACHINE_SOURCES.has(c.source ?? '')),
);
const gridContainers = computed(() =>
  live.containerList.filter((c) => !MACHINE_SOURCES.has(c.source ?? '')),
);
const runningCount = computed(
  () => gridContainers.value.filter((c) => c.state === 'running').length,
);

// ── shared toolbar ──
// It lives up here, outside the tab swap, so the search never remounts when
// changing tabs; group-by/filter-by simply vanish on the bookmarks tab.
const hasServices = computed(
  () => gridContainers.value.length > 0 || live.hiddenContainers.length > 0,
);
const sources = computed(() => {
  const seen = new Map<string, string>();
  for (const container of [...live.containerList, ...live.hiddenContainers]) {
    seen.set(container.node_uuid, container.node_name);
  }
  return [...seen.entries()].map(([uuid, name]) => ({ uuid, name }));
});
const activeFilters = computed(
  () => (dash.nodeFilter ? 1 : 0) + (dash.showHidden ? 1 : 0),
);
const currentModeLabel = computed(
  () => GROUP_MODES.find((mode) => mode.id === dash.groupMode)!.label,
);
const searchPlaceholder = computed(() =>
  tab.value === 'services' ? t('services.searchPlaceholder') : t('bookmarks.searchPlaceholder'),
);

// Group and filter are floating menus, as in the app: a mode is a radio
// choice, the filters toggle.
const groupItems = computed<AuMenuEntry[]>(() =>
  GROUP_MODES.map((mode) => ({
    label: t(mode.label),
    checked: dash.groupMode === mode.id,
    onSelect: () => (dash.groupMode = mode.id),
  })),
);
const filterItems = computed<AuMenuEntry[]>(() => [
  ...(live.hiddenContainers.length > 0
    ? [
        {
          label: t('service.showHidden', { count: live.hiddenContainers.length }),
          icon: EyeOff,
          checked: dash.showHidden,
          onSelect: () => (dash.showHidden = !dash.showHidden),
        },
        { type: 'separator' as const },
      ]
    : []),
  { type: 'label' as const, label: t('services.byNode') },
  ...sources.value.map((source) => ({
    label: source.name,
    checked: dash.nodeFilter === source.uuid,
    onSelect: () => (dash.nodeFilter = dash.nodeFilter === source.uuid ? null : source.uuid),
  })),
]);
// No machines → give services the full width.
const showAside = computed(() => nodeCards.value.length > 0);
// The rail belongs to the services tab; bookmarks gets the full width. The
// aside stays mounted so both directions can animate (column glide + slide).
const railHidden = computed(() => tab.value !== 'services');
</script>

<template>
  <!-- The dashboard is what you *use*: services, bookmarks, widgets.
       Infrastructure health lives in its own Nodes section. -->
  <div class="dash" :class="{ 'with-aside': showAside, 'rail-off': railHidden }">
    <!-- Full-bleed row: the tab rule runs edge to edge, across the rail too,
         so it never shifts while the rail column animates open or shut. -->
    <AuTabs
      v-model="tab"
      :tabs="[
        {
          value: 'services',
          label: t('services.title'),
          count: gridContainers.length > 0 ? `${runningCount}/${gridContainers.length}` : undefined,
        },
        { value: 'bookmarks', label: t('bookmarks.title') },
      ]"
      :label="t('nav.dashboard')"
      align="center"
      variant="caps"
      class="tabs"
    />

    <div ref="mainEl" class="main">
      <div class="toolbar">
        <template v-if="tab === 'services' && hasServices">
          <AuMenu :items="groupItems" :title="t('services.groupBy')" align="end">
            <template #trigger>
              <button class="action" type="button" :aria-label="t('services.groupBy')">
                <BfIcon :icon="Layers" :size="14" />
                <span class="action-label">{{ t('services.groupBy') }}</span>
                <span class="action-hint">{{ t(currentModeLabel) }}</span>
                <BfIcon class="chev" :icon="ChevronDown" :size="14" />
              </button>
            </template>
          </AuMenu>
          <AuMenu :items="filterItems" :title="t('services.filterBy')" align="end">
            <template #trigger>
              <button
                class="action"
                :class="{ engaged: activeFilters > 0 }"
                type="button"
                :aria-label="t('services.filterBy')"
              >
                <BfIcon :icon="Filter" :size="14" />
                <span class="action-label">{{ t('services.filterBy') }}</span>
                <span v-if="activeFilters > 0" class="action-count bf-metric">
                  {{ activeFilters }}
                </span>
                <BfIcon class="chev" :icon="ChevronDown" :size="14" />
              </button>
            </template>
          </AuMenu>
        </template>
        <ExpandingSearch
          v-model="dash.query"
          :placeholder="searchPlaceholder"
          :label="t('services.search')"
        />
        <!-- The control plane's front door: a new service is a commit. -->
        <RouterLink
          v-if="tab === 'services' && control.enabled"
          to="/services/new"
          class="action new"
          :aria-label="t('services.new')"
        >
          <BfIcon :icon="Plus" :size="14" />
          <span class="action-label">{{ t('services.new') }}</span>
        </RouterLink>

      </div>

      <div
        :key="tab"
        :class="swap === 'right' ? 'bf-slide-in-right' : 'bf-slide-in-left'"
      >
        <ServicesSection v-if="tab === 'services'" embedded />
        <BookmarksSection v-else embedded />
      </div>
    </div>

    <!-- Machines get their own rail where the ambient widgets used to sit:
         one card wide, stacked, out of the service grids entirely. -->
    <aside
      v-if="showAside"
      class="aside rail"
      :aria-label="t('nav.nodes')"
      :inert="railHidden"
      :style="{ '--rail-nudge': `${railNudge}px` }"
    >
      <div class="rail-body">
        <h2 class="rail-title">{{ t('nav.nodes') }}</h2>
        <div ref="railStackEl" class="rail-stack bf-stagger">
          <ContainerCard
            v-for="(machine, i) in nodeCards"
            :key="`${machine.node_uuid}:${machine.name}`"
            :container="machine"
            :style="{ '--i': i }"
          />
        </div>
      </div>
    </aside>
  </div>
</template>

<style scoped>
.tabs {
  grid-column: 1 / -1;
  margin: 1rem 0 0.2rem;
}
/* ── shared toolbar ── */
.toolbar {
  position: relative;
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 0.35rem;
  margin: 1rem 0 1.1rem;
}
/* Every toolbar pill is exactly the same height: the row must not budge
   when the services-only buttons vanish on the bookmarks tab. */
.action {
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  font: inherit;
  font-size: 0.72rem;
  font-weight: 550;
  height: 1.65rem;
  padding: 0 0.4rem 0 0.65rem;
  border: 1px solid var(--bf-line);
  border-radius: var(--bf-radius-pill);
  background: transparent;
  color: var(--bf-ink-muted);
  cursor: pointer;
  transition:
    color var(--bf-dur-150),
    border-color var(--bf-dur-150),
    background-color var(--bf-dur-150);
}
.action:hover {
  border-color: var(--bf-line-hover);
  color: var(--bf-ink);
}
.action[aria-expanded='true'] {
  color: var(--bf-ink);
  background: var(--bf-surface-raised);
}
/* A filter is applied while its panel is closed: keep the button lit. */
.action.engaged {
  color: var(--bf-brand);
  border-color: var(--bf-brand);
  background: var(--bf-brand-tint);
}
.action.new {
  text-decoration: none;
  color: var(--bf-brand);
  border-color: color-mix(in srgb, var(--bf-brand) 35%, transparent);
}
.action.new:hover {
  border-color: var(--bf-brand);
  background: var(--bf-brand-tint);
}
.action-hint {
  font-weight: 500;
  color: var(--bf-ink-faint);
}
.action-count {
  font-size: 0.66rem;
  font-weight: 500;
}
.chev {
  transition: transform var(--bf-dur-150);
}
.action[aria-expanded='true'] .chev {
  transform: rotate(180deg);
}
/* Narrow screens: the expanded search field would shove the group/filter
   pills off the left edge. While it's open the pills yield the row (exits
   are instant by design); closing the search brings them straight back. */
@media (max-width: 720px) {
  /* Phones: the pills become icons, like the search — the labels are the
     tooltips of a pointer world and the panels name everything anyway. */
  .action .action-label,
  .action .action-hint,
  .action .chev {
    display: none;
  }
  .action {
    padding: 0 0.55rem;
  }
  .toolbar:has(.search.open) .action {
    display: none;
  }
  .toolbar :deep(.search.open .search-input) {
    width: clamp(11rem, 60vw, 16rem);
  }
}

.dash {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 0 2rem;
  align-items: start;
}
@media (min-width: 1100px) {
  .dash.with-aside {
    grid-template-columns: minmax(0, 1fr) 300px;
    /* No width animation: a gliding column re-wrapped the service cards on
       every frame of the glide. The column snaps (one reflow, masked by the
       tab panel's own entrance) and the rail body slides in after it. */
  }
  .dash.with-aside.rail-off {
    grid-template-columns: minmax(0, 1fr) 0px;
    column-gap: 0;
  }
  .dash > .aside {
    position: sticky;
    top: 0.5rem;
    margin-top: 0;
    /* Clips the rigid rail body while its column narrows. */
    overflow: hidden;
  }
  /* Fixed width so cards slide away as a block instead of re-wrapping
     at every frame of the column squeeze. */
  .rail-body {
    width: 300px;
  }
}
/* The column snaps into place; the machines then glide in (2 stagger steps
   late). Hiding is instant, per the entrance-only motion rule. */
.rail-body {
  transition:
    transform var(--bf-dur-500) var(--bf-ease-spring) calc(2 * var(--bf-stagger-step)),
    opacity var(--bf-dur-500) var(--bf-ease-spring) calc(2 * var(--bf-stagger-step));
}
.rail-off .rail-body {
  transform: translateX(26px);
  opacity: 0;
  transition: none;
}
@media (max-width: 1099px) {
  /* Stacked layout has no column to animate — the rail simply yields. */
  .dash.rail-off > .aside {
    display: none;
  }
}
/* NODES sits centered on the toolbar row (same 1.65rem line as the pills
   and the search); the measured --rail-nudge (see alignRail) then drops the
   card stack so the first machine card is level with the first service
   card, whatever the group mode renders above the grid. */
.rail-title {
  display: flex;
  align-items: center;
  height: 1.65rem;
  margin: 1rem 0 0;
  font-size: 0.72rem;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.1em;
  color: var(--bf-ink-muted);
}
.rail-stack {
  display: flex;
  flex-direction: column;
  gap: 0.75rem;
  margin-top: 0.6rem;
}
@media (min-width: 1100px) {
  .rail-stack {
    margin-top: var(--rail-nudge, 0.6rem);
  }
}
@media (max-width: 1099px) {
  .rail-title {
    margin-top: 1.4rem;
  }
}
</style>
