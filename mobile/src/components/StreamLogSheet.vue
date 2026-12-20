<script setup lang="ts">
import { AuAlert, AuDialog, AuLogView, type AuLogLine } from 'audhumla';
import { onBeforeUnmount, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';

import { streamLogs } from '../api/ws';

/** A service's log, live, while the sheet is open. */
const props = defineProps<{ target: string; name: string }>();
const open = defineModel<boolean>('open', { default: false });
const { t } = useI18n();

const lines = ref<AuLogLine[]>([]);
const wrap = ref(false);
const notice = ref<{ tone: 'warning' | 'danger'; text: string } | null>(null);
let stop: (() => void) | null = null;
let partial = '';

function start() {
  lines.value = [];
  notice.value = null;
  partial = '';
  stop = streamLogs(props.target, {
    onLog: (chunk) => {
      const parts = (partial + chunk).split('\n');
      partial = parts.pop() ?? '';
      if (parts.length)
        lines.value = [...lines.value, ...parts.map((text) => ({ text }))].slice(-5000);
    },
    onEnd: (reason) =>
      (notice.value = reason
        ? { tone: 'warning', text: t('services.logEnded', { reason }) }
        : null),
    onError: (error) =>
      (notice.value = { tone: 'danger', text: t('services.logError', { error }) }),
  });
}

watch(
  open,
  (value) => {
    stop?.();
    stop = null;
    if (value) start();
  },
  { immediate: true },
);
onBeforeUnmount(() => stop?.());
</script>

<template>
  <AuDialog
    v-model:open="open"
    :title="t('services.logsTitle', { name: props.name })"
    presentation="sheet"
    size="lg"
  >
    <div class="grid grid-cols-[minmax(0,1fr)] gap-3">
      <AuAlert v-if="notice" :tone="notice.tone">{{ notice.text }}</AuAlert>
      <AuLogView
        v-model:wrap="wrap"
        :lines="lines"
        :label="t('services.logsTitle', { name: props.name })"
        class="h-[65dvh]"
      />
    </div>
  </AuDialog>
</template>
