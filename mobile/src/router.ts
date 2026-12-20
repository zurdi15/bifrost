import { createRouter, createWebHistory } from 'vue-router';

import ArgoView from './views/ArgoView.vue';
import InboxView from './views/InboxView.vue';
import NodesView from './views/NodesView.vue';
import PanelView from './views/PanelView.vue';
import SettingsView from './views/SettingsView.vue';
import UpdatesView from './views/UpdatesView.vue';

/** The bottom bar's five tabs; every other screen belongs to one of them. */
export type Tab = 'panel' | 'inbox' | 'nodes' | 'updates' | 'more';

declare module 'vue-router' {
  interface RouteMeta {
    tab: Tab;
    /** i18n key of the header title; a detail screen sets its own through useChrome. */
    title?: string;
    /** A screen under its tab: the header shows a back arrow instead of the logo. */
    child?: boolean;
  }
}

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', redirect: '/panel' },
    {
      path: '/panel',
      name: 'panel',
      component: PanelView,
      meta: { tab: 'panel', title: 'titles.panel' },
    },
    {
      path: '/services/new',
      name: 'new-service',
      component: () => import('./views/NewServiceView.vue'),
      meta: { tab: 'panel', title: 'titles.newService', child: true },
    },
    {
      path: '/services/:target',
      name: 'service',
      component: () => import('./views/ServiceView.vue'),
      props: (route) => ({ target: String(route.params.target) }),
      meta: { tab: 'panel', child: true },
    },
    {
      path: '/inbox/:id(\\d+)?',
      name: 'inbox',
      component: InboxView,
      props: (route) => ({
        id: route.params.id ? Number(route.params.id) : null,
        action: typeof route.query.action === 'string' ? route.query.action : null,
      }),
      meta: { tab: 'inbox', title: 'titles.inbox' },
    },
    {
      path: '/nodes',
      name: 'nodes',
      component: NodesView,
      meta: { tab: 'nodes', title: 'titles.nodes' },
    },
    {
      path: '/nodes/:uuid',
      name: 'node',
      component: () => import('./views/NodeView.vue'),
      props: (route) => ({ uuid: String(route.params.uuid) }),
      meta: { tab: 'nodes', child: true },
    },
    {
      path: '/updates',
      name: 'updates',
      component: UpdatesView,
      meta: { tab: 'updates', title: 'titles.updates' },
    },
    {
      path: '/more',
      name: 'more',
      component: () => import('./views/MoreView.vue'),
      meta: { tab: 'more', title: 'titles.more' },
    },
    {
      path: '/storage',
      name: 'storage',
      component: () => import('./views/StorageView.vue'),
      meta: { tab: 'more', title: 'titles.storage', child: true },
    },
    {
      path: '/jobs',
      name: 'jobs',
      component: () => import('./views/JobsView.vue'),
      meta: { tab: 'more', title: 'titles.jobs', child: true },
    },
    {
      path: '/gateway',
      name: 'gateway',
      component: () => import('./views/GatewayView.vue'),
      meta: { tab: 'more', title: 'titles.gateway', child: true },
    },
    {
      path: '/network',
      name: 'network',
      component: () => import('./views/NetworkView.vue'),
      meta: { tab: 'more', title: 'titles.network', child: true },
    },
    {
      path: '/events',
      name: 'events',
      component: () => import('./views/EventsView.vue'),
      meta: { tab: 'more', title: 'titles.events', child: true },
    },
    {
      path: '/argo',
      name: 'argo',
      component: ArgoView,
      meta: { tab: 'more', title: 'titles.argo', child: true },
    },
    {
      path: '/settings',
      name: 'settings',
      component: SettingsView,
      meta: { tab: 'more', title: 'titles.settings', child: true },
    },
    {
      path: '/settings/access',
      name: 'settings-access',
      component: () => import('./views/settings/AccessView.vue'),
      meta: { tab: 'more', title: 'titles.access', child: true },
    },
    {
      path: '/settings/alerts',
      name: 'settings-alerts',
      component: () => import('./views/settings/AlertsView.vue'),
      meta: { tab: 'more', title: 'titles.alerts', child: true },
    },
    {
      path: '/settings/thresholds',
      name: 'settings-thresholds',
      component: () => import('./views/settings/ThresholdsView.vue'),
      meta: { tab: 'more', title: 'titles.thresholds', child: true },
    },
    {
      path: '/settings/gitops',
      name: 'settings-gitops',
      component: () => import('./views/settings/GitopsView.vue'),
      meta: { tab: 'more', title: 'titles.gitops', child: true },
    },
    { path: '/services', redirect: '/panel' },
    { path: '/:rest(.*)*', redirect: '/panel' },
  ],
});
