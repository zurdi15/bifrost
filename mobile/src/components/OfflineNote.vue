<script setup lang="ts">
import { WifiOff } from '@lucide/vue';
import { AuAlert, AuRelativeTime } from 'audhumla';
import { useI18n } from 'vue-i18n';

/** Shown over a list that comes from the cache because the hub is out of reach. */
const props = defineProps<{ fetchedAt: number | null }>();
const { t } = useI18n();
</script>

<template>
  <AuAlert tone="warning" :icon="WifiOff" :title="t('errors.offline')">
    <i18n-t v-if="props.fetchedAt" keypath="errors.cachedAge" tag="span">
      <template #age><AuRelativeTime :value="props.fetchedAt" /></template>
    </i18n-t>
  </AuAlert>
</template>
