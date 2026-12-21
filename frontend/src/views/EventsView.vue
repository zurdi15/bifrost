<script setup lang="ts">
import { WEB_TONE } from '@/tokens';
import { AuChip } from 'audhumla';
import { computed, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';

import { api } from '@/api/client';
import { useLiveStore } from '@/stores/live';
import { formatClock } from '@/utils/format';
import {
  FAMILIES,
  LIVE_TOPICS,
  actionTarget,
  describe as describeRow,
  fromLive,
  fromRest,
  rowLink,
  type EventRow as Row,
  type Family,
} from '@/utils/events';
import { targetName } from '@/utils/targets';

// The hub's timeline: everything that went on the bus and was kept — node
// status, container lifecycle, k8s runs, disks, endpoints, tailnet, and
// now actions. Seeded from REST, kept live by the UI socket.
const { t, te } = useI18n();
const live = useLiveStore();

const enabled = ref(new Set<Family>(FAMILIES));
function toggle(family: Family): void {
  const next = new Set(enabled.value);
  if (next.has(family) && next.size > 1) next.delete(family);
  else next.add(family);
  enabled.value = next;
}

const rows = ref<Row[]>([]);
const loaded = ref(false);

const seenSeq = new Set<number>();
async function load(): Promise<void> {
  try {
    rows.value = (await api.events({ limit: 200 })).map(fromRest);
  } catch {
    rows.value = [];
  }
  loaded.value = true;
}
onMounted(load);

watch(
  () => live.feed,
  (feed) => {
    const fresh: Row[] = [];
    for (const e of feed) {
      if (seenSeq.has(e.seq)) break;
      seenSeq.add(e.seq);
      if (LIVE_TOPICS.test(e.topic)) fresh.push(fromLive(e));
    }
    if (fresh.length > 0) rows.value = [...fresh, ...rows.value].slice(0, 500);
  },
);

const visible = computed(() => rows.value.filter((r) => enabled.value.has(r.family)));

interface Group {
  day: string;
  rows: Row[];
}
const groups = computed<Group[]>(() => {
  const today = new Date();
  const yesterday = new Date(today);
  yesterday.setDate(today.getDate() - 1);
  const label = (ts: number): string => {
    const d = new Date(ts * 1000);
    if (d.toDateString() === today.toDateString()) return t('events.today');
    if (d.toDateString() === yesterday.toDateString()) return t('events.yesterday');
    return d.toLocaleDateString([], { dateStyle: 'medium' });
  };
  const out: Group[] = [];
  for (const row of visible.value) {
    const day = label(row.ts);
    const last = out[out.length - 1];
    if (last && last.day === day) last.rows.push(row);
    else out.push({ day, rows: [row] });
  }
  return out;
});

const describe = (row: Row): string => describeRow(row, { t, te });
</script>

<template>
  <section class="events">
    <header class="section-head">
      <h2 class="title">{{ t('events.title') }}</h2>
      <AuChip size="sm" class="bf-metric" v-if="live.connection === 'live'" tone="success">{{ t('events.live') }}</AuChip>
      <span class="spacer" />
      <span class="filters">
        <button
          v-for="family in FAMILIES"
          :key="family"
          type="button"
          class="filter"
          :class="{ on: enabled.has(family) }"
          :aria-pressed="enabled.has(family)"
          @click="toggle(family)"
        >
          {{ t(`events.family.${family}`) }}
        </button>
      </span>
    </header>

    <p v-if="loaded && visible.length === 0" class="empty">{{ t('events.empty') }}</p>

    <div v-for="group in groups" :key="group.day" class="group">
      <h3 class="day">{{ group.day }}</h3>
      <ul class="list">
        <li v-for="row in group.rows" :key="row.key" class="row" :class="[row.severity, row.family]">
          <span class="time bf-metric">{{ formatClock(row.ts) }}</span>
          <AuChip size="sm" :tone="WEB_TONE[row.severity === 'warning' ? 'warn' : 'neutral']" class="kind bf-metric">
            {{ row.kind }}
          </AuChip>
          <span class="text">{{ describe(row) }}</span>
          <RouterLink v-if="rowLink(row)" :to="rowLink(row)!" class="link bf-metric">
            {{ targetName(actionTarget(row)!) }} ·
            {{ row.kind === 'gitops.commit' ? t('events.version') : t('events.history') }}
          </RouterLink>
        </li>
      </ul>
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
.filters {
  display: flex;
  gap: 0.3rem;
  flex-wrap: wrap;
}
.filter {
  padding: 0.2rem 0.6rem;
  border: 1px solid var(--bf-line);
  border-radius: var(--bf-radius-pill);
  background: transparent;
  color: var(--bf-ink-faint);
  font: inherit;
  font-size: 0.7rem;
  font-weight: 600;
  cursor: pointer;
  transition:
    color var(--bf-dur-150),
    border-color var(--bf-dur-150),
    background-color var(--bf-dur-150);
}
.filter.on {
  color: var(--bf-brand);
  border-color: transparent;
  background: var(--bf-brand-tint);
}
.filter:hover {
  border-color: var(--bf-line-hover);
}
.empty {
  color: var(--bf-ink-muted);
  padding: 2.5rem 0;
  text-align: center;
}
.group {
  margin-bottom: 1.2rem;
}
.day {
  margin: 0 0 0.4rem;
  font-size: 0.68rem;
  font-weight: 650;
  text-transform: uppercase;
  letter-spacing: 0.12em;
  color: var(--bf-ink-faint);
}
.list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  border: 1px solid var(--bf-line);
  border-radius: var(--bf-radius-card);
  background: var(--bf-surface);
  overflow: hidden;
}
/* Severity is a stripe on the left edge, never color alone: the chip tone
   and the text say it too. */
.row {
  display: flex;
  align-items: center;
  gap: 0.65rem;
  padding: 0.5rem 0.85rem 0.5rem 0.75rem;
  border-left: 2px solid transparent;
  border-bottom: 1px solid var(--bf-line);
  font-size: 0.8rem;
  flex-wrap: wrap;
}
.row:last-child {
  border-bottom: 0;
}
.row.warning {
  border-left-color: var(--bf-status-warn);
}
.row.actions {
  border-left-color: var(--bf-brand);
}
.row.actions.warning {
  border-left-color: var(--bf-status-down);
}
.row.gitops {
  border-left-color: var(--bf-aurora-4);
}
.row.backups {
  border-left-color: var(--bf-aurora-1);
}
.row.backups.warning {
  border-left-color: var(--bf-status-warn);
}
.time {
  flex: none;
  font-size: 0.7rem;
  color: var(--bf-ink-muted);
}
.kind {
  flex: none;
}
.text {
  flex: 1;
  min-width: 12rem;
  color: var(--bf-ink);
  overflow-wrap: anywhere;
}
.link {
  font-size: 0.68rem;
  color: var(--bf-brand);
  text-decoration: none;
}
.link:hover {
  color: var(--bf-brand-hover);
}
</style>
