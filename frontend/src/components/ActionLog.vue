<script setup lang="ts">
import { nextTick, onBeforeUnmount, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';

import type { ActionStatus } from '@/api/types';
import { useControlStore } from '@/stores/control';

// Live log of one action: the hub replays what it buffered, then streams
// chunks until the terminal status frame. Text only — no ANSI, no xterm.
const props = defineProps<{ id: number }>();

const { t } = useI18n();
const control = useControlStore();

const MAX_CHARS = 200_000;

const text = ref('');
const status = ref<ActionStatus | null>(null);
const pre = ref<HTMLPreElement | null>(null);
let stop: (() => void) | null = null;

function scrollDown(): void {
  void nextTick(() => {
    if (pre.value) pre.value.scrollTop = pre.value.scrollHeight;
  });
}

function subscribe(): void {
  stop?.();
  text.value = '';
  status.value = null;
  stop = control.subscribeLog(
    props.id,
    (chunk) => {
      text.value = (text.value + chunk).slice(-MAX_CHARS);
      scrollDown();
    },
    (final) => {
      status.value = final;
      scrollDown();
    },
  );
}

watch(() => props.id, subscribe, { immediate: true });
onBeforeUnmount(() => stop?.());
</script>

<template>
  <div class="action-log">
    <pre ref="pre" class="out bf-metric">{{ text || t('actions.noOutput') }}</pre>
    <span v-if="status" class="end bf-metric" :class="status">{{ t(`actions.status.${status}`) }}</span>
  </div>
</template>

<style scoped>
.action-log {
  display: flex;
  flex-direction: column;
  gap: 0.25rem;
  animation: bf-fade-in var(--bf-dur-150) both;
}
.out {
  margin: 0;
  max-height: 14rem;
  overflow: auto;
  padding: 0.5rem 0.6rem;
  border: 1px solid var(--bf-line);
  border-radius: var(--bf-radius-ctl);
  background: var(--bf-surface-sunken);
  font-size: 0.68rem;
  line-height: 1.45;
  color: var(--bf-ink-secondary);
  white-space: pre-wrap;
  word-break: break-word;
}
.end {
  align-self: flex-end;
  font-size: 0.64rem;
  color: var(--bf-ink-faint);
}
.end.failed {
  color: var(--bf-status-down);
}
.end.succeeded {
  color: var(--bf-status-up);
}
</style>
