<script setup lang="ts">
import { AuStatusDot } from 'audhumla';
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';

import { statusTone } from '@/tokens';

/** A node, card or route status as the app draws it: Audhumla's dot in the status's tone. */
const props = withDefaults(
  defineProps<{
    status: string;
    size?: 'sm' | 'md' | 'lg';
  }>(),
  { size: 'md' },
);

const { t } = useI18n();
const tone = computed(() => statusTone[props.status] ?? 'neutral');
const label = computed(() => t(`status.${props.status}`, props.status));
</script>

<template>
  <AuStatusDot :tone="tone" :size="size" :label="label" />
</template>
