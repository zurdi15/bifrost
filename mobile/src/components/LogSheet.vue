<script setup lang="ts">
import { AuDialog, AuLogView, type AuLogLine } from 'audhumla';
import { computed, ref } from 'vue';

/** A finished action's log, or any text, in the log view. */
const props = defineProps<{ title: string; lines: string | AuLogLine[] }>();
const open = defineModel<boolean>('open', { default: false });
const wrap = ref(true);

const parsed = computed<AuLogLine[]>(() =>
  typeof props.lines === 'string'
    ? props.lines
        .replace(/\n$/, '')
        .split('\n')
        .map((text) => ({ text }))
    : props.lines,
);
</script>

<template>
  <AuDialog v-model:open="open" :title="props.title" presentation="sheet" size="lg">
    <AuLogView v-model:wrap="wrap" :lines="parsed" :label="props.title" class="h-[60dvh]" />
  </AuDialog>
</template>
