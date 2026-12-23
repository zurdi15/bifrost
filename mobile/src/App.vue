<script setup lang="ts">
import { App as CapApp } from '@capacitor/app';
import { Bell, CircleArrowUp, Ellipsis, LayoutGrid, Server } from '@lucide/vue';
import {
  AuBottomNav,
  AuConfirmHost,
  AuToaster,
  provideAudhumlaLocale,
  type AuBottomNavItem,
} from 'audhumla';
import { computed, onMounted, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import { RouterLink, RouterView, useRoute, useRouter } from 'vue-router';

import AppHeader from './components/AppHeader.vue';
import LogSheet from './components/LogSheet.vue';
import { useScheme } from './composables/useScheme';
import { locale } from './i18n';
import { isAndroid, native, type PushPayload } from './native';
import { onDeepLink, type DeepLink } from './native/links';
import type { Tab } from './router';
import { useActions } from './stores/actions';
import { useInbox } from './stores/inbox';
import { useLive } from './stores/live';
import { usePush } from './stores/push';
import { useSession } from './stores/session';
import { useSnapshot } from './stores/snapshot';
import OnboardingView from './views/OnboardingView.vue';

const { t } = useI18n();
provideAudhumlaLocale(locale);
useScheme();

const session = useSession();
const inbox = useInbox();
const snapshot = useSnapshot();
const live = useLive();
const push = usePush();
const actions = useActions();
const route = useRoute();
const router = useRouter();

const SETUP_KEY = 'setup-done';
const setupDone = ref(false);
/** A hub from a `connect` link, for the onboarding to fill in. */
const offeredHub = ref<string | null>(null);
const showShell = computed(() => session.ready && session.signedIn && setupDone.value);

const nav = computed<AuBottomNavItem<Tab>[]>(() => [
  { value: 'panel', label: t('nav.panel'), icon: LayoutGrid, to: '/panel' },
  {
    value: 'inbox',
    label: t('nav.inbox'),
    icon: Bell,
    to: '/inbox',
    badge: inbox.unread || undefined,
    badgeLabel: t('inbox.unread'),
  },
  { value: 'nodes', label: t('nav.nodes'), icon: Server, to: '/nodes' },
  { value: 'updates', label: t('nav.updates'), icon: CircleArrowUp, to: '/updates' },
  { value: 'more', label: t('nav.more'), icon: Ellipsis, to: '/more' },
]);
const active = computed<Tab>(() => route.meta.tab ?? 'panel');

function onPayload(payload: PushPayload) {
  inbox.applyPush(payload);
}

async function bootstrap() {
  await Promise.all([inbox.restore(), snapshot.restore()]);
  const { items } = await native.drainReceived();
  for (const payload of items) inbox.applyPush(payload);
  void inbox.load();
  void snapshot.load();
  live.start();
  if (session.saved?.token) {
    void push.refresh().then(() => push.resync());
  }
}

async function handleLink(link: DeepLink) {
  if (link.kind === 'auth') {
    if (await session.finishLogin(link.code, link.error)) {
      // The onboarding goes on with notifications; a re-login after a revoke goes straight in.
      if (setupDone.value) await bootstrap();
    }
  } else if (link.kind === 'connect') {
    if (!session.signedIn) offeredHub.value = link.hub;
  } else if (link.kind === 'notification' && session.signedIn) {
    await router.push({
      path: `/inbox/${link.id}`,
      query: link.action ? { action: link.action } : {},
    });
  }
}

async function finishSetup() {
  setupDone.value = true;
  localStorage.setItem(SETUP_KEY, '1');
  await router.replace('/panel');
  await bootstrap();
}

async function signedOut() {
  live.stop();
  inbox.reset();
  snapshot.reset();
  setupDone.value = false;
  localStorage.removeItem(SETUP_KEY);
}

onMounted(async () => {
  await session.load();
  setupDone.value = localStorage.getItem(SETUP_KEY) === '1' && session.signedIn;
  await push.listen(onPayload);
  await onDeepLink((link) => void handleLink(link));
  if (showShell.value) await bootstrap();

  await CapApp.addListener('appStateChange', async ({ isActive }) => {
    if (!showShell.value) return;
    if (!isActive) {
      live.stop();
      return;
    }
    const { items } = await native.drainReceived();
    for (const payload of items) inbox.applyPush(payload);
    void inbox.load();
    void snapshot.load();
    live.start();
  });
  if (isAndroid) {
    await CapApp.addListener('backButton', ({ canGoBack }) => {
      if (canGoBack && route.name !== 'panel') router.back();
      else void CapApp.minimizeApp();
    });
  }
});

defineExpose({ signedOut });
</script>

<template>
  <div class="min-h-dvh bg-canvas text-ink">
    <OnboardingView
      v-if="session.ready && !showShell"
      :offered-hub="offeredHub"
      @done="finishSetup"
    />
    <template v-else-if="showShell">
      <AppHeader />
      <main class="au-dock-pb mx-auto w-full max-w-2xl">
        <RouterView v-slot="{ Component }">
          <component :is="Component" v-bind="route.name === 'settings' ? { onSignedOut: signedOut } : {}" />
        </RouterView>
      </main>
      <AuBottomNav :items="nav" :active="active" :as="RouterLink" :label="t('nav.label')" />
      <LogSheet
        v-if="actions.lastLog"
        :open="!!actions.lastLog"
        :title="t('actions.logTitle', { label: actions.lastLog.label })"
        :lines="actions.lastLog.log"
        @update:open="(open: boolean) => !open && (actions.lastLog = null)"
      />
    </template>
    <AuToaster />
    <AuConfirmHost />
  </div>
</template>
