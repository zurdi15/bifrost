<script setup lang="ts">
import { AuSelect } from 'audhumla';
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
const value = computed<string>(() => (props.policy.inherited && !isDefault.value ? '' : props.policy.track));

const items = computed(() => [
  ...(isDefault.value
    ? []
    : [{ value: '', label: t('updates.inheritedAs', { track: t(`updates.track.${props.policy.track}`) }) }]),
  ...UPDATE_TRACKS.map((track) => ({ value: track as string, label: t(`updates.track.${track}`) })),
]);

function onChange(next: string | undefined): void {
  if (next === undefined || next === value.value) return;
  void updates.setPolicy(props.subject, next === '' ? null : (next as UpdateTrack));
}
</script>

<template>
  <AuSelect
    size="sm"
    class="bf-metric w-auto"
    :class="{ 'text-ink-muted': value === '' }"
    :model-value="value"
    :items="items"
    :disabled="disabled"
    :label="t('updates.policy')"
    @update:model-value="onChange"
  />
</template>
