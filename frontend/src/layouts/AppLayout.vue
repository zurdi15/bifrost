<script setup lang="ts">
import { computed, onMounted, onScopeDispose, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRoute } from 'vue-router';
import {
  mdiBellOutline,
  mdiCalendarClock,
  mdiHarddisk,
  mdiInboxOutline,
  mdiPackageVariantClosed,
  mdiPencilOutline,
  mdiRadar,
  mdiRouterNetwork,
  mdiServer,
  mdiTimelineClockOutline,
  mdiViewDashboardOutline,
} from '@mdi/js';

import ActionTray from '@/components/ActionTray.vue';
import ConnectionPill from '@/components/ConnectionPill.vue';
import OperatorPrompt from '@/components/OperatorPrompt.vue';
import TopbarWeather from '@/components/TopbarWeather.vue';
import IdentityMenu from '@/layouts/IdentityMenu.vue';
import NavMore, { type NavEntry } from '@/layouts/NavMore.vue';
import { LOCALES, persistLocale } from '@/i18n';
import BfIcon from '@/lib/primitives/BfIcon.vue';
import { useLayoutStore } from '@/stores/layout';
import { useLiveStore } from '@/stores/live';
import { useNotificationsStore } from '@/stores/notifications';
import { useUiStore } from '@/stores/ui';
import { useUpdatesStore } from '@/stores/updates';
import { formatClock } from '@/utils/format';

const { t, locale } = useI18n({ useScope: 'global' });
const live = useLiveStore();

// en ⇄ es (cycles, so adding a locale later costs nothing here).
function nextLocale(): void {
  const at = LOCALES.indexOf(locale.value as (typeof LOCALES)[number]);
  const next = LOCALES[(at + 1) % LOCALES.length];
  locale.value = next;
  persistLocale(next);
}
const ui = useUiStore();
const route = useRoute();

// Saved drag orders are needed by every view — load once here; so is the
// registry's verdict, which the nav wears as a badge.
const updates = useUpdatesStore();
const notifications = useNotificationsStore();
onMounted(() => {
  void useLayoutStore().load();
  void updates.load();
  void notifications.refreshUnread();
});

interface NavItem {
  to: string;
  key: string;
  icon: string;
  exact?: boolean;
  badge?: 'inbox' | 'updates';
  /** Where it sits: 'bar' = always visible, 'more' = behind ⋯. Per nav,
   * because the phone dock has room for half of what the topbar shows. */
  desk: 'bar' | 'more';
  dock: 'bar' | 'more';
}

// Ordered as each nav shows it. Daily sections stay in sight; the rest
// (often visited from a link anyway) live in the ⋯ menu.
const NAV: NavItem[] = [
  { to: '/', key: 'nav.dashboard', icon: mdiViewDashboardOutline, exact: true, desk: 'bar', dock: 'bar' },
  { to: '/nodes', key: 'nav.nodes', icon: mdiServer, desk: 'bar', dock: 'bar' },
  { to: '/storage', key: 'nav.storage', icon: mdiHarddisk, desk: 'bar', dock: 'more' },
  { to: '/jobs', key: 'nav.jobs', icon: mdiCalendarClock, desk: 'bar', dock: 'more' },
  { to: '/network', key: 'nav.tailnet', icon: mdiRadar, desk: 'bar', dock: 'more' },
  { to: '/inbox', key: 'nav.inbox', icon: mdiInboxOutline, badge: 'inbox', desk: 'bar', dock: 'bar' },
  { to: '/updates', key: 'nav.updates', icon: mdiPackageVariantClosed, badge: 'updates', desk: 'bar', dock: 'bar' },
  { to: '/gateway', key: 'nav.gateway', icon: mdiRouterNetwork, desk: 'more', dock: 'more' },
  { to: '/events', key: 'nav.events', icon: mdiTimelineClockOutline, desk: 'more', dock: 'more' },
  { to: '/settings', key: 'nav.settings', icon: mdiBellOutline, desk: 'more', dock: 'more' },
];

// Numbers on nav items: unread notifications, services with an update waiting.
const badgeFor = (item: NavItem): number => {
  if (item.badge === 'inbox') return notifications.unread;
  return item.badge === 'updates' ? updates.count : 0;
};

const isActive = (item: NavItem): boolean =>
  item.exact ? route.path === item.to : route.path.startsWith(item.to);

function split(where: 'desk' | 'dock') {
  return computed(() => {
    const bar = NAV.filter((item) => item[where] === 'bar');
    const more: NavEntry[] = NAV.filter((item) => item[where] === 'more').map((item) => ({
      to: item.to,
      key: item.key,
      icon: item.icon,
      badge: badgeFor(item),
    }));
    const moreActive = NAV.some((item) => item[where] === 'more' && isActive(item));
    // Drives the sliding pill (items are fixed-width); the ⋯ slot is last.
    const index = bar.findIndex(isActive);
    const active = moreActive ? bar.length : Math.max(index, 0);
    return { bar, more, moreActive, active, slots: bar.length + 1 };
  });
}
const desk = split('desk');
const dock = split('dock');

const now = ref(Math.floor(Date.now() / 1000));
const timer = setInterval(() => (now.value = Math.floor(Date.now() / 1000)), 1000);
onScopeDispose(() => clearInterval(timer));

const clock = computed(() => formatClock(now.value));
const hubDown = computed(() => live.connection !== 'live');
</script>

<template>
  <div class="app">
    <!-- The bridge: a single thin line of aurora. Frozen and desaturated when
         the hub connection is lost — the hairline IS the connection indicator. -->
    <div class="hairline" :class="{ frozen: hubDown }" aria-hidden="true" />

    <header class="topbar">
      <RouterLink to="/" class="wordmark" aria-label="bifrost">
        <img class="logo" src="/favicon.svg" alt="bifrost" width="22" height="22" />
      </RouterLink>
      <!-- Same language as the mobile dock: an icon cluster with a pill
           that glides to the active section. -->
      <nav class="nav" :style="{ '--i': desk.active }">
        <span class="nav-pill" aria-hidden="true" />
        <RouterLink
          v-for="item in desk.bar"
          :key="item.to"
          :to="item.to"
          class="nav-link bf-tip-bottom"
          :exact-active-class="item.exact ? 'active' : ''"
          :active-class="item.exact ? '' : 'active'"
          :data-bf-tip="t(item.key)"
          :aria-label="t(item.key)"
        >
          <BfIcon :path="item.icon" :size="19" />
          <span v-if="badgeFor(item) > 0" class="badge bf-metric bf-pop-in">{{ badgeFor(item) }}</span>
        </RouterLink>
        <NavMore :items="desk.more" :active="desk.moreActive" placement="down" :size="19" class="nav-more" />
      </nav>
      <div class="right">
        <button
          class="lang bf-tip-bl bf-metric"
          type="button"
          :data-bf-tip="t('nav.language')"
          :aria-label="t('nav.language')"
          @click="nextLocale"
        >
          {{ String(locale).toUpperCase() }}
        </button>
        <button
          class="edit-mode bf-tip-bl"
          :class="{ on: ui.editing }"
          type="button"
          :data-bf-tip="t('nav.edit')"
          :aria-label="t('nav.edit')"
          @click="ui.editing = !ui.editing"
        >
          <BfIcon :path="mdiPencilOutline" :size="14" />
        </button>
        <IdentityMenu />
        <ConnectionPill />
        <span class="clock bf-metric">{{ clock }}</span>
        <TopbarWeather />
      </div>
    </header>

    <main class="content">
      <slot />
    </main>

    <!-- Control plane chrome: the operator-key dialog and the action tray
         live with the shell so any view can start an action. -->
    <OperatorPrompt />
    <ActionTray />

    <!-- Mobile: the topbar nav collapses into a floating glass dock.
         Icons only; the label lives in aria/title. -->
    <nav
      class="dock"
      :style="{ '--i': dock.active, '--n': dock.slots }"
      :aria-label="t('nav.dashboard')"
    >
      <span class="dock-pill" aria-hidden="true" />
      <RouterLink
        v-for="item in dock.bar"
        :key="item.to"
        :to="item.to"
        class="dock-link"
        :exact-active-class="item.exact ? 'active' : ''"
        :active-class="item.exact ? '' : 'active'"
        :aria-label="t(item.key)"
        :title="t(item.key)"
      >
        <BfIcon :path="item.icon" :size="21" />
        <span v-if="badgeFor(item) > 0" class="badge bf-metric">{{ badgeFor(item) }}</span>
      </RouterLink>
      <NavMore :items="dock.more" :active="dock.moreActive" placement="up" :size="21" class="dock-more" />
    </nav>
  </div>
</template>

<style scoped>
.app {
  min-height: 100dvh;
  display: flex;
  flex-direction: column;
}
.hairline {
  view-transition-name: bf-hairline;
  position: sticky;
  top: 0;
  z-index: 10;
  height: 2px;
  background: var(--bf-aurora);
  background-size: 300% 100%;
  animation: bf-aurora-drift 24s linear infinite;
}
.hairline.frozen {
  animation-play-state: paused;
  filter: saturate(0.15) brightness(0.7);
  transition: filter var(--bf-dur-500);
}
/* Wordmark left, nav dead-center, status right. */
.topbar {
  view-transition-name: bf-topbar;
  /* Above the page, so the ⋯ menu floats over it. */
  position: relative;
  z-index: 11;
  display: grid;
  grid-template-columns: 1fr auto 1fr;
  align-items: center;
  padding: 0.9rem 1.5rem;
}
.wordmark {
  display: flex;
  align-items: center;
  gap: 0.55rem;
  width: fit-content;
  text-decoration: none;
}
.logo {
  display: block;
}
.nav {
  position: relative;
  display: flex;
  padding: 0.28rem;
  border: 1px solid var(--bf-line);
  border-radius: var(--bf-radius-pill);
  background: color-mix(in srgb, var(--bf-surface) 72%, transparent);
}
.nav-pill {
  position: absolute;
  top: 0.28rem;
  left: 0.28rem;
  width: 3rem;
  height: calc(100% - 0.56rem);
  border-radius: var(--bf-radius-pill);
  background: var(--bf-brand-tint);
  transform: translateX(calc(var(--i) * 3rem));
  transition: transform var(--bf-dur-300) var(--bf-ease-spring);
}
.nav-link {
  position: relative;
  z-index: 1;
  display: flex;
  align-items: center;
  justify-content: center;
  width: 3rem;
  height: 2.1rem;
  border-radius: var(--bf-radius-pill);
  text-decoration: none;
  color: var(--bf-ink-muted);
  transition: color var(--bf-dur-150);
}
.nav-link:hover {
  color: var(--bf-ink);
}
.nav-more {
  --more-w: 3rem;
  --more-h: 2.1rem;
}
.nav-link.active {
  color: var(--bf-brand);
}
/* Unread notifications / updates waiting: a small count on the icon's shoulder. */
.badge {
  position: absolute;
  top: 0.15rem;
  right: 0.45rem;
  min-width: 1rem;
  height: 1rem;
  padding: 0 0.28rem;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: var(--bf-radius-pill);
  background: var(--bf-brand);
  color: var(--bf-bg);
  font-size: 0.58rem;
  font-weight: 700;
  line-height: 1;
  pointer-events: none;
}
.right {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 0.9rem;
}
/* Language toggle: same quiet register as the edit button. */
.lang {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  height: 24px;
  padding: 0 0.3rem;
  border: 1px solid transparent;
  border-radius: var(--bf-radius-ctl);
  background: transparent;
  font-size: 0.62rem;
  font-weight: 600;
  letter-spacing: 0.08em;
  color: var(--bf-ink-faint);
  opacity: 0.6;
  cursor: pointer;
  transition:
    opacity var(--bf-dur-150),
    color var(--bf-dur-150);
}
.lang:hover {
  opacity: 1;
  color: var(--bf-ink);
}
/* Global edit mode: deliberately quiet until you need it. */
.edit-mode {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 24px;
  padding: 0;
  border: 1px solid transparent;
  border-radius: var(--bf-radius-ctl);
  background: transparent;
  color: var(--bf-ink-faint);
  opacity: 0.5;
  cursor: pointer;
  transition:
    opacity var(--bf-dur-150),
    color var(--bf-dur-150),
    border-color var(--bf-dur-150);
}
.edit-mode:hover {
  opacity: 1;
  color: var(--bf-ink);
}
.edit-mode.on {
  opacity: 1;
  color: var(--bf-brand);
  border-color: var(--bf-brand);
  background: var(--bf-brand-tint);
}
.clock {
  white-space: nowrap;
  font-size: 0.85rem;
  color: var(--bf-ink-secondary);
}
.content {
  flex: 1;
  padding: 0.5rem 1.5rem 2.5rem;
  /* Wide enough that the service grid breathes next to the nodes rail. */
  max-width: 1600px;
  width: 100%;
  margin: 0 auto;
  box-sizing: border-box;
}

/* ── mobile: floating glass dock ─────────────────────────────────────────── */
.dock {
  display: none;
}
@media (max-width: 720px) {
  .topbar {
    padding: 0.75rem 1rem;
    grid-template-columns: auto 1fr;
  }
  .nav {
    display: none;
  }
  .content {
    padding: 0.5rem 1rem calc(5.5rem + env(safe-area-inset-bottom));
  }
  .dock {
    /* Own view-transition group: hero morphs crossfade the page root, and
       without a name the dock would visibly repaint on every navigation. */
    view-transition-name: bf-dock;
    /* Items shrink so any count of tabs fits the narrowest phones; the pill
       shares the same vars so its slide always lands on the active icon. */
    --dock-item: min(2.9rem, calc((100vw - 3.5rem) / var(--n, 6)));
    --dock-gap: 0.15rem;
    position: fixed;
    bottom: calc(0.8rem + env(safe-area-inset-bottom));
    left: 50%;
    transform: translateX(-50%);
    z-index: 20;
    display: flex;
    gap: var(--dock-gap);
    padding: 0.3rem;
    border: 1px solid var(--bf-line);
    border-radius: var(--bf-radius-pill);
    background: color-mix(in srgb, var(--bf-surface) 72%, transparent);
    -webkit-backdrop-filter: blur(18px) saturate(1.4);
    backdrop-filter: blur(18px) saturate(1.4);
    box-shadow: var(--bf-shadow-lift);
  }
  .dock-pill {
    position: absolute;
    top: 0.3rem;
    left: 0.3rem;
    width: var(--dock-item);
    height: var(--dock-item);
    border-radius: var(--bf-radius-pill);
    background: var(--bf-brand-tint);
    transform: translateX(calc(var(--i) * (var(--dock-item) + var(--dock-gap))));
    transition: transform var(--bf-dur-300) var(--bf-ease-spring);
  }
  .dock-link {
    position: relative;
    z-index: 1;
    display: flex;
    align-items: center;
    justify-content: center;
    width: var(--dock-item);
    height: var(--dock-item);
    border-radius: var(--bf-radius-pill);
    text-decoration: none;
    color: var(--bf-ink-muted);
    transition: color var(--bf-dur-150);
  }
  .dock-link.active {
    color: var(--bf-brand);
  }
  .dock-more {
    --more-w: var(--dock-item);
    --more-h: var(--dock-item);
  }
}
</style>
