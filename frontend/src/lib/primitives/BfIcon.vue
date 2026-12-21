<script setup lang="ts">
import type { Component } from 'vue';

/** A Lucide glyph at an exact pixel size, drawn with Audhumla's stroke (as the app's AuIcon). */
withDefaults(
  defineProps<{
    icon: Component;
    size?: number;
  }>(),
  { size: 18 },
);
</script>

<template>
  <component :is="icon" :size="size" :stroke-width="1.75" aria-hidden="true" class="bf-icon" />
</template>

<style scoped>
.bf-icon {
  flex-shrink: 0;
}
</style>
