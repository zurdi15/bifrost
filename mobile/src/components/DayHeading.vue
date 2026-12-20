<script setup lang="ts">
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';

import { dayKey } from '../domain/inbox';
import { locale } from '../i18n';

const props = defineProps<{ day: string }>();
const { t } = useI18n();

const label = computed(() => {
  const now = Date.now() / 1000;
  if (props.day === dayKey(now)) return t('inbox.today');
  if (props.day === dayKey(now - 86_400)) return t('inbox.yesterday');
  const [y, m, d] = props.day.split('-').map(Number);
  return new Intl.DateTimeFormat(locale.value, {
    weekday: 'long',
    day: 'numeric',
    month: 'long',
  }).format(new Date(y ?? 1970, (m ?? 1) - 1, d ?? 1));
});
</script>

<template>
  <h2 class="au-caption sticky top-0 z-10 bg-canvas px-4 pt-4 pb-2">{{ label }}</h2>
</template>
