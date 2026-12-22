<script setup lang="ts">
import { Settings } from '@lucide/vue';
import { AuIconButton, AuPageHeader, AuStatusDot } from 'audhumla';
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
  <!-- Solid, not translucent: a blur under an animating sheet flickers in the Android WebView. -->
  <AuPageHeader
    class="bg-canvas backdrop-blur-none"
    inner-class="mx-auto h-14 w-full max-w-2xl gap-2 px-4 md:px-4 lg:px-4"
    :title="title"
    :back="Boolean(route.meta.child)"
    :back-label="t('common.back')"
    @back="back"
  >
    <template v-if="!route.meta.child" #leading>
      <img src="/icon.svg" alt="" class="size-7 rounded-ctl" />
    </template>
    <template #actions>
      <div class="flex items-center gap-3">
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
    </template>
  </AuPageHeader>
</template>
