<script setup lang="ts">
import { AuButton } from 'audhumla';
import { computed, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import {
  CircleArrowUp,
  GitCommitHorizontal,
  Lock,
  RefreshCw,
} from '@lucide/vue';

import type { UpdateKind, UpdateRow, UpdateTrack } from '@/api/types';
import PolicySelect from '@/components/PolicySelect.vue';
import BfChip from '@/lib/primitives/BfChip.vue';
import BfIcon from '@/lib/primitives/BfIcon.vue';
import BfCard from '@/lib/structural/BfCard.vue';
import { useControlStore } from '@/stores/control';
import { useIconStore } from '@/stores/icons';
import { useUpdatesStore } from '@/stores/updates';
import { formatDelta } from '@/utils/format';
import { imageRepo } from '@/utils/gitops';
import { drawerPath } from '@/utils/targets';
import { UPDATE_KINDS, UPDATE_TRACKS, applicable, candidateRef, regexError, shortRef } from '@/utils/updates';

// The fleet's versions in one table (docs/control-plane.md, F11): what runs,
// what the registry found, what the policy allows — and a single "Update N"
// that turns the selection into one commit. Nothing moves on its own.
const { t } = useI18n();
const updates = useUpdatesStore();
const control = useControlStore();
const icons = useIconStore();

onMounted(() => void updates.load());

// ── filters ──
const needle = ref('');
const nodeFilter = ref('');
const onlyUpdates = ref(false);

const nodeNames = computed(() =>
  [...new Set(updates.rows.map((r) => r.node_name))].sort((a, b) => a.localeCompare(b)),
);
const filtered = computed(() => {
  const q = needle.value.trim().toLowerCase();
  return updates.rows.filter(
    (r) =>
      (!nodeFilter.value || r.node_name === nodeFilter.value) &&
      (!onlyUpdates.value || !!r.update) &&
      (!q || r.name.toLowerCase().includes(q) || r.image.toLowerCase().includes(q)),
  );
});

interface Group {
  node: string;
  rows: UpdateRow[];
}
const groups = computed<Group[]>(() => {
  const map = new Map<string, UpdateRow[]>();
  for (const row of filtered.value) {
    if (!map.has(row.node_name)) map.set(row.node_name, []);
    map.get(row.node_name)!.push(row);
  }
  return [...map.entries()]
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([node, rows]) => ({
      node,
      rows: rows.sort((a, b) => Number(!!b.update) - Number(!!a.update) || a.name.localeCompare(b.name)),
    }));
});

watch(updates.rows, () => {
  for (const row of updates.rows) icons.ensure(row);
});

// ── selection ──
const selectable = (row: UpdateRow): boolean =>
  control.enabled && applicable(row) && row.policy.track !== 'pinned';
const isSelected = (row: UpdateRow): boolean => updates.selection.has(row.target);
const chosenKind = (row: UpdateRow): UpdateKind | null => {
  const image = updates.selection.get(row.target);
  if (!image) return null;
  return UPDATE_KINDS.find((kind) => candidateRef(row, kind) === image) ?? null;
};
function pick(row: UpdateRow, kind: UpdateKind): void {
  if (!control.enabled || !row.git) return;
  if (chosenKind(row) === kind) updates.unselect(row.target);
  else updates.choose(row.target, kind);
}
function groupAllSelected(group: Group): boolean {
  const rows = group.rows.filter((r) => selectable(r) && !!r.update);
  return rows.length > 0 && rows.every(isSelected);
}
function toggleGroup(group: Group): void {
  const all = groupAllSelected(group);
  for (const row of group.rows) {
    if (!selectable(row) || !row.update) continue;
    if (all) updates.unselect(row.target);
    else updates.choose(row.target);
  }
}

const applying = ref(false);
async function apply(): Promise<void> {
  applying.value = true;
  try {
    await updates.apply();
  } finally {
    applying.value = false;
  }
}

// ── global policy ──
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
const policySaved = ref(false);
async function savePolicy(): Promise<void> {
  if (ignoreError.value) return;
  policySaving.value = true;
  policySaved.value = false;
  try {
    policySaved.value = await updates.setPolicy('*', draftTrack.value, draftIgnore.value);
  } finally {
    policySaving.value = false;
  }
}

const now = Math.floor(Date.now() / 1000);
function checkedText(ts: number | null): string {
  return ts ? t('updates.ago', { t: formatDelta(now - ts) }) : '—';
}
function kindTone(kind: UpdateKind): 'warn' | 'degraded' | 'brand' | 'neutral' {
  switch (kind) {
    case 'major':
      return 'degraded';
    case 'minor':
      return 'warn';
    case 'digest':
      return 'brand';
    default:
      return 'neutral';
  }
}
</script>

<template>
  <section class="updates">
    <header class="section-head">
      <h2 class="title">{{ t('updates.title') }}</h2>
      <BfChip v-if="updates.loaded" :tone="updates.count > 0 ? 'warn' : 'up'" mono>
        {{ t('updates.count', { n: updates.count }) }}
      </BfChip>
      <span class="spacer" />
      <AuButton
        variant="secondary"
        size="sm"
        type="button"
        :disabled="!control.enabled || updates.sweeping"
        class="bf-tip-bottom"
        :data-bf-tip="control.enabled ? undefined : t('control.off')"
        @click="updates.sweep()"
      >
        <BfIcon :icon="RefreshCw" :size="14" :class="{ spin: updates.sweeping }" />
        {{ updates.sweeping ? t('updates.checking') : t('updates.checkNow') }}
      </AuButton>
      <AuButton
        size="sm"
        variant="primary"
        type="button"
        :disabled="updates.selected.length === 0 || applying"
        @click="apply"
      >
        <BfIcon :icon="GitCommitHorizontal" :size="14" />
        {{ t('updates.applyN', { n: updates.selected.length }) }}
      </AuButton>
    </header>

    <p v-if="!control.enabled" class="notice">{{ t('updates.offHint') }}</p>

    <BfCard class="policy-card">
      <div class="policy-head">
        <h3 class="card-title">{{ t('updates.policyTitle') }}</h3>
        <p class="hint">{{ t('updates.policyHint') }}</p>
      </div>
      <form class="policy-form" @submit.prevent="savePolicy">
        <label class="lbl">
          <span>{{ t('updates.policyTrack') }}</span>
          <select v-model="draftTrack" class="field bf-metric" :disabled="!control.enabled">
            <option v-for="track in UPDATE_TRACKS" :key="track" :value="track">
              {{ t(`updates.track.${track}`) }}
            </option>
          </select>
        </label>
        <label class="lbl grow">
          <span>{{ t('updates.policyIgnore') }}</span>
          <input
            v-model="draftIgnore"
            class="field bf-metric"
            :class="{ invalid: ignoreError }"
            spellcheck="false"
            :disabled="!control.enabled"
          />
        </label>
        <AuButton
          type="submit"
          size="sm"
          variant="primary"
          :disabled="!control.enabled || !policyDirty || !!ignoreError || policySaving"
        >
          {{ t('updates.policySave') }}
        </AuButton>
      </form>
      <p v-if="ignoreError" class="error bf-metric">{{ t('updates.regexInvalid', { error: ignoreError }) }}</p>
      <p v-else-if="policySaved && !policyDirty" class="ok">{{ t('updates.policySaved') }}</p>
    </BfCard>

    <div class="toolbar">
      <input
        v-model="needle"
        class="field search"
        type="search"
        :placeholder="t('updates.search')"
        :aria-label="t('updates.search')"
      />
      <select v-model="nodeFilter" class="field bf-metric" :aria-label="t('updates.allNodes')">
        <option value="">{{ t('updates.allNodes') }}</option>
        <option v-for="name in nodeNames" :key="name" :value="name">{{ name }}</option>
      </select>
      <button
        type="button"
        class="toggle"
        :class="{ on: onlyUpdates }"
        :aria-pressed="onlyUpdates"
        @click="onlyUpdates = !onlyUpdates"
      >
        <BfIcon :icon="CircleArrowUp" :size="13" />
        {{ t('updates.onlyUpdates') }}
      </button>
    </div>

    <p v-if="updates.error" class="error">{{ updates.error }}</p>
    <p v-else-if="updates.loaded && updates.rows.length === 0" class="empty">{{ t('updates.empty') }}</p>
    <p v-else-if="updates.loaded && filtered.length === 0" class="empty">{{ t('updates.noMatch') }}</p>

    <div class="groups bf-stagger">
      <BfCard v-for="(group, gi) in groups" :key="group.node" :padded="false" :style="{ '--i': gi }">
        <div class="table-wrap">
          <table class="table">
            <thead>
              <tr>
                <th class="c-check">
                  <input
                    type="checkbox"
                    :checked="groupAllSelected(group)"
                    :disabled="!group.rows.some((r) => selectable(r) && !!r.update)"
                    :aria-label="t('updates.selectAll')"
                    @change="toggleGroup(group)"
                  />
                </th>
                <th class="c-name">
                  <span class="node bf-metric">{{ group.node }}</span>
                </th>
                <th>{{ t('updates.image') }}</th>
                <th>{{ t('updates.current') }}</th>
                <th>{{ t('updates.candidates') }}</th>
                <th>{{ t('updates.policy') }}</th>
                <th class="c-git">{{ t('updates.git') }}</th>
                <th class="c-when">{{ t('updates.checked') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="row in group.rows"
                :key="row.target"
                :class="{ selected: isSelected(row), pinned: row.policy.track === 'pinned', 'no-update': !row.update }"
              >
                <td class="c-check">
                  <input
                    type="checkbox"
                    :checked="isSelected(row)"
                    :disabled="!selectable(row) || !row.update"
                    :aria-label="t('updates.selectRow', { name: row.name })"
                    @change="updates.toggle(row.target)"
                  />
                </td>
                <td class="c-name">
                  <RouterLink :to="`${drawerPath(row.target)}#version`" class="svc">
                    <img
                      v-if="icons.iconFor(row)"
                      class="svc-icon"
                      :src="icons.iconFor(row) ?? undefined"
                      alt=""
                      width="18"
                      height="18"
                    />
                    <span v-else class="svc-icon placeholder" aria-hidden="true">{{ row.name.slice(0, 1) }}</span>
                    <span class="svc-name">{{ row.name }}</span>
                  </RouterLink>
                </td>
                <td class="repo bf-metric">{{ imageRepo(row.image) }}</td>
                <td class="bf-metric current" :title="row.current">{{ shortRef(row.current) }}</td>
                <td class="c-cands">
                  <!-- The flex lives on an inner div: a display:flex <td>
                       drops out of the collapsed border grid and paints its
                       divider a pixel above every other column's. -->
                  <div class="cands">
                    <template v-for="kind in UPDATE_KINDS" :key="kind">
                    <button
                      v-if="row.candidates[kind]"
                      type="button"
                      class="cand bf-metric"
                      :class="[`k-${kindTone(kind)}`, { chosen: chosenKind(row) === kind, allowed: row.update_kind === kind || (row.update && kind !== 'digest' && row.candidates[kind] === row.update) }]"
                      :disabled="!control.enabled || !row.git"
                      :title="kind === 'digest' ? row.candidates.digest ?? '' : `${imageRepo(row.image)}:${row.candidates[kind]}`"
                      @click="pick(row, kind)"
                    >
                      <span class="cand-kind">{{ t(`updates.kind.${kind}`) }}</span>
                      <span class="cand-tag">{{ kind === 'digest' ? t('updates.newBuild') : row.candidates[kind] }}</span>
                    </button>
                    </template>
                    <span v-if="!row.candidates.patch && !row.candidates.minor && !row.candidates.major && !row.candidates.digest" class="upToDate">
                      {{ row.policy.track === 'pinned' ? t('updates.pinned') : t('updates.upToDate') }}
                    </span>
                  </div>
                </td>
                <td class="c-policy">
                  <PolicySelect :subject="row.target" :policy="row.policy" :disabled="!control.enabled" />
                </td>
                <td class="c-git">
                  <span
                    v-if="!row.git"
                    class="lock bf-tip-tr"
                    :data-bf-tip="t('updates.notInGit')"
                    :aria-label="t('updates.notInGit')"
                  >
                    <BfIcon :icon="Lock" :size="14" />
                  </span>
                  <BfIcon v-else :icon="GitCommitHorizontal" :size="14" class="in-git" />
                </td>
                <td class="c-when bf-metric">{{ checkedText(row.checked_at) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </BfCard>
    </div>
  </section>
</template>

<style scoped>
.section-head {
  display: flex;
  align-items: center;
  gap: 0.75rem;
  margin: 1rem 0 1.1rem;
  flex-wrap: wrap;
}
.title {
  margin: 0;
  font-size: 0.85rem;
  font-weight: 650;
  text-transform: uppercase;
  letter-spacing: 0.14em;
  color: var(--bf-ink-secondary);
}
.spacer {
  flex: 1;
}
.notice {
  margin: 0 0 1rem;
  font-size: 0.8rem;
  color: var(--bf-ink-muted);
}
.spin {
  animation: bf-rotate 1.2s linear infinite;
}
.policy-card {
  margin-bottom: 1rem;
  display: flex;
  flex-direction: column;
  gap: 0.6rem;
}
.policy-head {
  display: flex;
  align-items: baseline;
  gap: 0.75rem;
  flex-wrap: wrap;
}
.card-title {
  margin: 0;
  font-size: 0.78rem;
  font-weight: 650;
  text-transform: uppercase;
  letter-spacing: 0.12em;
  color: var(--bf-ink-secondary);
}
.hint {
  margin: 0;
  font-size: 0.76rem;
  color: var(--bf-ink-muted);
}
.policy-form {
  display: flex;
  align-items: flex-end;
  gap: 0.7rem;
  flex-wrap: wrap;
}
.lbl {
  display: flex;
  flex-direction: column;
  gap: 0.25rem;
  font-size: 0.7rem;
  color: var(--bf-ink-muted);
}
.lbl.grow {
  flex: 1;
  min-width: 14rem;
}
.field {
  height: 30px;
  padding: 0 0.6rem;
  border: 1px solid var(--bf-line-strong);
  border-radius: var(--bf-radius-ctl);
  background: var(--bf-surface-sunken);
  color: var(--bf-ink);
  font: inherit;
  font-size: 0.8rem;
  transition: border-color var(--bf-dur-150);
}
.field:focus-visible {
  outline: none;
  box-shadow: var(--bf-focus);
}
.field.invalid {
  border-color: var(--bf-status-down);
}
.error {
  margin: 0;
  font-size: 0.72rem;
  color: var(--bf-status-down);
}
.ok {
  margin: 0;
  font-size: 0.72rem;
  color: var(--bf-status-up);
}
.toolbar {
  display: flex;
  align-items: center;
  gap: 0.6rem;
  margin-bottom: 0.8rem;
  flex-wrap: wrap;
}
.search {
  flex: 1;
  min-width: 10rem;
  max-width: 22rem;
}
.toggle {
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  height: 30px;
  padding: 0 0.7rem;
  border: 1px solid var(--bf-line-strong);
  border-radius: var(--bf-radius-pill);
  background: transparent;
  color: var(--bf-ink-secondary);
  font: inherit;
  font-size: 0.76rem;
  cursor: pointer;
  transition:
    color var(--bf-dur-150),
    border-color var(--bf-dur-150),
    background-color var(--bf-dur-150);
}
.toggle:hover {
  border-color: var(--bf-line-hover);
  color: var(--bf-ink);
}
.toggle.on {
  color: var(--bf-brand);
  border-color: transparent;
  background: var(--bf-brand-tint);
}
.empty {
  color: var(--bf-ink-muted);
  padding: 2.5rem 0;
  text-align: center;
}
.groups {
  display: flex;
  flex-direction: column;
  gap: 0.8rem;
}
.table-wrap {
  overflow-x: auto;
  /* No vertical scrollbar: the horizontal one adds height, and with auto on
     both axes that alone spawns a pointless vertical bar. */
  overflow-y: hidden;
  /* Clip the header band to the card's rounded corner (1px border inside). */
  border-radius: calc(var(--bf-radius-card) - 1px);
}
.table {
  width: 100%;
  border-collapse: collapse;
  font-size: 0.8rem;
}
th,
td {
  padding: 0.5rem 0.75rem;
  text-align: left;
  vertical-align: middle;
  border-bottom: 1px solid var(--bf-line);
  white-space: nowrap;
}
th {
  font-size: 0.66rem;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.1em;
  color: var(--bf-ink-faint);
  background: var(--bf-surface-sunken);
}
tbody tr:last-child td {
  border-bottom: 0;
}
tbody tr {
  transition: background-color var(--bf-dur-150);
}
tbody tr:hover {
  background: var(--bf-surface-raised);
}
tr.selected {
  background: var(--bf-brand-tint);
}
tr.pinned > td:not(.c-policy) {
  opacity: 0.5;
}
tr.no-update .current {
  color: var(--bf-ink-secondary);
}
.node {
  font-size: 0.72rem;
  letter-spacing: 0.02em;
  text-transform: none;
  color: var(--bf-ink);
}
.c-check {
  width: 2rem;
}
.c-check input {
  accent-color: var(--bf-brand);
  cursor: pointer;
}
.c-check input:disabled {
  cursor: not-allowed;
  opacity: 0.35;
}
.svc {
  display: inline-flex;
  align-items: center;
  gap: 0.5rem;
  color: var(--bf-ink-strong);
  text-decoration: none;
  font-weight: 600;
}
.svc:hover .svc-name {
  color: var(--bf-brand);
}
.svc-icon {
  width: 18px;
  height: 18px;
  border-radius: 5px;
  object-fit: contain;
  flex: none;
}
.svc-icon.placeholder {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  background: var(--bf-surface-sunken);
  border: 1px solid var(--bf-line);
  font-size: 0.6rem;
  font-weight: 700;
  text-transform: uppercase;
  color: var(--bf-ink-muted);
}
.repo {
  color: var(--bf-ink-muted);
  font-size: 0.72rem;
  max-width: 18rem;
  overflow: hidden;
  text-overflow: ellipsis;
}
.current {
  color: var(--bf-ink-strong);
  max-width: 12rem;
  overflow: hidden;
  text-overflow: ellipsis;
}
.cands {
  display: flex;
  gap: 0.35rem;
  flex-wrap: wrap;
}
.cand {
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  height: 24px;
  padding: 0 0.55rem;
  border: 1px solid var(--bf-line-strong);
  border-radius: var(--bf-radius-pill);
  background: transparent;
  color: var(--bf-ink-secondary);
  font-size: 0.7rem;
  cursor: pointer;
  transition:
    color var(--bf-dur-150),
    border-color var(--bf-dur-150),
    background-color var(--bf-dur-150),
    transform var(--bf-dur-50);
}
.cand:hover:not(:disabled) {
  border-color: var(--bf-line-hover);
  color: var(--bf-ink);
}
.cand:active:not(:disabled) {
  transform: scale(0.97);
}
.cand:disabled {
  cursor: not-allowed;
  opacity: 0.55;
}
.cand-kind {
  font-size: 0.6rem;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  color: var(--bf-ink-faint);
}
.cand.k-warn .cand-kind {
  color: var(--bf-status-warn);
}
.cand.k-degraded .cand-kind {
  color: var(--bf-status-degraded);
}
.cand.k-brand .cand-kind {
  color: var(--bf-brand);
}
.cand.allowed {
  border-color: color-mix(in srgb, var(--bf-line-hover) 70%, transparent);
  color: var(--bf-ink);
}
.cand.chosen {
  color: var(--bf-brand);
  border-color: var(--bf-brand);
  background: var(--bf-brand-tint);
}
.cand.chosen .cand-kind {
  color: var(--bf-brand);
}
.upToDate {
  font-size: 0.72rem;
  color: var(--bf-ink-faint);
}
.c-git {
  width: 2.2rem;
  text-align: center;
}
.lock {
  display: inline-flex;
  color: var(--bf-ink-faint);
}
.in-git {
  color: var(--bf-status-up);
  opacity: 0.7;
}
.c-when {
  color: var(--bf-ink-muted);
  font-size: 0.7rem;
}
@media (max-width: 720px) {
  .c-when {
    display: none;
  }
}
</style>
