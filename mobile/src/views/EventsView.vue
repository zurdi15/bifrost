<script setup lang="ts">
import { Activity } from '@lucide/vue';
import { AuChip, AuEmptyState, AuPullToRefresh, AuSkeleton, AuStatusDot } from 'audhumla';
import { computed, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { RouterLink } from 'vue-router';

import { hub } from '../api/hub';
import DayHeading from '../components/DayHeading.vue';
import { dayKey } from '../domain/inbox';
import { locale } from '../i18n';
import { useWebT } from '../lib/webI18n';
import { useSnapshot } from '../stores/snapshot';
import {
  FAMILIES,
  LIVE_TOPICS,
  actionTarget,
  describe,
  fromLive,
  fromRest,
  rowLink,
  type EventRow,
  type Family,
} from '../utils/events';
import { targetName } from '../utils/targets';

/** The hub's timeline: everything the bus kept, seeded from REST and kept live by the socket. */
const { t, te } = useI18n();
const { tw } = useWebT();
const snapshot = useSnapshot();
const tr = {
  t: (key: string, params?: Record<string, unknown>) => t(`web.${key}`, params ?? {}),
  te: (key: string) => te(`web.${key}`),
};

const enabled = ref(new Set<Family>(FAMILIES));
function toggle(family: Family) {
  const next = new Set(enabled.value);
  if (next.has(family) && next.size > 1) next.delete(family);
  else next.add(family);
  enabled.value = next;
}
const only = (family: Family) => (enabled.value = new Set([family]));

const rows = ref<EventRow[]>([]);
const loaded = ref(false);
const seen = new Set<number>();
async function load() {
  try {
    rows.value = (await hub.events({ limit: 200 })).map(fromRest);
  } catch {
    rows.value = [];
  }
  loaded.value = true;
}
onMounted(() => {
  for (const e of snapshot.feed) seen.add(e.seq);
  void load();
});
watch(
  () => snapshot.feed,
  (feed) => {
    const fresh: EventRow[] = [];
    for (const e of feed) {
      if (seen.has(e.seq)) break;
      seen.add(e.seq);
      if (LIVE_TOPICS.test(e.topic)) fresh.push(fromLive(e));
    }
    if (fresh.length) rows.value = [...fresh, ...rows.value].slice(0, 500);
  },
);

const visible = computed(() => rows.value.filter((r) => enabled.value.has(r.family)));
const groups = computed(() => {
  const out: { day: string; rows: EventRow[] }[] = [];
  for (const row of visible.value) {
    const day = dayKey(row.ts);
    const last = out[out.length - 1];
    if (last?.day === day) last.rows.push(row);
    else out.push({ day, rows: [row] });
  }
  return out;
});
const clock = (ts: number) =>
  new Date(ts * 1000).toLocaleTimeString(locale.value, { hour: '2-digit', minute: '2-digit' });
</script>

<template>
  <AuPullToRefresh
    class="h-[calc(100dvh-var(--au-dock-height)-3.5rem-env(safe-area-inset-top))]"
    @refresh="load"
  >
    <div class="grid grid-cols-[minmax(0,1fr)] gap-3 p-4 pb-8">
      <div
        class="-mx-4 flex gap-1.5 overflow-x-auto px-4 pb-1"
        role="group"
        :aria-label="t('events.families')"
      >
        <AuChip
          v-for="f in FAMILIES"
          :key="f"
          as="button"
          size="sm"
          :pressed="enabled.has(f)"
          class="shrink-0"
          @click="toggle(f)"
          @dblclick="only(f)"
        >
          {{ tw(`events.family.${f}`) }}
        </AuChip>
      </div>
      <template v-if="!loaded"><AuSkeleton v-for="n in 6" :key="n" class="h-10" /></template>
      <AuEmptyState
        v-else-if="!visible.length"
        :icon="Activity"
        :title="tw('events.empty')"
        class="py-16"
      />
      <section v-for="g in groups" :key="g.day" class="grid grid-cols-[minmax(0,1fr)] gap-1">
        <DayHeading :day="g.day" />
        <ul class="grid grid-cols-[minmax(0,1fr)] divide-y divide-line">
          <li
            v-for="row in g.rows"
            :key="row.key"
            class="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-0.5 py-2"
          >
            <span class="au-metric row-span-2 pt-0.5 text-xs text-ink-muted">{{
              clock(row.ts)
            }}</span>
            <span class="flex min-w-0 items-start gap-2 text-sm">
              <AuStatusDot
                size="sm"
                class="mt-1.5"
                :tone="
                  row.severity === 'warning'
                    ? 'warning'
                    : row.severity === 'error'
                      ? 'danger'
                      : 'neutral'
                "
                :label="row.severity"
              />
              <span class="min-w-0 break-words">{{ describe(row, tr) }}</span>
            </span>
            <span class="au-metric flex flex-wrap gap-x-2 text-xs text-ink-faint">
              <span>{{ row.kind }}</span>
              <RouterLink v-if="rowLink(row)" :to="rowLink(row) ?? ''" class="text-accent">
                {{ targetName(actionTarget(row) ?? '') }}
              </RouterLink>
            </span>
          </li>
        </ul>
      </section>
    </div>
  </AuPullToRefresh>
</template>
