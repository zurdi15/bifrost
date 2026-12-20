<script setup lang="ts">
import { ArrowLeft, Settings } from '@lucide/vue';
import { AuIconButton, AuStatusDot } from 'audhumla';
import { computed, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { RouterLink, useRoute, useRouter } from 'vue-router';

import { useChrome } from '../stores/chrome';
import { useLive } from '../stores/live';

const { t } = useI18n();
const live = useLive();
const chrome = useChrome();
const route = useRoute();
const router = useRouter();

// A detail screen names itself once it knows what it shows; leaving it clears the name.
watch(
  () => route.fullPath,
  () => (chrome.title = null),
);
const title = computed(() => chrome.title ?? (route.meta.title ? t(route.meta.title) : ''));

const tone = computed(() =>
  live.state === 'live' ? 'success' : live.state === 'offline' ? 'danger' : 'warning',
);

function back() {
  if (window.history.state?.back) router.back();
  else void router.push(route.meta.tab === 'more' ? '/more' : `/${route.meta.tab}`);
}
</script>

<template>
  <header class="au-safe-top sticky top-0 z-nav border-b border-line bg-canvas">
    <div class="mx-auto flex h-14 w-full max-w-2xl items-center gap-3 px-4">
      <AuIconButton
        v-if="route.meta.child"
        :icon="ArrowLeft"
        :label="t('common.back')"
        variant="ghost"
        class="-ms-2"
        @click="back"
      />
      <img v-else src="/icon.svg" alt="" class="size-7 rounded-ctl" />
      <h1 class="min-w-0 flex-1 truncate font-display text-lg">{{ title }}</h1>
      <div id="header-actions" class="flex items-center" />
      <AuStatusDot
        :tone="tone"
        :live="live.state === 'connecting' || live.state === 'reconnecting'"
        :label="t(`live.${live.state}`)"
      />
      <AuIconButton
        v-if="route.name !== 'settings'"
        :as="RouterLink"
        to="/settings"
        :icon="Settings"
        :label="t('nav.settings')"
        variant="ghost"
      />
    </div>
  </header>
</template>
