<script setup lang="ts">
import { CircleArrowUp, Lock, RefreshCw, Search, SlidersHorizontal } from '@lucide/vue';
import {
  AuActionBar,
  AuAlert,
  AuButton,
  AuCard,
  AuCheckbox,
  AuChip,
  AuDisclosure,
  AuEmptyState,
  AuField,
  AuIconButton,
  AuInput,
  AuMenu,
  AuPullToRefresh,
  AuSelect,
  AuSkeleton,
  type AuChipTone,
  type AuMenuEntry,
} from 'audhumla';
import { computed, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { RouterLink } from 'vue-router';

import type { UpdateKind, UpdateRow, UpdateTrack } from '../api/types';
import OfflineNote from '../components/OfflineNote.vue';
import PolicySelect from '../components/PolicySelect.vue';
import { useWebT } from '../lib/webI18n';
import { useActions } from '../stores/actions';
import { useSnapshot } from '../stores/snapshot';
import { useUpdates } from '../stores/updates';
import { formatDelta } from '../utils/format';
import { drawerPath } from '../utils/targets';
import {
  UPDATE_KINDS,
  UPDATE_TRACKS,
  applicable,
  candidateRef,
  regexError,
  shortRef,
} from '../utils/updates';

/**
 * The fleet's versions, as the web's Updates: what runs, what the registry found, what the policy
 * allows, and one "Update N" that turns the selection into one commit. Nothing moves on its own.
 */
const { t } = useI18n();
const { tw } = useWebT();
const updates = useUpdates();
const snapshot = useSnapshot();
const actions = useActions();
onMounted(() => void updates.load());

// ── filters ──
const needle = ref('');
const nodeFilter = ref('');
const onlyUpdates = ref(false);
const nodeNames = computed(() =>
  [...new Set(updates.rows.map((r) => r.node_name))].sort((a, b) => a.localeCompare(b)),
);
const filterMenu = computed<AuMenuEntry[]>(() => [
  {
    label: tw('updates.onlyUpdates'),
    checked: onlyUpdates.value,
    onSelect: () => (onlyUpdates.value = !onlyUpdates.value),
  },
  { type: 'separator' as const },
  {
    label: tw('updates.allNodes'),
    checked: nodeFilter.value === '',
    onSelect: () => (nodeFilter.value = ''),
  },
  ...nodeNames.value.map((name) => ({
    label: name,
    checked: nodeFilter.value === name,
    onSelect: () => (nodeFilter.value = name),
  })),
]);
const filtered = computed(() => {
  const q = needle.value.trim().toLowerCase();
  return updates.rows.filter(
    (r) =>
      (!nodeFilter.value || r.node_name === nodeFilter.value) &&
      (!onlyUpdates.value || !!r.update) &&
      (!q || r.name.toLowerCase().includes(q) || r.image.toLowerCase().includes(q)),
  );
});
const groups = computed(() => {
  const map = new Map<string, UpdateRow[]>();
  for (const row of filtered.value)
    map.set(row.node_name, [...(map.get(row.node_name) ?? []), row]);
  return [...map.entries()]
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([node, rows]) => ({
      node,
      rows: rows.sort(
        (a, b) => Number(!!b.update) - Number(!!a.update) || a.name.localeCompare(b.name),
      ),
    }));
});

// ── selection ──
const selectable = (row: UpdateRow) => applicable(row) && row.policy.track !== 'pinned';
const chosenKind = (row: UpdateRow): UpdateKind | null => {
  const image = updates.selection.get(row.target);
  return image ? (UPDATE_KINDS.find((kind) => candidateRef(row, kind) === image) ?? null) : null;
};
function pick(row: UpdateRow, kind: UpdateKind) {
  if (!row.git) return;
  if (chosenKind(row) === kind) updates.unselect(row.target);
  else updates.choose(row.target, kind);
}
function groupState(rows: UpdateRow[]): boolean | 'indeterminate' {
  const candidates = rows.filter((r) => selectable(r) && !!r.update);
  const picked = candidates.filter((r) => updates.selection.has(r.target)).length;
  return picked === 0 ? false : picked === candidates.length ? true : 'indeterminate';
}
function toggleGroup(rows: UpdateRow[]) {
  const all = groupState(rows) === true;
  for (const row of rows) {
    if (!selectable(row) || !row.update) continue;
    if (all) updates.unselect(row.target);
    else updates.choose(row.target);
  }
}
const KIND_TONE: Record<UpdateKind, AuChipTone> = {
  major: 'danger',
  minor: 'warning',
  patch: 'neutral',
  digest: 'info',
};

// ── default policy ──
const draftTrack = ref<UpdateTrack>(updates.defaultPolicy.track);
const draftIgnore = ref(updates.defaultPolicy.ignore_re);
watch(
  () => updates.defaultPolicy,
  (policy) => {
    draftTrack.value = policy.track;
    draftIgnore.value = policy.ignore_re;
  },
  { immediate: true },
);
const ignoreError = computed(() => regexError(draftIgnore.value));
const policyDirty = computed(
  () =>
    draftTrack.value !== updates.defaultPolicy.track ||
    draftIgnore.value !== updates.defaultPolicy.ignore_re,
);
const policySaving = ref(false);
async function savePolicy() {
  if (ignoreError.value) return;
  policySaving.value = true;
  try {
    await updates.setPolicy('*', draftTrack.value, draftIgnore.value);
  } finally {
    policySaving.value = false;
  }
}
const trackItems = computed(() =>
  UPDATE_TRACKS.map((v) => ({ value: v, label: tw(`updates.track.${v}`) })),
);
const now = Math.floor(Date.now() / 1000);
const checked = (ts: number | null) => (ts ? tw('updates.ago', { t: formatDelta(now - ts) }) : '—');
const pending = computed(() => updates.count);
</script>

<template>
  <AuPullToRefresh
    class="h-[calc(100dvh-var(--au-dock-height)-3.5rem-env(safe-area-inset-top))]"
    @refresh="updates.load"
  >
    <div
      class="grid grid-cols-[minmax(0,1fr)] gap-3 p-4"
      :class="updates.selection.size ? 'pb-24' : 'pb-8'"
    >
      <OfflineNote v-if="snapshot.offline" :fetched-at="snapshot.fetchedAt" />
      <div class="flex items-center gap-2">
        <AuChip
          v-if="updates.loaded"
          size="sm"
          :tone="pending ? 'warning' : 'success'"
          class="au-metric"
        >
          {{ pending ? tw('updates.count', { n: pending }) : tw('updates.upToDate') }}
        </AuChip>
        <span class="flex-1" />
        <AuButton
          size="sm"
          variant="ghost"
          :icon="RefreshCw"
          :loading="updates.sweeping"
          @click="updates.sweep"
        >
          {{ updates.sweeping ? tw('updates.checking') : tw('updates.checkNow') }}
        </AuButton>
      </div>
      <div class="flex items-center gap-2">
        <AuInput
          v-model="needle"
          type="search"
          clearable
          class="min-w-0 flex-1"
          :aria-label="tw('updates.search')"
          :placeholder="tw('updates.search')"
        >
          <template #leading><Search class="size-4 text-ink-muted" aria-hidden="true" /></template>
        </AuInput>
        <AuMenu :items="filterMenu" :title="t('updates.filter')">
          <template #trigger>
            <AuIconButton
              :icon="SlidersHorizontal"
              :label="t('updates.filter')"
              :variant="onlyUpdates || nodeFilter ? 'primary' : 'secondary'"
            />
          </template>
        </AuMenu>
      </div>

      <AuDisclosure :title="tw('updates.policyTitle')">
        <div class="grid grid-cols-[minmax(0,1fr)] gap-3">
          <p class="text-xs text-ink-muted">{{ tw('updates.policyHint') }}</p>
          <AuField :label="tw('updates.policyTrack')">
            <AuSelect v-model="draftTrack" :label="tw('updates.policyTrack')" :items="trackItems" />
          </AuField>
          <AuField
            :label="tw('updates.policyIgnore')"
            :error="ignoreError ? tw('updates.regexInvalid', { error: ignoreError }) : undefined"
          >
            <AuInput
              v-model="draftIgnore"
              class="au-metric"
              autocapitalize="off"
              spellcheck="false"
            />
          </AuField>
          <AuButton
            size="sm"
            class="justify-self-start"
            :loading="policySaving"
            :disabled="!policyDirty || !!ignoreError"
            @click="savePolicy"
          >
            {{ tw('updates.policySave') }}
          </AuButton>
        </div>
      </AuDisclosure>

      <AuAlert v-if="updates.error" tone="danger">{{ updates.error }}</AuAlert>
      <template v-if="!updates.loaded"
        ><AuSkeleton v-for="n in 4" :key="n" class="h-24"
      /></template>
      <AuEmptyState
        v-else-if="!updates.rows.length"
        :icon="CircleArrowUp"
        :title="tw('updates.empty')"
        class="py-16"
      />
      <p v-else-if="!filtered.length" class="text-sm text-ink-muted">{{ tw('updates.noMatch') }}</p>

      <section v-for="g in groups" :key="g.node" class="grid grid-cols-[minmax(0,1fr)] gap-2">
        <div class="flex items-center gap-2">
          <AuCheckbox
            v-if="g.rows.some((r) => selectable(r) && !!r.update)"
            :model-value="groupState(g.rows)"
            :aria-label="tw('updates.selectAll')"
            @update:model-value="toggleGroup(g.rows)"
          />
          <h2 class="au-caption flex-1">{{ g.node }}</h2>
        </div>
        <AuCard v-for="row in g.rows" :key="row.target" class="grid gap-2">
          <div class="flex items-start gap-2">
            <AuCheckbox
              v-if="selectable(row) && row.update"
              :model-value="updates.selection.has(row.target)"
              :aria-label="tw('updates.selectRow', { name: row.name })"
              @update:model-value="updates.toggle(row.target)"
            />
            <div class="grid min-w-0 flex-1 gap-0.5">
              <RouterLink :to="`${drawerPath(row.target)}#version`" class="truncate font-medium">{{
                row.name
              }}</RouterLink>
              <span class="au-metric truncate text-xs text-ink-muted">{{
                row.image.split(':')[0]
              }}</span>
            </div>
            <Lock
              v-if="!row.git"
              class="size-4 shrink-0 text-ink-faint"
              :aria-label="tw('updates.notInGit')"
            />
          </div>
          <div class="flex flex-wrap items-center gap-1.5">
            <AuChip size="sm" class="au-metric">{{ shortRef(row.current) }}</AuChip>
            <template v-for="kind in UPDATE_KINDS" :key="kind">
              <AuChip
                v-if="row.candidates[kind]"
                :as="row.git ? 'button' : 'span'"
                size="sm"
                :tone="KIND_TONE[kind]"
                :pressed="chosenKind(row) === kind"
                class="au-metric"
                @click="pick(row, kind)"
              >
                →
                {{
                  kind === 'digest' ? tw('updates.newBuild') : shortRef(row.candidates[kind] ?? '')
                }}
              </AuChip>
            </template>
            <AuChip v-if="row.policy.track === 'pinned'" size="sm" tone="neutral">{{
              tw('updates.pinned')
            }}</AuChip>
          </div>
          <div class="grid grid-cols-[minmax(0,1fr)_auto] items-end gap-2">
            <PolicySelect :subject="row.target" :policy="row.policy" :disabled="!row.git" />
            <span class="au-metric pb-2 text-xs text-ink-faint">{{ checked(row.checked_at) }}</span>
          </div>
          <p v-if="!row.git" class="text-xs text-ink-muted">{{ tw('updates.notInGit') }}</p>
        </AuCard>
      </section>
    </div>
  </AuPullToRefresh>
  <AuActionBar v-if="updates.selection.size">
    <AuButton variant="ghost" @click="updates.clearSelection">{{ t('common.cancel') }}</AuButton>
    <AuButton
      block
      :icon="CircleArrowUp"
      :loading="actions.running.has('updates:apply')"
      @click="updates.apply"
    >
      {{ tw('updates.applyN', { n: updates.selection.size }) }}
    </AuButton>
  </AuActionBar>
</template>
