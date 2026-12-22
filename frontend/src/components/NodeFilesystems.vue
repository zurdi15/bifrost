<script setup lang="ts">
import { AuCard, AuChip, AuProgress } from 'audhumla';
import { computed, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';

import { api } from '@/api/client';
import type { FsMount } from '@/api/types';
import { useLiveStore } from '@/stores/live';
import { formatBytes } from '@/utils/format';

const props = withDefaults(defineProps<{ uuid: string; heading?: boolean }>(), {
  heading: true,
});

const { t } = useI18n();
const live = useLiveStore();

const mounts = ref<FsMount[]>([]);

onMounted(async () => {
  try {
    mounts.value = await api.nodeFs(props.uuid);
  } catch {
    /* node without fs data yet */
  }
});

// As the app's disks: accent, warning from 75 %, danger from 90 %.
const fsTone = (used: number | null) =>
  used === null ? 'accent' : used >= 90 ? 'danger' : used >= 75 ? 'warning' : 'accent';

const liveMounts = computed(() => live.fs.get(props.uuid));
watch(liveMounts, (next) => {
  if (next) mounts.value = next;
});
</script>

<template>
  <section v-if="mounts.length > 0" class="filesystems">
    <h2 v-if="props.heading" class="title">{{ t('detail.filesystems') }}</h2>
    <AuCard class="list" padding="none">
      <div v-for="mount in mounts" :key="mount.mountpoint" class="row">
        <div class="line">
          <span class="mountpoint bf-metric">{{ mount.mountpoint }}</span>
          <AuChip size="sm" v-if="mount.fstype" tone="neutral">{{ mount.fstype }}</AuChip>
          <AuChip size="sm" v-if="mount.stale" tone="warning">{{ t('detail.stale') }}</AuChip>
          <span v-if="!mount.stale" class="usage bf-metric">
            {{ formatBytes(mount.used_bytes ?? 0) }} / {{ formatBytes(mount.total_bytes ?? 0) }}
            <strong>{{ mount.used_pct?.toFixed(0) }}%</strong>
          </span>
        </div>
        <AuProgress
          v-if="!mount.stale"
          :value="mount.used_pct ?? 0"
          :tone="fsTone(mount.used_pct)"
          size="sm"
          :label="mount.mountpoint"
        />
      </div>
    </AuCard>
  </section>
</template>

<style scoped>
.filesystems {
  margin-top: 2rem;
}
.title {
  margin: 0 0 1rem;
  font-size: 0.85rem;
  font-weight: 650;
  text-transform: uppercase;
  letter-spacing: 0.14em;
  color: var(--bf-ink-secondary);
}
.list {
  display: flex;
  flex-direction: column;
}
.row {
  padding: 0.8rem 1rem;
  display: flex;
  flex-direction: column;
  gap: 0.5rem;
}
.row + .row {
  border-top: 1px solid var(--bf-line);
}
.line {
  display: flex;
  align-items: center;
  gap: 0.6rem;
  flex-wrap: wrap;
}
.mountpoint {
  font-size: 0.82rem;
  color: var(--bf-ink-strong);
  font-weight: 600;
}
.usage {
  margin-left: auto;
  font-size: 0.75rem;
  color: var(--bf-ink-secondary);
}
.usage strong {
  color: var(--bf-ink-strong);
  margin-left: 0.4em;
}
</style>
