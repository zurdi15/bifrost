<script setup lang="ts">
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';

import type { UpdatePolicy, UpdateTrack } from '@/api/types';
import { useUpdatesStore } from '@/stores/updates';
import { UPDATE_TRACKS } from '@/utils/updates';

// One select that edits a subject's update policy (docs/control-plane.md,
// F11). A service can fall back to the global default ("inherited"); the
// default itself (`*`) cannot.
const props = withDefaults(
  defineProps<{ subject: string; policy: UpdatePolicy; disabled?: boolean }>(),
  { disabled: false },
);
const { t } = useI18n();
const updates = useUpdatesStore();

const isDefault = computed(() => props.subject === '*');
// '' stands for "inherited" — the select value the hub knows nothing about.
const value = computed(() => (props.policy.inherited && !isDefault.value ? '' : props.policy.track));

function onChange(event: Event): void {
  const next = (event.target as HTMLSelectElement).value;
  void updates.setPolicy(props.subject, next === '' ? null : (next as UpdateTrack));
}
</script>

<template>
  <select
    class="policy bf-metric"
    :class="{ inherited: value === '' }"
    :value="value"
    :disabled="disabled"
    :aria-label="t('updates.policy')"
    @change="onChange"
  >
    <option v-if="!isDefault" value="">
      {{ t('updates.inheritedAs', { track: t(`updates.track.${policy.track}`) }) }}
    </option>
    <option v-for="track in UPDATE_TRACKS" :key="track" :value="track">
      {{ t(`updates.track.${track}`) }}
    </option>
  </select>
</template>

<style scoped>
.policy {
  height: 26px;
  padding: 0 0.45rem;
  border: 1px solid var(--bf-line-strong);
  border-radius: var(--bf-radius-ctl);
  background: var(--bf-surface-sunken);
  color: var(--bf-ink);
  font-size: 0.72rem;
  cursor: pointer;
  transition: border-color var(--bf-dur-150);
}
.policy:hover:not(:disabled) {
  border-color: var(--bf-line-hover);
}
.policy:focus-visible {
  outline: none;
  box-shadow: var(--bf-focus);
}
.policy:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
.policy.inherited {
  color: var(--bf-ink-muted);
}
</style>
