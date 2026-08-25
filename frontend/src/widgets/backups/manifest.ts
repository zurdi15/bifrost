import type { WidgetManifest } from '@/widgets/registry';

export default {
  id: 'backups',
  titleKey: 'widgets.backups',
  sizes: ['1x1', '2x1'],
  defaultSize: '2x1',
  defaultConfig: { cronjobs: [], expect_every_h: 240 },
  fetchesData: true,
  component: () => import('./Widget.vue').then((m) => m.default),
  configComponent: () => import('./Config.vue').then((m) => m.default),
} satisfies WidgetManifest;
