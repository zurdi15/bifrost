<script setup lang="ts">
import { Check, ExternalLink, Gauge, Pencil, Power, RotateCcw, SearchX } from '@lucide/vue';
import {
  AuAlert,
  AuButton,
  AuCard,
  AuChip,
  AuEmptyState,
  AuField,
  AuGauge,
  AuInput,
  AuProgress,
  AuRelativeTime,
  AuSkeleton,
  AuSparkline,
} from 'audhumla';
import { computed, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';

import { hub } from '../api/hub';
import type { FsMount } from '../api/types';
import NodeCompose from '../components/node/NodeCompose.vue';
import NodeEditSheet from '../components/node/NodeEditSheet.vue';
import NodeHistory from '../components/node/NodeHistory.vue';
import { locale } from '../i18n';
import { ACTION_ICON } from '../lib/actionIcons';
import { bytes, joinParts, uptime } from '../lib/format';
import { openExternal } from '../lib/open';
import { useWebT } from '../lib/webI18n';
import { useActions } from '../stores/actions';
import { useChrome } from '../stores/chrome';
import { useMetrics } from '../stores/metrics';
import { useSnapshot } from '../stores/snapshot';
import { formatBps } from '../utils/format';
import { hostActions, type HostAction } from '../utils/targets';

/** One host in depth, as the web's node page: live gauges, history, disks, compose, the host. */
const props = defineProps<{ uuid: string }>();
const { t } = useI18n();
const { tw } = useWebT();
const snapshot = useSnapshot();
const metrics = useMetrics();
const actions = useActions();
const chrome = useChrome();

const node = computed(() => snapshot.node(props.uuid));
watch(node, (n) => n && (chrome.title = n.name), { immediate: true });
const samples = computed(() => node.value?.live?.samples ?? {});
const STATUS_TONE = {
  online: 'success',
  offline: 'danger',
  degraded: 'warning',
  pending: 'warning',
} as const;
const statusTone = computed(
  () => STATUS_TONE[node.value?.status as keyof typeof STATUS_TONE] ?? 'neutral',
);

const interfaces = computed(() =>
  [
    ...new Set(
      Object.keys(samples.value)
        .filter((n) => n.startsWith('net.') && n.endsWith('.rx_bps'))
        .map((n) => n.slice(4, -7)),
    ),
  ].sort(),
);
const net = computed(() =>
  interfaces.value.map((iface) => ({
    iface,
    rx: samples.value[`net.${iface}.rx_bps`] ?? 0,
    tx: samples.value[`net.${iface}.tx_bps`] ?? 0,
  })),
);

// The last hour seeds the sparklines; live frames keep appending.
onMounted(async () => {
  const names = ['cpu.pct', 'mem.pct', 'temp.cpu'];
  try {
    const history = await hub.metrics(props.uuid, names, Math.floor(Date.now() / 1000) - 3600);
    for (const name of names) {
      const points = history.series[name] ?? [];
      if (points.length > 1) metrics.seed(props.uuid, name, points);
    }
  } catch {
    /* a brand-new node: live data fills in */
  }
});
const gauges = computed(() => [
  {
    metric: 'cpu.pct',
    label: t('nodes.cpu'),
    unit: '%',
    max: 100,
    warn: 75,
    danger: 90,
    tone: 'chart-1' as const,
  },
  {
    metric: 'mem.pct',
    label: t('nodes.mem'),
    unit: '%',
    max: 100,
    warn: 80,
    danger: 92,
    tone: 'chart-2' as const,
  },
  {
    metric: 'temp.cpu',
    label: t('nodes.tempShort'),
    unit: '°C',
    max: 100,
    warn: 70,
    danger: 85,
    tone: 'chart-3' as const,
  },
]);

// ── filesystems ──
const mounts = ref<FsMount[] | null>(null);
onMounted(async () => {
  if (node.value?.kind !== 'endpoint') mounts.value = await hub.nodeFs(props.uuid).catch(() => []);
});
watch(
  () => snapshot.fs.get(props.uuid),
  (next) => next && (mounts.value = next),
);
const fsTone = (used: number | null) =>
  used === null ? 'accent' : used >= 90 ? 'danger' : used >= 75 ? 'warning' : 'accent';

// ── approve, edit ──
const editing = ref(false);
const approving = ref(false);
async function approve() {
  approving.value = true;
  try {
    await hub.patchNode(props.uuid, { approve: true });
    await snapshot.load();
  } finally {
    approving.value = false;
  }
}

// ── speedtest: the last run stays on this phone ──
interface SpeedRun {
  ts: number;
  down: number;
  up: number;
  lat: number;
}
const speedKey = computed(() => `bf-speedtest-${props.uuid}`);
const lastRun = ref<SpeedRun | null>(null);
const speedRunning = ref(false);
const speedFailed = ref(false);
onMounted(() => {
  try {
    lastRun.value = JSON.parse(localStorage.getItem(speedKey.value) ?? 'null');
  } catch {
    lastRun.value = null;
  }
});
async function runSpeedtest() {
  speedRunning.value = true;
  speedFailed.value = false;
  try {
    const result = await hub.speedtest(props.uuid);
    if (result.error) throw new Error(result.error);
    const run = {
      ts: Math.floor(Date.now() / 1000),
      down: result.download_mbps ?? 0,
      up: result.upload_mbps ?? 0,
      lat: result.latency_ms ?? 0,
    };
    localStorage.setItem(speedKey.value, JSON.stringify(run));
    lastRun.value = run;
  } catch {
    speedFailed.value = true;
  } finally {
    speedRunning.value = false;
  }
}
const n0 = (v: number) =>
  new Intl.NumberFormat(locale.value, { maximumFractionDigits: 0 }).format(v);

// ── reboot, shutdown: type the name ──
const hosts = computed(() => hostActions(node.value));
const pending = ref<HostAction | null>(null);
const typed = ref('');
function ask(action: HostAction) {
  pending.value = action;
  typed.value = '';
}
async function runHost() {
  const n = node.value;
  const action = pending.value;
  if (!n || !action || typed.value.trim() !== n.name) return;
  const verb = tw(action.labelKey);
  pending.value = null;
  await actions.run(`${n.uuid}:${action.kind}`, {
    question: t('nodes.hostConfirm', { verb, name: n.name }),
    confirmLabel: verb,
    destructive: true,
    skipConfirm: true,
    submit: () => hub.action(action.kind, `node:${n.uuid}`),
  });
}
</script>

<template>
  <div class="grid grid-cols-[minmax(0,1fr)] gap-5 p-4 pb-8">
    <AuSkeleton v-if="!node && snapshot.loading" class="h-40" />
    <AuEmptyState v-else-if="!node" :icon="SearchX" :title="tw('detail.notFound')" class="py-16" />
    <template v-else>
      <header class="grid grid-cols-[minmax(0,1fr)] gap-2">
        <div class="flex flex-wrap items-center gap-2">
          <AuChip size="sm" :tone="statusTone" dot>{{
            t(`nodes.statuses.${node.status}`, node.status)
          }}</AuChip>
          <span class="au-metric text-xs text-ink-muted">{{
            joinParts(node.os, node.arch, node.agent_version && `agent ${node.agent_version}`)
          }}</span>
        </div>
        <dl class="grid grid-cols-2 gap-2 text-sm">
          <div class="grid gap-0.5">
            <dt class="au-caption">{{ t('nodes.uptime') }}</dt>
            <dd class="au-metric">{{ uptime(node.boot_ts) }}</dd>
          </div>
          <div class="grid gap-0.5">
            <dt class="au-caption">{{ t('nodes.lastSeen') }}</dt>
            <dd>
              <AuRelativeTime v-if="node.last_seen" :value="node.last_seen * 1000" /><template
                v-else
                >—</template
              >
            </dd>
          </div>
        </dl>
        <div class="flex flex-wrap gap-2">
          <AuButton
            v-if="node.status === 'pending'"
            :icon="Check"
            :loading="approving"
            @click="approve"
            >{{ tw('nodes.approve') }}</AuButton
          >
          <AuButton
            v-if="node.url"
            variant="secondary"
            :icon="ExternalLink"
            @click="openExternal(node.url)"
            >{{ tw('nodes.openUrl') }}</AuButton
          >
          <AuButton
            v-if="node.ui_url"
            variant="secondary"
            :icon="ExternalLink"
            @click="openExternal(node.ui_url)"
            >{{ t('nodes.openUi') }}</AuButton
          >
          <AuButton variant="ghost" :icon="Pencil" @click="editing = true">{{
            t('nodes.edit')
          }}</AuButton>
        </div>
      </header>

      <section v-if="node.live" class="grid grid-cols-3 gap-3">
        <div v-for="g in gauges" :key="g.metric" class="grid justify-items-center gap-1">
          <AuGauge
            :value="samples[g.metric] ?? 0"
            :max="g.max"
            :label="g.label"
            :unit="g.unit"
            :warn-at="g.warn"
            :danger-at="g.danger"
            class="w-full max-w-28"
          />
          <AuSparkline
            :values="metrics.series(uuid, g.metric)"
            :tone="g.tone"
            :min="0"
            :max="g.max"
            class="h-8 w-full"
          />
        </div>
      </section>
      <section v-if="node.live" class="grid grid-cols-[minmax(0,1fr)] gap-1.5 text-sm">
        <div class="flex justify-between">
          <span class="text-ink-muted">{{ tw('metric.load') }}</span>
          <span class="au-metric"
            >{{ (samples['cpu.load1'] ?? 0).toFixed(2) }} ·
            {{ (samples['cpu.load5'] ?? 0).toFixed(2) }} ·
            {{ (samples['cpu.load15'] ?? 0).toFixed(2) }}</span
          >
        </div>
        <div v-for="n in net" :key="n.iface" class="flex justify-between gap-3">
          <span class="au-metric min-w-0 truncate text-ink-muted">{{ n.iface }}</span>
          <span class="au-metric shrink-0">↓ {{ formatBps(n.rx) }} · ↑ {{ formatBps(n.tx) }}</span>
        </div>
      </section>

      <section v-if="node.kind === 'endpoint'" class="grid grid-cols-[minmax(0,1fr)] gap-2">
        <h2 class="font-display text-lg">{{ t('nodes.checks') }}</h2>
        <AuCard v-for="c in node.checks ?? []" :key="c.id" class="grid gap-1">
          <div class="flex items-center gap-2">
            <AuChip
              size="sm"
              :tone="c.last_ok === null ? 'neutral' : c.last_ok ? 'success' : 'danger'"
              dot
              class="au-metric"
              >{{ c.kind }}</AuChip
            >
            <span class="au-metric min-w-0 flex-1 text-sm break-all">{{ c.target }}</span>
          </div>
          <span class="au-metric text-xs text-ink-muted">
            <template v-if="c.last_latency_ms !== null"
              >{{ Math.round(c.last_latency_ms) }} ms · </template
            >{{ t('nodes.every', { s: c.interval_s })
            }}<template v-if="c.last_checked">
              · <AuRelativeTime :value="c.last_checked * 1000"
            /></template>
          </span>
        </AuCard>
      </section>

      <NodeHistory v-if="node.kind !== 'endpoint'" :uuid="uuid" :interfaces="interfaces" />

      <section v-if="node.kind !== 'endpoint'" class="grid grid-cols-[minmax(0,1fr)] gap-3">
        <h2 class="font-display text-lg">{{ tw('detail.filesystems') }}</h2>
        <AuSkeleton v-if="mounts === null" class="h-16" />
        <p v-else-if="!mounts.length" class="text-sm text-ink-muted">—</p>
        <AuCard v-else>
          <ul class="grid grid-cols-[minmax(0,1fr)] gap-3">
            <li
              v-for="m in mounts"
              :key="m.mountpoint"
              class="grid grid-cols-[minmax(0,1fr)] gap-1"
            >
              <div class="flex items-center gap-2 text-sm">
                <span class="au-metric min-w-0 flex-1 truncate">{{ m.mountpoint }}</span>
                <AuChip v-if="m.stale" size="sm" tone="warning">{{ t('nodes.stale') }}</AuChip>
                <span class="au-metric text-ink-muted"
                  >{{ bytes(m.used_bytes, locale) }} / {{ bytes(m.total_bytes, locale) }}</span
                >
              </div>
              <AuProgress
                :value="m.used_pct ?? 0"
                :tone="fsTone(m.used_pct)"
                size="sm"
                :label="m.mountpoint"
              />
            </li>
          </ul>
        </AuCard>
      </section>

      <NodeCompose :uuid="uuid" />

      <section v-if="node.kind !== 'endpoint'" class="grid grid-cols-[minmax(0,1fr)] gap-3">
        <h2 class="font-display text-lg">{{ t('nodes.speedtest') }}</h2>
        <AuCard>
          <dl v-if="lastRun" class="grid grid-cols-3 gap-3">
            <div class="grid gap-0.5">
              <dt class="au-caption">{{ tw('detail.speedDown') }}</dt>
              <dd class="au-metric text-lg">
                {{ n0(lastRun.down) }} <span class="text-xs text-ink-muted">Mb/s</span>
              </dd>
            </div>
            <div class="grid gap-0.5">
              <dt class="au-caption">{{ tw('detail.speedUp') }}</dt>
              <dd class="au-metric text-lg">
                {{ n0(lastRun.up) }} <span class="text-xs text-ink-muted">Mb/s</span>
              </dd>
            </div>
            <div class="grid gap-0.5">
              <dt class="au-caption">{{ tw('detail.speedLat') }}</dt>
              <dd class="au-metric text-lg">
                {{ n0(lastRun.lat) }} <span class="text-xs text-ink-muted">ms</span>
              </dd>
            </div>
          </dl>
          <p v-if="lastRun" class="mt-2 text-xs text-ink-muted">
            <AuRelativeTime :value="lastRun.ts * 1000" />
          </p>
          <p v-if="speedFailed" class="mt-2 text-sm text-danger">{{ t('nodes.speedFailed') }}</p>
          <AuButton
            class="mt-3"
            variant="secondary"
            :icon="Gauge"
            :loading="speedRunning"
            :disabled="node.status !== 'online'"
            @click="runSpeedtest"
          >
            {{ speedRunning ? t('nodes.speedRunning') : t('nodes.speedtest') }}
          </AuButton>
        </AuCard>
      </section>

      <section v-if="hosts.length" class="grid grid-cols-[minmax(0,1fr)] gap-3">
        <h2 class="font-display text-lg">{{ t('nodes.host') }}</h2>
        <div class="flex flex-wrap gap-2">
          <AuButton
            v-for="h in hosts"
            :key="h.kind"
            variant="secondary"
            tone="danger"
            :icon="h.kind === 'host.reboot' ? RotateCcw : (ACTION_ICON[h.icon] ?? Power)"
            @click="ask(h)"
          >
            {{ tw(h.labelKey) }}
          </AuButton>
        </div>
        <form v-if="pending" class="grid grid-cols-[minmax(0,1fr)] gap-3" @submit.prevent="runHost">
          <AuAlert
            tone="danger"
            :title="t('nodes.hostConfirm', { verb: tw(pending.labelKey), name: node.name })"
          >
            {{ t('nodes.hostHint') }}
          </AuAlert>
          <AuField :label="t('nodes.typeName', { name: node.name })">
            <AuInput v-model="typed" autocomplete="off" autocapitalize="off" spellcheck="false" />
          </AuField>
          <div class="flex gap-2">
            <AuButton type="submit" tone="danger" :disabled="typed.trim() !== node.name">{{
              tw(pending.labelKey)
            }}</AuButton>
            <AuButton variant="ghost" @click="pending = null">{{ t('common.cancel') }}</AuButton>
          </div>
        </form>
      </section>

      <NodeEditSheet v-model:open="editing" :node="node" />
    </template>
  </div>
</template>
