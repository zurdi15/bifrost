<script setup lang="ts">
import { computed } from 'vue';

/** A file, read-only, with line numbers; one line may be marked (the image the version points at). */
const props = withDefaults(
  defineProps<{ text: string; highlight?: number | null; label: string }>(),
  {
    highlight: null,
  },
);
const lines = computed(() => (props.text ? props.text.replace(/\n$/, '').split('\n') : []));
</script>

<template>
  <pre
    :aria-label="label"
    tabindex="0"
    class="au-metric max-h-[60dvh] overflow-auto rounded-ctl bg-surface-sunken py-2 text-xs leading-5"
  ><code class="grid min-w-max"><span
    v-for="(line, i) in lines"
    :key="i"
    :class="['grid grid-cols-[3rem_auto] pe-3', highlight === i + 1 && 'bg-accent-subtle']"
  ><span class="select-none pe-3 text-end text-ink-faint">{{ i + 1 }}</span><span>{{ line || ' ' }}</span></span></code></pre>
</template>
