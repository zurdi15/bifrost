<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';

import { api } from '@/api/client';
import type { EventInfo, WsEvent } from '@/api/types';
import BfChip from '@/lib/primitives/BfChip.vue';
import { useLiveStore } from '@/stores/live';
import { formatClock } from '@/utils/format';
import { drawerPath, targetName } from '@/utils/targets';

// The hub's timeline: everything that went on the bus and was kept — node
// status, container lifecycle, k8s runs, disks, endpoints, tailnet, and
// now actions. Seeded from REST, kept live by the UI socket.
const { t, te } = useI18n();
const live = useLiveStore();

const FAMILIES = ['nodes', 'containers', 'k8s', 'actions', 'gitops', 'updates', 'backups', 'disks', 'endpoints', 'tailnet', 'other'] as const;
type Family = (typeof FAMILIES)[number];

function familyOf(kind: string): Family {
  if (kind.startsWith('node.')) return 'nodes';
  if (kind.startsWith('container')) return 'containers';
  if (kind.startsWith('image.') || kind.startsWith('updates.')) return 'updates';
  if (kind.startsWith('k8s.')) return 'k8s';
  if (kind.startsWith('action.')) return 'actions';
  if (kind.startsWith('gitops.')) return 'gitops';
  if (kind.startsWith('backup.')) return 'backups';
  if (kind.startsWith('disk.')) return 'disks';
  if (kind.startsWith('endpoint.')) return 'endpoints';
  if (kind.startsWith('tailnet.')) return 'tailnet';
  return 'other';
}

interface Row {
  key: string;
  ts: number;
  kind: string;
  severity: string;
  payload: Record<string, unknown>;
  family: Family;
}

const enabled = ref(new Set<Family>(FAMILIES));
function toggle(family: Family): void {
  const next = new Set(enabled.value);
  if (next.has(family) && next.size > 1) next.delete(family);
  else next.add(family);
  enabled.value = next;
}

const rows = ref<Row[]>([]);
const loaded = ref(false);

function fromRest(e: EventInfo): Row {
  return { key: `e${e.id}`, ts: e.ts, kind: e.kind, severity: e.severity, payload: e.payload, family: familyOf(e.kind) };
}

// Same rule the hub uses to store severity (app/events.py), applied to live
// frames the socket delivers without one.
function severityOf(topic: string, data: Record<string, unknown>): string {
  if (topic === 'node.status' && (data.status === 'offline' || data.status === 'degraded')) return 'warning';
  if (topic === 'k8s.cronjob.run' && !data.succeeded) return 'warning';
  if (topic === 'endpoint.status' && (data.ok === false || data.kind === 'cert')) return 'warning';
  if (topic === 'tailnet.device.offline' || topic === 'action.failed') return 'warning';
  if (topic === 'gitops.clone.dirty' || topic === 'gitops.clone.behind' || topic === 'backup.overdue') {
    return 'warning';
  }
  return 'info';
}

function fromLive(e: WsEvent): Row {
  return {
    key: `w${e.seq}`,
    ts: Math.floor(Date.now() / 1000),
    kind: e.topic,
    severity: severityOf(e.topic, e.data),
    payload: e.data,
    family: familyOf(e.topic),
  };
}

const seenSeq = new Set<number>();
// Live frames worth a timeline row: what the hub persists, plus actions.
const LIVE_TOPICS = /^(node\.(status|deleted)|container\.event|k8s\.(cronjob\.run|cluster\.discovered)|disk\.updated|endpoint\.status|tailnet\.device\.|action\.|image\.update|updates\.swept|gitops\.|backup\.)/;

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

const str = (v: unknown): string => (typeof v === 'string' ? v : v == null ? '' : String(v));

function describe(row: Row): string {
  const p = row.payload;
  switch (row.kind) {
    case 'node.status':
      return `${str(p.name) || str(p.uuid).slice(0, 8)} → ${str(p.status)}`;
    case 'node.deleted':
      return `${str(p.name) || str(p.uuid).slice(0, 8)} removed`;
    case 'container.event':
      return `${str(p.name)}: ${str(p.action)}${p.image ? ` (${str(p.image)})` : ''}`;
    case 'k8s.cronjob.run':
      return `${str(p.cronjob)}: ${p.succeeded ? 'ok' : 'failed'}${p.duration_s != null ? ` · ${str(p.duration_s)}s` : ''}${p.failure_reason ? ` · ${str(p.failure_reason)}` : ''}`;
    case 'k8s.cluster.discovered':
      return `${str(p.name)} (${str(p.distro)})`;
    case 'disk.updated': {
      const disks = Array.isArray(p.disks) ? (p.disks as Record<string, unknown>[]) : [];
      const failed = disks.filter((d) => d.smart_status === 'failed').map((d) => str(d.serial));
      return failed.length > 0 ? `SMART failed: ${failed.join(', ')}` : `${disks.length} disks`;
    }
    case 'endpoint.status':
      return p.kind === 'cert'
        ? `${str(p.host)} · cert expires in ${str(p.cert_days)}d`
        : `${str(p.host) || str(p.uuid).slice(0, 8)} ${p.ok ? 'up' : 'DOWN'}${p.status ? ` · HTTP ${str(p.status)}` : ''}`;
    case 'image.update':
      return `${str(p.image)} → ${str(p.latest)}${p.kind ? ` (${str(p.kind)})` : ''}`;
    case 'updates.swept':
      return t('events.swept', { checked: str(p.checked) || '0', updates: str(p.updates) || '0' });
    case 'gitops.commit':
      return `${str(p.sha).slice(0, 7)} ${str(p.message)}`;
    case 'gitops.status':
      return p.error ? `fetch failed · ${str(p.error)}` : `head ${str(p.head).slice(0, 7)}`;
    case 'gitops.clone.dirty':
      return t('events.cloneDirty', { node: str(p.node_name), project: str(p.project), n: str(p.changes) || '?' });
    case 'gitops.clone.behind':
      return t('events.cloneBehind', { node: str(p.node_name), project: str(p.project), n: str(p.behind) || '?' });
    case 'gitops.clone.clean':
      return t('events.cloneClean', { node: str(p.node_name), project: str(p.project) });
    case 'backup.overdue':
      return t('events.backupOverdue', { name: str(p.name), h: str(p.expect_every_h) || '?' });
    case 'backup.recovered':
      return t('events.backupRecovered', { name: str(p.name) });
    default:
      if (row.kind.startsWith('action.')) {
        const status = str(p.status) || row.kind.slice('action.'.length);
        const label = str(p.label) || kindText(str(p.kind));
        const via = p.requested_by ? ` · ${t('actions.via', { who: str(p.requested_by) })}` : '';
        return `${label} · ${status}${p.duration_s != null ? ` · ${str(p.duration_s)}s` : ''}${via}${p.error ? ` · ${str(p.error)}` : ''}`;
      }
      if (row.kind.startsWith('tailnet.device.')) return str(p.name) || str(p.id);
      return Object.entries(p)
        .filter(([, v]) => typeof v !== 'object')
        .slice(0, 4)
        .map(([k, v]) => `${k}=${str(v)}`)
        .join(' ');
  }
}

function kindText(kind: string): string {
  const key = `actions.kind.${kind}`;
  return te(key) ? t(key) : kind;
}

function actionTarget(row: Row): string | null {
  return (row.kind.startsWith('action.') || row.kind === 'gitops.commit' || row.kind === 'image.update') &&
    typeof row.payload.target === 'string'
    ? row.payload.target
    : null;
}
// Actions link to the drawer's history; commits to its version tab.
function rowLink(row: Row): string | null {
  const target = actionTarget(row);
  if (!target) return null;
  // A batch update has no single drawer: send it to the Updates view.
  if (target === 'gitops:batch') return '/updates';
  return `${drawerPath(target)}#${row.kind === 'gitops.commit' || row.kind === 'image.update' ? 'version' : 'history'}`;
}
</script>

<template>
  <section class="events">
    <header class="section-head">
      <h2 class="title">{{ t('events.title') }}</h2>
      <BfChip v-if="live.connection === 'live'" tone="up" mono>{{ t('events.live') }}</BfChip>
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
          <BfChip :tone="row.severity === 'warning' ? 'warn' : 'neutral'" mono class="kind">
            {{ row.kind }}
          </BfChip>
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
