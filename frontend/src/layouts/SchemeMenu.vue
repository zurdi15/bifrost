<script setup lang="ts">
import { AuMenu, type AuMenuEntry } from 'audhumla';
import { Monitor, Moon, Sun } from '@lucide/vue';
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';

import BfIcon from '@/components/BfIcon.vue';
import { useScheme } from '@/composables/useScheme';

// Dark, light or the system's, in the topbar's quiet register.
const { t } = useI18n();
const { preference, scheme, setPreference } = useScheme();

const items = computed<AuMenuEntry[]>(() =>
  ([['dark', Moon], ['light', Sun], ['system', Monitor]] as const).map(([value, icon]) => ({
    label: t(`scheme.${value}`),
    icon,
    checked: preference.value === value,
    onSelect: () => setPreference(value),
  })),
);
</script>

<template>
  <AuMenu :items="items" :title="t('scheme.title')" align="end">
    <template #trigger>
      <button class="scheme bf-tip-bl" type="button" :data-bf-tip="t('scheme.title')" :aria-label="t('scheme.title')">
        <BfIcon :icon="scheme === 'light' ? Sun : Moon" :size="14" />
      </button>
    </template>
  </AuMenu>
</template>

<style scoped>
.scheme {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 24px;
  padding: 0;
  border: 1px solid transparent;
  border-radius: var(--bf-radius-ctl);
  background: transparent;
  color: var(--bf-ink-faint);
  opacity: 0.6;
  cursor: pointer;
  transition:
    opacity var(--bf-dur-150),
    color var(--bf-dur-150);
}
.scheme:hover {
  opacity: 1;
  color: var(--bf-ink);
}
</style>
