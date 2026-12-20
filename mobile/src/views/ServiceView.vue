<script setup lang="ts">
import { SearchX } from '@lucide/vue';
import { AuChip, AuEmptyState, AuSkeleton, AuTabs, type AuTab } from 'audhumla';
import { computed, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRoute, useRouter } from 'vue-router';

import { hub } from '../api/hub';
import type { InspectInfo } from '../api/types';
import ServiceIcon from '../components/ServiceIcon.vue';
import ConfigTab from '../components/service/ConfigTab.vue';
import DiffTab from '../components/service/DiffTab.vue';
import HistoryTab from '../components/service/HistoryTab.vue';
import LogsTab from '../components/service/LogsTab.vue';
import OverviewTab from '../components/service/OverviewTab.vue';
import TerminalTab from '../components/service/TerminalTab.vue';
import VersionTab from '../components/service/VersionTab.vue';
import { cardChips, cardName, cardStatus, faviconPath, STATUS_TONE } from '../domain/cards';
import { useWebT } from '../lib/webI18n';
import { useChrome } from '../stores/chrome';
import { useSnapshot } from '../stores/snapshot';
import { parseTarget } from '../utils/targets';

/** One service in depth, as the web's drawer: overview, logs, a shell, its version, config, diff, history. */
const props = defineProps<{ target: string }>();
const { t } = useI18n();
const { tw } = useWebT();
const snapshot = useSnapshot();
const chrome = useChrome();
const route = useRoute();
const router = useRouter();

const card = computed(() => snapshot.card(props.target));
const parsed = computed(() => parseTarget(props.target));
const isK8s = computed(() => parsed.value?.family === 'k8s');
const node = computed(() => (card.value ? snapshot.node(card.value.node_uuid) : null));
watch(
  card,
  (c) => {
    if (c) chrome.title = cardName(c);
  },
  { immediate: true },
);

type Tab = 'overview' | 'logs' | 'terminal' | 'version' | 'config' | 'diff' | 'history';
const ALL: Tab[] = ['overview', 'logs', 'terminal', 'version', 'config', 'diff', 'history'];
const inGit = computed(() => !!card.value?.git);
const tabs = computed<AuTab<Tab>[]>(() =>
  ALL.filter((name) => {
    if (name === 'version' || name === 'config') return inGit.value;
    if (name === 'diff') return inGit.value && isK8s.value;
    if (name === 'terminal') return isK8s.value || !!node.value?.caps?.includes('docker.control');
    return true;
  }).map((value) => ({ value, label: tw(`drawer.tabs.${value}`) })),
);
// The tab and the open file live in the hash, so a link from Events lands on the right one.
const tab = computed<Tab>({
  get: () => {
    const hash = route.hash.replace(/^#/, '').split(':')[0] as Tab;
    return tabs.value.some((x) => x.value === hash) ? hash : 'overview';
  },
  set: (value) => void router.replace({ hash: value === 'overview' ? '' : `#${value}` }),
});
const file = computed<string | null>({
  get: () =>
    route.hash.startsWith('#config:')
      ? decodeURIComponent(route.hash.slice('#config:'.length))
      : null,
  set: (path) =>
    void router.replace({ hash: path ? `#config:${encodeURIComponent(path)}` : '#config' }),
});

// Inspect feeds the overview and the pods of logs and terminal.
const inspect = ref<InspectInfo | null>(null);
const inspectState = ref<'loading' | 'ok' | 'error'>('loading');
const inspectError = ref('');
async function loadInspect() {
  inspectState.value = 'loading';
  try {
    inspect.value = await hub.inspect(props.target);
    inspectState.value = 'ok';
  } catch (e) {
    inspectError.value = (e as Error).message;
    inspectState.value = 'error';
  }
}
watch(
  () => [props.target, !!card.value] as const,
  ([, present]) => {
    inspect.value = null;
    if (present) void loadInspect();
  },
  { immediate: true },
);
const pods = computed(() =>
  inspect.value && 'pods' in inspect.value ? inspect.value.pods : undefined,
);
const status = computed(() => (card.value ? cardStatus(card.value) : 'unknown'));
const chips = computed(() => (card.value ? cardChips(card.value) : []));
</script>

<template>
  <div class="grid grid-cols-[minmax(0,1fr)] gap-4 p-4 pb-8">
    <AuSkeleton v-if="!card && snapshot.loading" class="h-24" />
    <AuEmptyState v-else-if="!card" :icon="SearchX" :title="tw('drawer.notFound')" class="py-16" />
    <template v-else>
      <header class="flex items-start gap-3">
        <ServiceIcon
          :name="cardName(card)"
          :icon="card.meta.icon"
          :image="card.image"
          :favicon="faviconPath(card)"
          class="size-12"
        />
        <div class="grid min-w-0 flex-1 gap-1.5">
          <p class="au-metric truncate text-xs text-ink-muted">
            {{ card.node_name
            }}<template v-if="parsed?.family === 'k8s'">
              · {{ parsed.namespace }} · {{ parsed.kind }}</template
            >
          </p>
          <div class="flex flex-wrap gap-1.5">
            <AuChip size="sm" :tone="STATUS_TONE[status]" dot>{{
              t(`panel.status.${status}`)
            }}</AuChip>
            <AuChip
              v-for="chip in chips"
              :key="chip.key"
              size="sm"
              :tone="chip.tone"
              class="au-metric"
            >
              {{ chip.i18n ? t(chip.text, chip.i18n) : chip.text }}
            </AuChip>
          </div>
        </div>
      </header>

      <AuTabs v-model="tab" :tabs="tabs" :label="t('service.tabs')" class="-mx-4 px-4">
        <template #default="{ value }">
          <div class="pt-4">
            <OverviewTab
              v-if="value === 'overview'"
              :target="target"
              :card="card"
              :inspect="inspect"
              :inspect-state="inspectState"
              :inspect-error="inspectError"
              @reinspect="loadInspect"
            />
            <LogsTab
              v-else-if="value === 'logs'"
              :target="target"
              :name="cardName(card)"
              :pods="pods"
            />
            <TerminalTab v-else-if="value === 'terminal'" :target="target" :pods="pods" />
            <VersionTab
              v-else-if="value === 'version'"
              :target="target"
              :card="card"
              @open-file="(path) => (file = path)"
            />
            <ConfigTab
              v-else-if="value === 'config'"
              v-model:file="file"
              :target="target"
              :card="card"
            />
            <DiffTab v-else-if="value === 'diff'" :target="target" :card="card" />
            <HistoryTab v-else-if="value === 'history'" :target="target" />
          </div>
        </template>
      </AuTabs>
    </template>
  </div>
</template>
