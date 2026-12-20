<script setup lang="ts">
import { AuAutoComplete } from 'audhumla';
import { ref } from 'vue';

/** Free text with suggestions, the web's <datalist>: what is typed filters what is known. */
const props = defineProps<{ options: string[] }>();
const model = defineModel<string>({ default: '' });
const shown = ref<string[]>([]);
function search(query: string) {
  const needle = query.trim().toLowerCase();
  shown.value = props.options
    .filter((o) => o.toLowerCase().includes(needle) && o !== query)
    .slice(0, 20);
}
</script>

<template>
  <AuAutoComplete
    v-model="model"
    :suggestions="shown"
    :item-label="(o: string) => o"
    :min-length="0"
    dropdown
    autocapitalize="off"
    spellcheck="false"
    @search="search"
  />
</template>
