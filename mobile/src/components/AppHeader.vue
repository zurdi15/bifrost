<script setup lang="ts">
import { Settings } from '@lucide/vue';
import { AuIconButton, AuStatusDot } from 'audhumla';
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';
import { RouterLink } from 'vue-router';

import type { Section } from '../router';
import { useLive } from '../stores/live';

const props = defineProps<{ section: Section }>();
const { t } = useI18n();
const live = useLive();

const tone = computed(() =>
  live.state === 'live' ? 'success' : live.state === 'offline' ? 'danger' : 'warning',
);
</script>

<template>
  <header class="au-safe-top sticky top-0 z-nav border-b border-line bg-canvas">
    <div class="mx-auto flex h-14 w-full max-w-2xl items-center gap-3 px-4">
      <img src="/icon.svg" alt="" class="size-7 rounded-ctl" />
      <h1 class="min-w-0 flex-1 truncate font-display text-lg">
        {{ t(`titles.${props.section}`) }}
      </h1>
      <div id="header-actions" class="flex items-center" />
      <AuStatusDot
        :tone="tone"
        :live="live.state === 'connecting' || live.state === 'reconnecting'"
        :label="t(`live.${live.state}`)"
      />
      <AuIconButton
        v-if="props.section !== 'settings'"
        :as="RouterLink"
        to="/settings"
        :icon="Settings"
        :label="t('nav.settings')"
        variant="ghost"
      />
    </div>
  </header>
</template>
