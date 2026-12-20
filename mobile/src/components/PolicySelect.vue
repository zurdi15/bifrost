<script setup lang="ts">
import { AuSelect } from 'audhumla';
import { computed } from 'vue';

import type { UpdatePolicy, UpdateTrack } from '../api/types';
import { useWebT } from '../lib/webI18n';
import { useUpdates } from '../stores/updates';
import { UPDATE_TRACKS } from '../utils/updates';

/** How far a service (or `*`, the default) may be proposed to move; '' inherits the default. */
const props = withDefaults(
  defineProps<{ subject: string; policy: UpdatePolicy; disabled?: boolean }>(),
  {
    disabled: false,
  },
);
const { tw } = useWebT();
const updates = useUpdates();
const isDefault = computed(() => props.subject === '*');
const value = computed<string>({
  get: () => (props.policy.inherited && !isDefault.value ? '' : props.policy.track),
  set: (next) => void updates.setPolicy(props.subject, next === '' ? null : (next as UpdateTrack)),
});
const items = computed<{ value: string; label: string }[]>(() => [
  ...(isDefault.value
    ? []
    : [
        {
          value: '',
          label: tw('updates.inheritedAs', { track: tw(`updates.track.${props.policy.track}`) }),
        },
      ]),
  ...UPDATE_TRACKS.map((track) => ({ value: track, label: tw(`updates.track.${track}`) })),
]);
</script>

<template>
  <AuSelect v-model="value" :items="items" :label="tw('updates.policy')" :disabled="disabled" />
</template>
