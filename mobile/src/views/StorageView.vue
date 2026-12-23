<script setup lang="ts">
import { HardDrive } from '@lucide/vue';
import {
  AuCard,
  AuChip,
  AuEmptyState,
  AuProgress,
  AuPullToRefresh,
  AuSkeleton,
  type AuChipTone,
} from 'audhumla';
import { computed, onMounted, useTemplateRef, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { RouterLink } from 'vue-router';

import { hub } from '../api/hub';
import type { DiskInfo } from '../api/types';
import BackupsSummary from '../components/BackupsSummary.vue';
import { locale } from '../i18n';
import { bytes } from '../lib/format';
import { useWebT } from '../lib/webI18n';
import { useSnapshot } from '../stores/snapshot';

/** Every agent node's disks: SMART health per drive, then the filesystems it mounts. */
const { t } = useI18n();
const { tw } = useWebT();
const snapshot = useSnapshot();

const nodes = computed(() =>
  snapshot.nodes.filter((n) => n.kind === 'agent' || (snapshot.disks[n.uuid] ?? []).length > 0),
);
const all = computed(() => Object.values(snapshot.disks).flat());
const healthy = computed(() => all.value.filter((d) => d.smart_status === 'passed').length);

const backups = useTemplateRef('backups');
const refresh = () => Promise.all([snapshot.load(), backups.value?.load()]);

async function loadFs() {
  await Promise.all(
    nodes.value.map(async (n) => {
      if (snapshot.fs.has(n.uuid)) return;
      const mounts = await hub.nodeFs(n.uuid).catch(() => null);
      if (mounts) snapshot.fs.set(n.uuid, mounts);
    }),
  );
}
onMounted(loadFs);
watch(() => nodes.value.length, loadFs);

const preFail = (d: DiskInfo) => (d.realloc_sectors ?? 0) > 0 || (d.pending_sectors ?? 0) > 0;
function tone(d: DiskInfo): AuChipTone {
  if (d.smart_status === 'passed') return preFail(d) ? 'warning' : 'success';
  if (d.smart_status === 'failed') return 'danger';
  return 'neutral';
}
const status = (d: DiskInfo) =>
  d.smart_status === 'passed' && preFail(d) ? tw('storage.prefail') : (d.smart_status ?? 'unknown');
const fsTone = (used: number | null) =>
  used === null ? 'accent' : used >= 90 ? 'danger' : used >= 75 ? 'warning' : 'accent';
function facts(d: DiskInfo): string[] {
  const out: string[] = [];
  if (d.capacity_bytes) out.push(bytes(d.capacity_bytes, locale.value));
  if (d.temp_c !== null) out.push(`${d.temp_c} °C`);
  if (d.power_on_hours !== null)
    out.push(`${tw('storage.powerOn')} ${Math.round(d.power_on_hours / 24)} d`);
  if (d.wear_pct !== null) out.push(`${tw('storage.wear')} ${d.wear_pct}%`);
  if (d.realloc_sectors) out.push(`realloc ${d.realloc_sectors}`);
  if (d.pending_sectors) out.push(`pending ${d.pending_sectors}`);
  return out;
}
</script>

<template>
  <AuPullToRefresh
    class="app-fill"
    @refresh="refresh"
  >
    <div class="grid grid-cols-[minmax(0,1fr)] gap-4 p-4 pb-8">
      <BackupsSummary ref="backups" />
      <p v-if="all.length" class="au-metric text-sm text-ink-muted">
        {{ tw('storage.count', { ok: healthy, total: all.length }) }}
      </p>
      <AuSkeleton v-if="snapshot.loading && !snapshot.snapshot" class="h-40" />
      <AuEmptyState
        v-else-if="!nodes.length"
        :icon="HardDrive"
        :title="tw('storage.empty')"
        class="py-16"
      />
      <AuCard v-for="node in nodes" :key="node.uuid">
        <RouterLink :to="`/nodes/${node.uuid}`" class="font-display text-base">{{
          node.name
        }}</RouterLink>
        <ul
          v-if="(snapshot.disks[node.uuid] ?? []).length"
          class="mt-3 grid grid-cols-[minmax(0,1fr)] gap-3"
        >
          <li v-for="d in snapshot.disks[node.uuid]" :key="d.serial || d.device" class="grid gap-1">
            <div class="flex items-center gap-2">
              <span class="au-metric text-sm">{{ d.device }}</span>
              <AuChip v-if="d.kind" size="sm" class="au-metric">{{ d.kind }}</AuChip>
              <span class="flex-1" />
              <AuChip size="sm" :tone="tone(d)" dot>{{ status(d) }}</AuChip>
            </div>
            <span v-if="d.model" class="truncate text-xs text-ink-muted"
              >{{ d.model
              }}<template v-if="d.serial">
                · <span class="au-metric">{{ d.serial }}</span></template
              ></span
            >
            <span class="au-metric text-xs text-ink-muted">{{ facts(d).join(' · ') }}</span>
          </li>
        </ul>
        <p v-else-if="node.kind === 'agent'" class="mt-2 text-xs text-ink-muted">
          {{ tw('storage.noSmart') }}
        </p>
        <ul
          v-if="snapshot.fs.get(node.uuid)?.length"
          class="mt-4 grid grid-cols-[minmax(0,1fr)] gap-3 border-t border-line pt-3"
        >
          <li v-for="m in snapshot.fs.get(node.uuid)" :key="m.mountpoint" class="grid gap-1">
            <div class="flex items-center gap-2 text-sm">
              <span class="au-metric min-w-0 flex-1 truncate">{{ m.mountpoint }}</span>
              <AuChip v-if="m.stale" size="sm" tone="warning">{{ t('nodes.stale') }}</AuChip>
              <span class="au-metric shrink-0 text-xs text-ink-muted"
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
    </div>
  </AuPullToRefresh>
</template>
