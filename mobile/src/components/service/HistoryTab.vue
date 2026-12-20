<script setup lang="ts">
import { History } from '@lucide/vue';
import { AuButton, AuChip, AuEmptyState, AuListRow, AuSkeleton, type AuChipTone } from 'audhumla';
import { computed, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';

import { hub } from '../../api/hub';
import type { ActionInfo } from '../../api/types';
import { useWebT } from '../../lib/webI18n';
import { useActions } from '../../stores/actions';
import { useSnapshot } from '../../stores/snapshot';
import { formatDelta } from '../../utils/format';
import LogSheet from '../LogSheet.vue';

/** Every action that touched this service, newest first, with its log. */
const props = defineProps<{ target: string }>();
const { t } = useI18n();
const { tw, has } = useWebT();
const snapshot = useSnapshot();
const actions = useActions();

const rows = ref<ActionInfo[]>([]);
const loaded = ref(false);
async function load() {
  try {
    rows.value = await hub.listActions({ target: props.target, limit: 50 });
  } catch {
    rows.value = [];
  }
  loaded.value = true;
}
watch(() => props.target, load, { immediate: true });
// An action here finished, from this phone or anywhere: its row moved.
watch(
  () =>
    snapshot.feed.filter((e) => e.topic.startsWith('action.') && e.data.target === props.target)
      .length,
  load,
);
watch(() => actions.running.size, load);

const TONE: Record<string, AuChipTone> = {
  succeeded: 'success',
  queued: 'warning',
  running: 'accent',
  failed: 'danger',
};
const kindText = (kind: string) =>
  has(`actions.kind.${kind}`) ? tw(`actions.kind.${kind}`) : kind;
function duration(a: ActionInfo) {
  if (!a.started_at || !a.finished_at) return '';
  const s = Math.max(0, a.finished_at - a.started_at);
  return s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${s % 60}s`;
}
const ago = (ts: number) =>
  tw('drawer.version.ago', { t: formatDelta(Math.floor(Date.now() / 1000) - ts) });
const sub = (a: ActionInfo) =>
  [
    ago(a.created_at),
    duration(a),
    a.requested_by ? tw('actions.via', { who: a.requested_by }) : '',
    a.error ?? '',
  ]
    .filter(Boolean)
    .join(' · ');

const log = ref<{ title: string; text: string } | null>(null);
const logOpen = computed({ get: () => !!log.value, set: (v) => !v && (log.value = null) });
async function showLog(a: ActionInfo) {
  const text = a.log_bytes ? await hub.actionLog(a.id).catch(() => '') : '';
  log.value = { title: a.label || kindText(a.kind), text: text || tw('actions.noOutput') };
}
async function cancel(a: ActionInfo) {
  await hub.cancelAction(a.id).catch(() => undefined);
  void load();
}
</script>

<template>
  <div class="grid grid-cols-[minmax(0,1fr)] gap-2">
    <template v-if="!loaded"><AuSkeleton v-for="n in 4" :key="n" class="h-16" /></template>
    <AuEmptyState
      v-else-if="!rows.length"
      :icon="History"
      :title="tw('actions.empty')"
      class="py-12"
    />
    <AuListRow
      v-for="a in rows"
      :key="a.id"
      :label="a.label || kindText(a.kind)"
      :sublabel="sub(a)"
      @click="showLog(a)"
    >
      <template #trailing>
        <AuButton
          v-if="a.status === 'running' || a.status === 'queued'"
          size="sm"
          variant="ghost"
          tone="danger"
          @click.stop="cancel(a)"
        >
          {{ t('common.cancel') }}
        </AuButton>
        <AuChip size="sm" :tone="TONE[a.status] ?? 'neutral'">{{
          tw(`actions.status.${a.status}`)
        }}</AuChip>
      </template>
    </AuListRow>
    <LogSheet v-if="log" v-model:open="logOpen" :title="log.title" :lines="log.text" />
  </div>
</template>
