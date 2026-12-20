<script setup lang="ts">
import { Network, RefreshCw, Search } from '@lucide/vue';
import {
  AuAlert,
  AuButton,
  AuCard,
  AuChip,
  AuEmptyState,
  AuListRow,
  AuInput,
  AuSegmented,
  AuSkeleton,
  AuStatusDot,
} from 'audhumla';
import { computed, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';

import {
  fetchTailnet,
  refreshTailnet,
  type TailnetDevice,
  type TailnetEdge,
  type TailnetState,
} from '../api/tailnet';
import DeviceSheet from '../components/network/DeviceSheet.vue';
import NetworkMap from '../components/network/NetworkMap.vue';
import { locale } from '../i18n';
import { useWebT } from '../lib/webI18n';
import { useLive } from '../stores/live';
import { useSnapshot } from '../stores/snapshot';

/**
 * The network, as the web's Red: the tailnet with its ACL reachability when the hub has a
 * Tailscale key, and always Bifrost's own net (agents dial the hub, the hub probes endpoints).
 */
const { t } = useI18n();
const { tw } = useWebT();
const snapshot = useSnapshot();
const live = useLive();

const state = ref<TailnetState | null>(null);
const loaded = ref(false);
const refreshing = ref(false);
const error = ref('');
const selected = ref<string | null>(null);
const query = ref('');

async function load() {
  try {
    state.value = await fetchTailnet();
    error.value = '';
  } catch (e) {
    error.value = (e as Error).message;
  } finally {
    loaded.value = true;
  }
}
onMounted(load);
watch(() => snapshot.versions.tailnet, load);
async function resync() {
  if (refreshing.value) return;
  refreshing.value = true;
  try {
    state.value = await refreshTailnet();
  } catch (e) {
    error.value = (e as Error).message;
  } finally {
    refreshing.value = false;
  }
}

const HUB_ID = 'bifrost-hub';
const hasTailnet = computed(() => !!state.value?.configured && state.value.devices.length > 0);
const tab = ref<'fleet' | 'tailnet'>('fleet');
watch(tab, () => (selected.value = null));
const fleetMode = computed(() => !hasTailnet.value || tab.value === 'fleet');

function fleetDevice(
  partial: Partial<TailnetDevice> & { id: string; name: string },
): TailnetDevice {
  return {
    fqdn: '',
    hostname: partial.name,
    ips: [],
    os: '',
    user: '',
    tags: [],
    online: true,
    last_seen: 0,
    expires: 0,
    key_expiry_disabled: true,
    client_version: '',
    update_available: false,
    authorized: true,
    external: false,
    exit_node: false,
    routes: [],
    blocks_incoming: false,
    ...partial,
  };
}
const fleetDevices = computed<TailnetDevice[]>(() => [
  fleetDevice({ id: HUB_ID, name: 'bifrost', tags: ['hub'], online: live.state === 'live' }),
  ...snapshot.nodes.map((node) =>
    fleetDevice({
      id: node.uuid,
      name: node.name,
      os: node.os ?? '',
      tags: [node.kind],
      online: node.status === 'online',
      last_seen: node.last_seen ?? 0,
      client_version: node.agent_version ?? '',
    }),
  ),
]);
const fleetEdges = computed<TailnetEdge[]>(() =>
  snapshot.nodes.map((node) =>
    node.kind === 'endpoint'
      ? { src: HUB_ID, dst: node.uuid, ports: ['checks'] }
      : { src: node.uuid, dst: HUB_ID, ports: ['ws'] },
  ),
);
const devices = computed(() =>
  fleetMode.value ? fleetDevices.value : (state.value?.devices ?? []),
);
const edges = computed(() => (fleetMode.value ? fleetEdges.value : (state.value?.edges ?? [])));
const internet = computed(() => !fleetMode.value && !!state.value?.internet);
const online = computed(() => devices.value.filter((d) => d.online).length);
const selectedDevice = computed(() => devices.value.find((d) => d.id === selected.value) ?? null);
const unresolved = computed(() => state.value?.policy?.unresolved ?? []);
const syncClock = computed(() =>
  state.value && state.value.fetched_at > 0
    ? new Date(state.value.fetched_at * 1000).toLocaleTimeString(locale.value, {
        hour: '2-digit',
        minute: '2-digit',
      })
    : '—',
);

const needle = computed(() => query.value.trim().toLowerCase());
const match = (d: TailnetDevice) =>
  !needle.value ||
  [d.name, d.hostname, d.os, d.user, ...d.ips, ...d.tags].some((x) =>
    x.toLowerCase().includes(needle.value),
  );
const listed = computed(() =>
  [...devices.value]
    .filter(match)
    .sort((a, b) => Number(b.online) - Number(a.online) || a.name.localeCompare(b.name)),
);
const subtitle = (d: TailnetDevice) =>
  [d.ips[0], d.os, d.tags.join(' ')].filter(Boolean).join(' · ');
</script>

<template>
  <div class="grid grid-cols-[minmax(0,1fr)] gap-4 p-4 pb-8">
    <AuSkeleton v-if="!loaded" class="h-80" />
    <template v-else>
      <AuSegmented
        v-if="hasTailnet"
        v-model="tab"
        block
        :label="tw('tailnet.title')"
        :items="[
          { value: 'fleet', label: tw('tailnet.tabFleet') },
          { value: 'tailnet', label: tw('tailnet.tabTailnet') },
        ]"
      />
      <AuAlert v-else tone="info">{{ tw('tailnet.fleetTip') }}</AuAlert>
      <AuAlert v-if="error" tone="danger">{{ error }}</AuAlert>
      <AuAlert v-if="!fleetMode && state?.error" tone="warning">{{ state.error }}</AuAlert>

      <dl class="grid grid-cols-4 gap-2 text-center">
        <div class="grid gap-0.5">
          <dt class="au-caption">{{ tw('tailnet.hudNodes') }}</dt>
          <dd class="au-metric text-lg">{{ devices.length }}</dd>
        </div>
        <div class="grid gap-0.5">
          <dt class="au-caption">{{ tw('tailnet.hudOnline') }}</dt>
          <dd class="au-metric text-lg">{{ online }}</dd>
        </div>
        <div class="grid gap-0.5">
          <dt class="au-caption">{{ tw('tailnet.hudLinks') }}</dt>
          <dd class="au-metric text-lg">{{ edges.length }}</dd>
        </div>
        <div v-if="!fleetMode" class="grid gap-0.5">
          <dt class="au-caption">{{ tw('tailnet.hudSync') }}</dt>
          <dd class="au-metric text-lg">{{ syncClock }}</dd>
        </div>
      </dl>
      <div v-if="!fleetMode" class="flex flex-wrap items-center gap-2">
        <AuChip v-if="state?.source === 'fixture'" size="sm" tone="info">{{
          tw('tailnet.demo')
        }}</AuChip>
        <AuChip
          v-if="unresolved.length"
          size="sm"
          tone="warning"
          :title="tw('tailnet.partialTip', { list: unresolved.join(', ') })"
        >
          {{ tw('tailnet.partial') }}
        </AuChip>
        <span class="flex-1" />
        <AuButton
          size="sm"
          variant="ghost"
          :icon="RefreshCw"
          :loading="refreshing"
          @click="resync"
          >{{ tw('tailnet.resync') }}</AuButton
        >
      </div>

      <AuEmptyState
        v-if="!devices.length"
        :icon="Network"
        :title="tw('tailnet.empty')"
        class="py-12"
      />
      <template v-else>
        <AuCard class="p-2">
          <NetworkMap
            :devices="devices"
            :edges="edges"
            :internet="internet"
            :selected="selected"
            :match="match"
            :label="tw('tailnet.mapLabel')"
            @select="(id) => (selected = id)"
          />
        </AuCard>
        <AuInput
          v-model="query"
          type="search"
          clearable
          :aria-label="tw('tailnet.search')"
          :placeholder="tw('tailnet.searchPlaceholder')"
        >
          <template #leading><Search class="size-4 text-ink-muted" aria-hidden="true" /></template>
        </AuInput>
        <div class="grid grid-cols-[minmax(0,1fr)] gap-1.5">
          <AuListRow
            v-for="d in listed"
            :key="d.id"
            :label="d.name"
            :sublabel="subtitle(d)"
            chevron
            @click="selected = d.id"
          >
            <template #leading
              ><AuStatusDot
                :tone="d.online ? 'success' : 'neutral'"
                :label="d.online ? tw('tailnet.onlineState') : tw('tailnet.offline')"
            /></template>
          </AuListRow>
          <p v-if="!listed.length" class="text-sm text-ink-muted">{{ t('common.noMatch') }}</p>
        </div>
      </template>
    </template>
    <DeviceSheet
      :device="selectedDevice"
      :devices="devices"
      :edges="edges"
      @close="selected = null"
      @select="(id) => (selected = id)"
    />
  </div>
</template>
