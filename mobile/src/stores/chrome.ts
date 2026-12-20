import { defineStore } from 'pinia';
import { ref } from 'vue';

/** What the header shows that only the screen knows: a detail screen's own title. */
export const useChrome = defineStore('chrome', () => {
  const title = ref<string | null>(null);
  return { title };
});
