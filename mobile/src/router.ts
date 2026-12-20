import { createRouter, createWebHistory } from 'vue-router';

import ArgoView from './views/ArgoView.vue';
import InboxView from './views/InboxView.vue';
import NodesView from './views/NodesView.vue';
import ServicesView from './views/ServicesView.vue';
import SettingsView from './views/SettingsView.vue';
import UpdatesView from './views/UpdatesView.vue';

export type Section = 'inbox' | 'services' | 'argo' | 'updates' | 'nodes' | 'settings';

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', redirect: '/inbox' },
    {
      path: '/inbox/:id(\\d+)?',
      name: 'inbox',
      component: InboxView,
      props: (route) => ({
        id: route.params.id ? Number(route.params.id) : null,
        action: typeof route.query.action === 'string' ? route.query.action : null,
      }),
    },
    { path: '/services', name: 'services', component: ServicesView },
    { path: '/argo', name: 'argo', component: ArgoView },
    { path: '/updates', name: 'updates', component: UpdatesView },
    { path: '/nodes', name: 'nodes', component: NodesView },
    { path: '/settings', name: 'settings', component: SettingsView },
    { path: '/:rest(.*)*', redirect: '/inbox' },
  ],
});
