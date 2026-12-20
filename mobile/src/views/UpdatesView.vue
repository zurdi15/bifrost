<script setup lang="ts">
import { CircleArrowUp, Lock } from '@lucide/vue';
import {
  AuActionBar,
  AuButton,
  AuCheckbox,
  AuDisclosure,
  AuEmptyState,
  AuPullToRefresh,
  AuSkeleton,
} from 'audhumla';
import { computed, onMounted, ref } from 'vue';
import { useI18n } from 'vue-i18n';

import { OfflineError } from '../api/client';
import { hub } from '../api/hub';
import type { UpdateRow } from '../api/types';
import OfflineNote from '../components/OfflineNote.vue';
import { applicableUpdates, classifyUpdates } from '../domain/updates';
import { useActions } from '../stores/actions';

const { t } = useI18n();
const actions = useActions();

const rows = ref<UpdateRow[]>([]);
const loading = ref(false);
const offline = ref(false);
const error = ref<string | null>(null);
const selected = ref<Set<string>>(new Set());

const groups = computed(() => classifyUpdates(rows.value));
const chosen = computed(() =>
  applicableUpdates(groups.value.update.filter((row) => selected.value.has(row.target))),
);

async function load() {
  loading.value = true;
  error.value = null;
  try {
    rows.value = (await hub.updates()).sort((a, b) => a.name.localeCompare(b.name));
    offline.value = false;
    const available = new Set(groups.value.update.filter((r) => r.git).map((r) => r.target));
    selected.value = new Set([...selected.value].filter((target) => available.has(target)));
  } catch (err) {
    offline.value = err instanceof OfflineError;
    if (!offline.value) error.value = (err as Error).message;
  } finally {
    loading.value = false;
  }
}

function toggle(target: string, on: boolean | 'indeterminate') {
  const next = new Set(selected.value);
  if (on === true) next.add(target);
  else next.delete(target);
  selected.value = next;
}

async function apply() {
  const items = chosen.value;
  if (!items.length) return;
  const outcome = await actions.run('updates:apply', {
    question: t('updates.applyConfirm', { n: items.length }),
    description: t('updates.applyHint'),
    confirmLabel: t('updates.apply', { n: items.length }),
    submit: () => hub.applyUpdates(items),
  });
  if (outcome?.final?.status === 'succeeded') {
    selected.value = new Set();
    await load();
  }
}

onMounted(load);
</script>

<template>
  <AuPullToRefresh
    class="h-[calc(100dvh-var(--au-dock-height)-3.5rem-env(safe-area-inset-top))]"
    @refresh="load"
  >
    <div class="grid grid-cols-[minmax(0,1fr)] gap-3 p-4">
      <OfflineNote v-if="offline" :fetched-at="null" />
      <p v-if="error" class="text-sm text-danger">{{ t('errors.generic', { detail: error }) }}</p>
      <template v-if="loading && !rows.length">
        <AuSkeleton v-for="n in 6" :key="n" class="h-14" />
      </template>
      <AuEmptyState
        v-else-if="!groups.update.length && !offline"
        :icon="CircleArrowUp"
        :title="t('updates.empty')"
        :description="t('updates.emptyHint')"
        class="py-12"
      />
      <section v-if="groups.update.length" class="grid grid-cols-[minmax(0,1fr)] gap-2">
        <h2 class="au-caption">
          {{ t('updates.groups.update') }} ·
          <span class="au-metric">{{ groups.update.length }}</span>
        </h2>
        <label
          v-for="row in groups.update"
          :key="row.target"
          class="flex items-center gap-3 rounded-card border border-line bg-surface p-3"
        >
          <AuCheckbox
            v-if="row.git"
            :model-value="selected.has(row.target)"
            :aria-label="t('updates.select', { name: row.name })"
            @update:model-value="(on) => toggle(row.target, on)"
          />
          <Lock v-else class="size-4 shrink-0 text-ink-muted" :aria-label="t('updates.noGit')" />
          <span class="grid min-w-0 flex-1 gap-0.5">
            <span class="truncate text-ink"
              >{{ row.name }} <span class="text-ink-muted">· {{ row.node_name }}</span></span
            >
            <span class="au-metric truncate text-sm text-ink-muted">
              {{ row.current }} → <span class="text-accent">{{ row.update }}</span><template
                v-if="row.update_kind"
              >
                · {{ row.update_kind }}</template
              >
            </span>
          </span>
        </label>
      </section>
      <AuDisclosure
        v-for="key in ['current', 'mutable', 'unversioned'] as const"
        :key="key"
        :title="t(`updates.groups.${key}`)"
        :count="groups[key].length"
        lazy
      >
        <p v-if="!groups[key].length" class="text-sm text-ink-muted">{{ t('updates.none') }}</p>
        <ul class="grid grid-cols-[minmax(0,1fr)] gap-1 text-sm">
          <li v-for="row in groups[key]" :key="row.target" class="flex gap-2">
            <span class="min-w-0 flex-1 truncate"
              >{{ row.name }} <span class="text-ink-muted">· {{ row.node_name }}</span></span
            >
            <span class="au-metric text-ink-muted">{{ row.current }}</span>
          </li>
        </ul>
      </AuDisclosure>
    </div>
  </AuPullToRefresh>
  <AuActionBar v-if="chosen.length">
    <AuButton
      block
      :icon="CircleArrowUp"
      :loading="actions.running.has('updates:apply')"
      @click="apply"
    >
      {{ t('updates.apply', { n: chosen.length }) }}
    </AuButton>
  </AuActionBar>
</template>
