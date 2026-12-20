<script setup lang="ts">
import { openExternal } from '../lib/open';
import { Bookmark, Pencil, Plus } from '@lucide/vue';
import { AuButton, AuEmptyState, AuIconButton, AuListRow, AuSkeleton } from 'audhumla';
import { computed, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';

import { hub } from '../api/hub';
import type { BookmarkInfo } from '../api/types';
import { useDashboard } from '../stores/dashboard';
import { useSnapshot } from '../stores/snapshot';
import BookmarkSheet from './BookmarkSheet.vue';
import ServiceIcon from './ServiceIcon.vue';

/** The web's bookmarks tab: links by group; ones from bookmarks.yml are read-only. */
const { t } = useI18n();
const dash = useDashboard();
const snapshot = useSnapshot();

const bookmarks = ref<BookmarkInfo[]>([]);
const loaded = ref(false);
const error = ref(false);
/** null closed · 0 new · id editing. */
const editing = ref<number | null>(null);

async function refresh() {
  try {
    bookmarks.value = await hub.bookmarks();
    error.value = false;
  } catch {
    error.value = true;
  } finally {
    loaded.value = true;
  }
}
onMounted(refresh);
watch(() => snapshot.versions.bookmarks, refresh);

const visible = computed(() =>
  bookmarks.value.filter(
    (b) =>
      !dash.needle || [b.name, b.url, b.group].some((f) => f?.toLowerCase().includes(dash.needle)),
  ),
);
const groups = computed(() => {
  const map = new Map<string, BookmarkInfo[]>();
  const labels = new Map<string, string>();
  for (const b of visible.value) {
    const key = (b.group ?? '').toLowerCase();
    if (!labels.has(key)) labels.set(key, b.group ?? '');
    if (!map.has(key)) map.set(key, []);
    map.get(key)!.push(b);
  }
  return [...map.entries()]
    .sort(([a], [b]) => (a === '' ? 1 : b === '' ? -1 : a.localeCompare(b)))
    .map(([key, list]) => ({ key, label: labels.get(key) || t('panel.ungrouped'), list }));
});
const current = computed(() => bookmarks.value.find((b) => b.id === editing.value) ?? null);
</script>

<template>
  <div class="pb-6">
    <div v-if="!loaded" class="grid grid-cols-[minmax(0,1fr)] gap-2 p-4">
      <AuSkeleton v-for="n in 6" :key="n" class="h-16" />
    </div>
    <AuEmptyState
      v-else-if="!visible.length"
      :icon="Bookmark"
      :title="
        error
          ? t('panel.bookmarksError')
          : dash.needle
            ? t('panel.noMatch')
            : t('panel.noBookmarks')
      "
      class="py-16"
    />
    <section v-for="group in groups" :key="group.key || '_'">
      <h2 class="au-caption sticky top-0 z-10 flex bg-canvas px-4 pt-4 pb-2">
        <span class="flex-1">{{ group.label }}</span>
        <span class="au-metric">{{ group.list.length }}</span>
      </h2>
      <div class="au-stagger grid grid-cols-[minmax(0,1fr)] gap-2 px-4">
        <div
          v-for="(b, i) in group.list"
          :key="b.id"
          class="flex items-center gap-1"
          :style="{ '--i': i }"
        >
          <AuListRow
            :label="b.name"
            :sublabel="b.url.replace(/^https?:\/\//, '')"
            class="min-w-0 flex-1"
            @click="openExternal(b.url)"
          >
            <template #leading><ServiceIcon :name="b.name" :icon="b.icon" /></template>
          </AuListRow>
          <AuIconButton
            v-if="b.source === 'ui'"
            :icon="Pencil"
            :label="t('panel.editBookmark', { name: b.name })"
            variant="ghost"
            @click="editing = b.id"
          />
        </div>
      </div>
    </section>
    <div class="px-4 pt-4">
      <AuButton variant="secondary" :icon="Plus" @click="editing = 0">{{
        t('panel.addBookmark')
      }}</AuButton>
    </div>
    <BookmarkSheet
      :open="editing !== null"
      :bookmark="current"
      @close="editing = null"
      @saved="refresh"
    />
  </div>
</template>
