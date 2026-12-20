<script setup lang="ts">
import { Gauge, Power, RotateCcw } from '@lucide/vue';
import {
  AuAlert,
  AuButton,
  AuChip,
  AuDialog,
  AuField,
  AuInput,
  AuProgress,
  AuRelativeTime,
  AuSkeleton,
} from 'audhumla';
import { computed, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';

import { hub } from '../api/hub';
import type { FsMount, NodeInfo } from '../api/types';
import { bytes, joinParts, pct, uptime } from '../lib/format';
import { locale } from '../i18n';
import { useActions } from '../stores/actions';

const props = defineProps<{ node: NodeInfo | null }>();
const emit = defineEmits<{ close: [] }>();
const { t } = useI18n();
const actions = useActions();

const open = ref(false);
const mounts = ref<FsMount[] | null>(null);
const speed = ref<{ text: string; failed: boolean } | null>(null);
const speedRunning = ref(false);
/** The host action waiting for its name to be typed. */
const hostAction = ref<'host.reboot' | 'host.shutdown' | null>(null);
const typed = ref('');

watch(
  () => props.node?.uuid,
  async (uuid) => {
    open.value = !!uuid;
    mounts.value = null;
    speed.value = null;
    hostAction.value = null;
    if (uuid) mounts.value = await hub.nodeFs(uuid).catch(() => []);
  },
  { immediate: true },
);
watch(open, (value) => !value && emit('close'));

const samples = computed(() => props.node?.live?.samples ?? {});
const canHost = computed(() => props.node?.caps?.includes('host.control') ?? false);
const fsTone = (used: number | null) =>
  used === null ? 'accent' : used >= 90 ? 'danger' : used >= 75 ? 'warning' : 'accent';

async function runSpeedtest() {
  if (!props.node) return;
  speedRunning.value = true;
  speed.value = null;
  try {
    const result = await hub.speedtest(props.node.uuid);
    if (result.error) throw new Error(result.error);
    const n = (v: number | undefined) =>
      new Intl.NumberFormat(locale.value, { maximumFractionDigits: 0 }).format(v ?? 0);
    speed.value = {
      text: t('nodes.speedResult', {
        down: n(result.download_mbps),
        up: n(result.upload_mbps),
        lat: n(result.latency_ms),
      }),
      failed: false,
    };
  } catch {
    speed.value = { text: t('nodes.speedFailed'), failed: true };
  } finally {
    speedRunning.value = false;
  }
}

function askHost(kind: 'host.reboot' | 'host.shutdown') {
  hostAction.value = kind;
  typed.value = '';
}

async function runHost() {
  const node = props.node;
  const kind = hostAction.value;
  if (!node || !kind || typed.value.trim() !== node.name) return;
  const verb = t(kind === 'host.reboot' ? 'nodes.reboot' : 'nodes.shutdown');
  hostAction.value = null;
  await actions.run(`${node.uuid}:${kind}`, {
    question: t('nodes.hostConfirm', { verb, name: node.name }),
    confirmLabel: verb,
    destructive: true,
    skipConfirm: true,
    submit: () => hub.action(kind, `node:${node.uuid}`),
  });
}
</script>

<template>
  <AuDialog
    v-if="props.node"
    v-model:open="open"
    :title="props.node.name"
    :description="joinParts(props.node.os, props.node.arch)"
    presentation="sheet"
    size="lg"
  >
    <div class="grid grid-cols-[minmax(0,1fr)] gap-5">
      <dl class="grid grid-cols-3 gap-3">
        <div class="grid grid-cols-[minmax(0,1fr)] gap-0.5">
          <dt class="au-caption">{{ t('nodes.cpu') }}</dt>
          <dd class="au-metric text-lg">{{ pct(samples['cpu.pct'], locale) }}</dd>
        </div>
        <div class="grid grid-cols-[minmax(0,1fr)] gap-0.5">
          <dt class="au-caption">{{ t('nodes.mem') }}</dt>
          <dd class="au-metric text-lg">{{ pct(samples['mem.pct'], locale) }}</dd>
        </div>
        <div class="grid grid-cols-[minmax(0,1fr)] gap-0.5">
          <dt class="au-caption">{{ t('nodes.temp') }}</dt>
          <dd class="au-metric text-lg">
            {{ samples['temp.cpu'] !== undefined ? `${Math.round(samples['temp.cpu'])} °C` : '—' }}
          </dd>
        </div>
        <div class="grid grid-cols-[minmax(0,1fr)] gap-0.5">
          <dt class="au-caption">{{ t('nodes.uptime') }}</dt>
          <dd class="au-metric">{{ uptime(props.node.boot_ts) }}</dd>
        </div>
        <div class="grid grid-cols-[minmax(0,1fr)] gap-0.5">
          <dt class="au-caption">{{ t('nodes.agent') }}</dt>
          <dd class="au-metric">{{ props.node.agent_version ?? '—' }}</dd>
        </div>
        <div class="grid grid-cols-[minmax(0,1fr)] gap-0.5">
          <dt class="au-caption">{{ t('nodes.lastSeen') }}</dt>
          <dd class="text-sm">
            <AuRelativeTime
              v-if="props.node.last_seen"
              :value="props.node.last_seen * 1000"
            /><template v-else>—</template>
          </dd>
        </div>
      </dl>

      <div class="grid grid-cols-[minmax(0,1fr)] gap-2">
        <h3 class="au-caption">{{ t('nodes.filesystems') }}</h3>
        <AuSkeleton v-if="mounts === null" class="h-16" />
        <ul v-else class="grid grid-cols-[minmax(0,1fr)] gap-3">
          <li v-for="m in mounts" :key="m.mountpoint" class="grid grid-cols-[minmax(0,1fr)] gap-1">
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
      </div>

      <div class="grid grid-cols-[minmax(0,1fr)] gap-2">
        <AuButton
          variant="secondary"
          :icon="Gauge"
          :loading="speedRunning"
          :disabled="props.node.status !== 'online'"
          @click="runSpeedtest"
        >
          {{ speedRunning ? t('nodes.speedRunning') : t('nodes.speedtest') }}
        </AuButton>
        <p
          v-if="speed"
          class="au-metric text-sm"
          :class="speed.failed ? 'text-danger' : 'text-ink'"
        >
          {{ speed.text }}
        </p>
      </div>

      <div v-if="canHost" class="grid grid-cols-[minmax(0,1fr)] gap-3">
        <div class="flex flex-wrap gap-2">
          <AuButton
            variant="secondary"
            tone="danger"
            :icon="RotateCcw"
            @click="askHost('host.reboot')"
            >{{ t('nodes.reboot') }}</AuButton
          >
          <AuButton
            variant="secondary"
            tone="danger"
            :icon="Power"
            @click="askHost('host.shutdown')"
            >{{ t('nodes.shutdown') }}</AuButton
          >
        </div>
        <form
          v-if="hostAction"
          class="grid grid-cols-[minmax(0,1fr)] gap-3"
          @submit.prevent="runHost"
        >
          <AuAlert
            tone="danger"
            :title="
              t('nodes.hostConfirm', {
                verb: t(hostAction === 'host.reboot' ? 'nodes.reboot' : 'nodes.shutdown'),
                name: props.node.name,
              })
            "
          >
            {{ t('nodes.hostHint') }}
          </AuAlert>
          <AuField :label="t('nodes.typeName', { name: props.node.name })">
            <AuInput v-model="typed" autocomplete="off" autocapitalize="off" spellcheck="false" />
          </AuField>
          <div class="flex gap-2">
            <AuButton type="submit" tone="danger" :disabled="typed.trim() !== props.node.name">
              {{ t(hostAction === 'host.reboot' ? 'nodes.reboot' : 'nodes.shutdown') }}
            </AuButton>
            <AuButton variant="ghost" @click="hostAction = null">{{ t('common.cancel') }}</AuButton>
          </div>
        </form>
      </div>
    </div>
  </AuDialog>
</template>
