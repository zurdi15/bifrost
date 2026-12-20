<script setup lang="ts">
import { AuChip, AuDialog, AuListRow, AuStatusDot } from 'audhumla';
import { computed } from 'vue';

import { INTERNET_ID, type TailnetDevice, type TailnetEdge } from '../../api/tailnet';
import { useWebT } from '../../lib/webI18n';
import { formatDelta } from '../../utils/format';

/** One device's dossier: what it is, and who it reaches and is reached by under the ACL. */
const props = defineProps<{
  device: TailnetDevice | null;
  devices: TailnetDevice[];
  edges: TailnetEdge[];
}>();
const emit = defineEmits<{ close: []; select: [id: string] }>();
const { tw } = useWebT();
const open = computed({ get: () => !!props.device, set: (v) => !v && emit('close') });

const now = Math.floor(Date.now() / 1000);
const byId = computed(() => new Map(props.devices.map((d) => [d.id, d])));
interface Row {
  id: string;
  name: string;
  online: boolean | null;
  ports: string[];
  internet: boolean;
}
function toRow(id: string, ports: string[]): Row {
  if (id === INTERNET_ID)
    return { id, name: tw('tailnet.internet'), online: null, ports, internet: true };
  const peer = byId.value.get(id);
  return { id, name: peer?.name ?? id, online: peer?.online ?? null, ports, internet: false };
}
const sorted = (rows: Row[]) =>
  rows.sort((a, b) => Number(a.internet) - Number(b.internet) || a.name.localeCompare(b.name));
const reaches = computed(() =>
  sorted(props.edges.filter((e) => e.src === props.device?.id).map((e) => toRow(e.dst, e.ports))),
);
const reachedBy = computed(() =>
  sorted(props.edges.filter((e) => e.dst === props.device?.id).map((e) => toRow(e.src, e.ports))),
);
const stateText = computed(() => {
  const d = props.device;
  if (!d) return '';
  if (d.online) return tw('tailnet.onlineState');
  if (!d.last_seen) return tw('tailnet.offline');
  return tw('tailnet.lastSeenAgo', { t: formatDelta(now - d.last_seen) });
});
const keyText = computed(() => {
  const d = props.device;
  if (!d || d.key_expiry_disabled || !d.expires) return tw('tailnet.keyNever');
  const left = d.expires - now;
  return left <= 0
    ? tw('tailnet.keyExpired')
    : tw('tailnet.keyExpiresIn', { t: formatDelta(left) });
});
const keyWarn = computed(() => {
  const d = props.device;
  return !!d && !d.key_expiry_disabled && d.expires > 0 && d.expires - now < 14 * 86400;
});
const ports = (list: string[]) =>
  list.map((p) => (p === '*' ? tw('tailnet.anyPort') : p)).join(', ');
const facts = computed(() => {
  const d = props.device;
  if (!d) return [];
  return [
    { key: 'factState', value: stateText.value },
    { key: 'factAddresses', value: d.ips.join('  ') || '—', mono: true },
    { key: 'factOs', value: d.os || '—' },
    { key: 'factOwner', value: d.user || '—' },
    { key: 'factClient', value: d.client_version || '—', mono: true },
    { key: 'factKey', value: keyText.value, warn: keyWarn.value },
    ...(d.routes.length ? [{ key: 'factRoutes', value: d.routes.join('  '), mono: true }] : []),
  ];
});
</script>

<template>
  <AuDialog
    v-if="device"
    v-model:open="open"
    :title="device.name"
    :description="device.fqdn || undefined"
    presentation="sheet"
    size="lg"
  >
    <div class="grid grid-cols-[minmax(0,1fr)] gap-5">
      <div class="flex flex-wrap gap-1.5">
        <AuChip v-for="tag in device.tags" :key="tag" size="sm" class="au-metric">{{ tag }}</AuChip>
        <AuChip v-if="device.exit_node" size="sm" tone="info">{{ tw('tailnet.exitNode') }}</AuChip>
        <AuChip v-if="device.external" size="sm">{{ tw('tailnet.external') }}</AuChip>
        <AuChip v-if="device.blocks_incoming" size="sm" tone="warning">{{
          tw('tailnet.shieldsUp')
        }}</AuChip>
        <AuChip v-if="device.update_available" size="sm" tone="info">{{
          tw('tailnet.update')
        }}</AuChip>
      </div>
      <dl class="grid grid-cols-[minmax(0,1fr)] gap-2.5 text-sm">
        <div v-for="f in facts" :key="f.key" class="grid gap-0.5">
          <dt class="au-caption">{{ tw(`tailnet.${f.key}`) }}</dt>
          <dd :class="[f.mono && 'au-metric break-all', f.warn && 'text-warning']">
            {{ f.value }}
          </dd>
        </div>
      </dl>
      <section class="grid grid-cols-[minmax(0,1fr)] gap-1.5">
        <h3 class="au-caption">{{ tw('tailnet.canReach') }} · {{ reaches.length }}</h3>
        <p v-if="!reaches.length" class="text-sm text-ink-muted">{{ tw('tailnet.noAccessOut') }}</p>
        <AuListRow
          v-for="r in reaches"
          :key="r.id"
          :label="r.name"
          :sublabel="ports(r.ports)"
          :chevron="!r.internet"
          @click="!r.internet && emit('select', r.id)"
        >
          <template #leading
            ><AuStatusDot
              :tone="r.online === null ? 'info' : r.online ? 'success' : 'neutral'"
              :label="r.name"
          /></template>
        </AuListRow>
      </section>
      <section class="grid grid-cols-[minmax(0,1fr)] gap-1.5">
        <h3 class="au-caption">{{ tw('tailnet.visibleFrom') }} · {{ reachedBy.length }}</h3>
        <p v-if="!reachedBy.length" class="text-sm text-ink-muted">
          {{ tw('tailnet.noAccessIn') }}
        </p>
        <AuListRow
          v-for="r in reachedBy"
          :key="r.id"
          :label="r.name"
          :sublabel="ports(r.ports)"
          :chevron="!r.internet"
          @click="!r.internet && emit('select', r.id)"
        >
          <template #leading
            ><AuStatusDot
              :tone="r.online === null ? 'info' : r.online ? 'success' : 'neutral'"
              :label="r.name"
          /></template>
        </AuListRow>
      </section>
    </div>
  </AuDialog>
</template>
