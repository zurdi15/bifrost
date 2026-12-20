import { defineStore } from 'pinia';
import { computed, ref, watch } from 'vue';

export const GROUP_MODES = ['group', 'node', 'state'] as const;
export type GroupMode = (typeof GROUP_MODES)[number];

const KEY = 'bf-services-groupby';

/** The Panel's view state, as the web's dashboard toolbar keeps it; the grouping persists. */
export const useDashboard = defineStore('dashboard', () => {
  const stored = localStorage.getItem(KEY) as GroupMode | null;
  const groupMode = ref<GroupMode>(stored && GROUP_MODES.includes(stored) ? stored : 'group');
  watch(groupMode, (mode) => localStorage.setItem(KEY, mode));
  const tab = ref<'services' | 'bookmarks'>('services');
  const nodeFilter = ref<string | null>(null);
  const showHidden = ref(false);
  const query = ref('');
  const needle = computed(() => query.value.trim().toLowerCase());
  return { groupMode, tab, nodeFilter, showHidden, query, needle };
});
