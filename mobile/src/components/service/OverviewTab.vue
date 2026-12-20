<script setup lang="ts">
import { openExternal } from '../../lib/open';
import { ExternalLink, Palette, RefreshCw } from '@lucide/vue';
import {
  AuAlert,
  AuButton,
  AuCard,
  AuChip,
  AuDisclosure,
  AuInput,
  AuSkeleton,
  type AuChipTone,
} from 'audhumla';
import { computed, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRouter } from 'vue-router';

import type { ContainerInfo, InspectInfo } from '../../api/types';
import { canAct as canActOn } from '../../domain/cards';
import { ACTION_ICON } from '../../lib/actionIcons';
import { locale } from '../../i18n';
import { useRunAction } from '../../lib/runAction';
import { useWebT } from '../../lib/webI18n';
import { useSnapshot } from '../../stores/snapshot';
import { formatBytes } from '../../utils/format';
import { availableActions, parseTarget, type ServiceAction } from '../../utils/targets';
import MetaSheet from './MetaSheet.vue';

const props = defineProps<{
  target: string;
  card: ContainerInfo;
  inspect: InspectInfo | null;
  inspectState: 'loading' | 'ok' | 'error';
  inspectError: string;
}>();
const emit = defineEmits<{ reinspect: [] }>();
const { t } = useI18n();
const { tw, has } = useWebT();
const snapshot = useSnapshot();
const router = useRouter();
const { run, busy } = useRunAction();

const isK8s = computed(() => props.card.source === 'k8s');
const node = computed(() => snapshot.node(props.card.node_uuid));
const canAct = computed(() => canActOn(props.card, node.value));
const name = computed(() => props.card.meta.name || props.card.name);
const editing = ref(false);

interface Fact {
  key: string;
  value: string;
  mono?: boolean;
}
const facts = computed<Fact[]>(() => {
  const c = props.card;
  const out: Fact[] = [];
  if (c.image) out.push({ key: 'image', value: c.image, mono: true });
  out.push({ key: 'state', value: c.state ?? 'unknown' });
  if (c.health) out.push({ key: 'health', value: c.health });
  if (c.reason) out.push({ key: 'reason', value: c.reason, mono: true });
  if (c.ports.length) out.push({ key: 'ports', value: c.ports.join('  '), mono: true });
  out.push({ key: isK8s.value ? 'cluster' : 'node', value: c.node_name });
  if (c.started_at)
    out.push({
      key: 'started',
      value: new Date(c.started_at * 1000).toLocaleString(locale.value, {
        dateStyle: 'medium',
        timeStyle: 'short',
      }),
      mono: true,
    });
  const usage: string[] = [];
  if (c.cpu_pct !== null && c.cpu_pct !== undefined) usage.push(`cpu ${c.cpu_pct.toFixed(1)}%`);
  else if (c.cpu_millis !== null && c.cpu_millis !== undefined) usage.push(`cpu ${c.cpu_millis}m`);
  if (c.mem_bytes !== null && c.mem_bytes !== undefined)
    usage.push(`mem ${formatBytes(c.mem_bytes, 0)}`);
  if (usage.length) out.push({ key: 'usage', value: usage.join(' · '), mono: true });
  if (c.update) out.push({ key: 'update', value: c.update, mono: true });
  if (!isK8s.value) out.push({ key: 'id', value: c.id.slice(0, 12), mono: true });
  return out;
});

const actions = computed(() =>
  canAct.value ? availableActions(props.card).filter((a) => !a.href) : [],
);
const removable = computed(() => canAct.value && !!props.card.git);
const label = (a: ServiceAction) => (has(a.labelKey) ? tw(a.labelKey) : a.kind);

function pick(a: ServiceAction) {
  void run({
    kind: a.kind,
    target: props.target,
    label: `${label(a)} ${name.value}`,
    params: a.params,
    confirm: !!a.confirm || !!a.danger,
    note: a.noteKey && has(a.noteKey) ? tw(a.noteKey) : undefined,
    destructive: a.danger,
  });
}

// ── removing: type the name, like the web ──
const typed = ref('');
const armed = computed(() => typed.value.trim() === props.card.name);
async function remove() {
  if (!armed.value) return;
  const outcome = await run({
    kind: 'gitops.app.remove',
    target: props.target,
    label: tw('drawer.remove.label', { name: props.card.name }),
    destructive: true,
  });
  if (outcome?.final?.status === 'succeeded') void router.replace('/panel');
}

const docker = computed(() => (props.inspect && !('pods' in props.inspect) ? props.inspect : null));
const k8s = computed(() => (props.inspect && 'pods' in props.inspect ? props.inspect : null));
function containerTone(state: string, ready: boolean): AuChipTone {
  if (state === 'running') return ready ? 'success' : 'warning';
  if (state === 'waiting') return 'warning';
  if (state === 'terminated') return 'danger';
  return 'neutral';
}
const parsed = computed(() => parseTarget(props.target));
</script>

<template>
  <div class="grid grid-cols-[minmax(0,1fr)] gap-4">
    <div class="flex flex-wrap gap-2">
      <AuButton
        v-for="a in actions"
        :key="a.kind"
        :variant="a.highlight ? 'primary' : 'secondary'"
        :tone="a.danger ? 'danger' : undefined"
        :icon="ACTION_ICON[a.icon]"
        :loading="busy(target)"
        @click="pick(a)"
      >
        {{ label(a) }}
      </AuButton>
      <AuButton
        v-if="card.meta.url"
        variant="ghost"
        :icon="ExternalLink"
        @click="openExternal(card.meta.url)"
      >
        {{ t('services.open') }}
      </AuButton>
      <AuButton variant="ghost" :icon="Palette" @click="editing = true">{{
        tw('service.edit')
      }}</AuButton>
    </div>
    <AuAlert v-if="!canAct && card.source !== 'k8s'" tone="info">{{
      t('service.noControl')
    }}</AuAlert>

    <AuCard>
      <dl class="grid grid-cols-[minmax(0,1fr)] gap-3 text-sm">
        <div v-for="fact in facts" :key="fact.key" class="grid grid-cols-[minmax(0,1fr)] gap-0.5">
          <dt class="au-caption">{{ tw(`drawer.facts.${fact.key}`) }}</dt>
          <dd :class="fact.mono ? 'au-metric break-all' : undefined">{{ fact.value }}</dd>
        </div>
      </dl>
    </AuCard>

    <AuCard>
      <div class="mb-3 flex items-center gap-2">
        <h3 class="flex-1 font-display text-base">{{ tw('drawer.inspect.title') }}</h3>
        <AuButton
          size="sm"
          variant="ghost"
          :icon="RefreshCw"
          :loading="inspectState === 'loading'"
          @click="emit('reinspect')"
        >
          {{ t('common.reload') }}
        </AuButton>
      </div>
      <AuSkeleton v-if="inspectState === 'loading' && !inspect" class="h-24" />
      <AuAlert v-else-if="inspectState === 'error'" tone="danger">
        {{ tw('drawer.inspect.failed', { error: inspectError }) }}
      </AuAlert>
      <div v-else-if="docker" class="grid grid-cols-[minmax(0,1fr)] gap-3 text-sm">
        <dl class="grid grid-cols-[minmax(0,1fr)] gap-2">
          <div class="grid gap-0.5">
            <dt class="au-caption">{{ tw('drawer.inspect.imageId') }}</dt>
            <dd class="au-metric">{{ docker.image_id.replace('sha256:', '').slice(0, 12) }}</dd>
          </div>
          <div class="grid gap-0.5">
            <dt class="au-caption">{{ tw('drawer.inspect.created') }}</dt>
            <dd class="au-metric">{{ docker.created ?? '—' }}</dd>
          </div>
          <div class="grid gap-0.5">
            <dt class="au-caption">{{ tw('drawer.inspect.network') }}</dt>
            <dd class="au-metric">{{ docker.network_mode || '—' }}</dd>
          </div>
          <div class="grid gap-0.5">
            <dt class="au-caption">{{ tw('drawer.inspect.restartPolicy') }}</dt>
            <dd class="au-metric">{{ docker.restart_policy || '—' }}</dd>
          </div>
          <div class="grid gap-0.5">
            <dt class="au-caption">{{ tw('drawer.inspect.user') }}</dt>
            <dd class="au-metric">{{ docker.user || '—' }}</dd>
          </div>
          <div class="grid gap-0.5">
            <dt class="au-caption">{{ tw('drawer.inspect.entrypoint') }}</dt>
            <dd class="au-metric break-all">{{ docker.entrypoint.join(' ') || '—' }}</dd>
          </div>
          <div class="grid gap-0.5">
            <dt class="au-caption">{{ tw('drawer.inspect.cmd') }}</dt>
            <dd class="au-metric break-all">{{ docker.cmd.join(' ') || '—' }}</dd>
          </div>
        </dl>
        <AuDisclosure
          v-if="docker.env.length"
          :title="`${tw('drawer.inspect.env')} · ${docker.env.length}`"
        >
          <ul class="grid gap-1.5">
            <li v-for="e in docker.env" :key="e.name" class="au-metric grid gap-0.5 text-xs">
              <span class="text-ink-muted">{{ e.name }}</span>
              <span class="break-all">
                <AuChip v-if="e.masked" size="sm" tone="neutral">{{
                  tw('drawer.inspect.masked')
                }}</AuChip>
                <template v-else>{{ e.value }}</template>
              </span>
            </li>
          </ul>
        </AuDisclosure>
        <AuDisclosure
          v-if="docker.mounts.length"
          :title="`${tw('drawer.inspect.mounts')} · ${docker.mounts.length}`"
        >
          <ul class="grid gap-1.5">
            <li v-for="m in docker.mounts" :key="m.destination" class="au-metric text-xs break-all">
              {{ m.source }} → {{ m.destination }} <span class="text-ink-muted">{{ m.mode }}</span>
            </li>
          </ul>
        </AuDisclosure>
        <AuDisclosure
          v-if="Object.keys(docker.labels).length"
          :title="`${tw('drawer.inspect.labels')} · ${Object.keys(docker.labels).length}`"
        >
          <ul class="grid gap-1.5">
            <li
              v-for="(value, key) in docker.labels"
              :key="key"
              class="au-metric grid gap-0.5 text-xs"
            >
              <span class="text-ink-muted break-all">{{ key }}</span><span class="break-all">{{
                value
              }}</span>
            </li>
          </ul>
        </AuDisclosure>
      </div>
      <div v-else-if="k8s" class="grid grid-cols-[minmax(0,1fr)] gap-3 text-sm">
        <h4 class="au-caption">{{ tw('drawer.inspect.pods') }}</h4>
        <p v-if="!k8s.pods.length" class="text-ink-muted">{{ tw('drawer.inspect.noPods') }}</p>
        <ul class="grid gap-2">
          <li
            v-for="pod in k8s.pods"
            :key="pod.name"
            class="grid gap-1.5 rounded-ctl border border-line p-3"
          >
            <div class="flex items-center gap-2">
              <AuChip size="sm" :tone="pod.ready ? 'success' : 'danger'" dot>{{
                pod.phase
              }}</AuChip>
              <span class="au-metric min-w-0 flex-1 truncate">{{ pod.name }}</span>
            </div>
            <span v-if="pod.node_name" class="au-metric text-xs text-ink-muted">{{
              pod.node_name
            }}</span>
            <div v-for="c in pod.containers" :key="c.name" class="grid gap-0.5 text-xs">
              <div class="flex flex-wrap items-center gap-1.5">
                <AuChip size="sm" :tone="containerTone(c.state, c.ready)">{{ c.state }}</AuChip>
                <span class="au-metric">{{ c.name }}</span>
                <span class="au-metric text-ink-muted">{{
                  tw('drawer.inspect.restarts', { n: c.restarts })
                }}</span>
                <span v-if="c.exit_code !== null" class="au-metric text-ink-muted">{{
                  tw('drawer.inspect.exit', { code: c.exit_code })
                }}</span>
              </div>
              <span v-if="c.reason" class="text-danger"
                >{{ c.reason }}<template v-if="c.message"> — {{ c.message }}</template></span
              >
              <span class="au-metric break-all text-ink-faint">{{ c.image }}</span>
            </div>
          </li>
        </ul>
        <h4 class="au-caption">{{ tw('drawer.inspect.events') }}</h4>
        <p v-if="!k8s.events.length" class="text-ink-muted">{{ tw('drawer.inspect.noEvents') }}</p>
        <ul class="grid gap-1.5">
          <li v-for="(e, i) in k8s.events" :key="i" class="text-xs">
            <span class="au-metric text-ink-muted">{{ e.type }} · {{ e.object }}</span>
            <strong class="ms-1">{{ e.reason }}</strong>: {{ e.message }}
          </li>
        </ul>
      </div>
    </AuCard>

    <AuCard v-if="removable" class="border-danger">
      <h3 class="font-display text-base text-danger">{{ tw('drawer.remove.title') }}</h3>
      <p class="mt-1 text-sm text-ink-muted">
        {{
          parsed?.family === 'k8s' ? tw('drawer.remove.hintK8s') : tw('drawer.remove.hintDocker')
        }}
      </p>
      <form class="mt-3 grid grid-cols-[minmax(0,1fr)] gap-2" @submit.prevent="remove">
        <AuInput
          v-model="typed"
          :aria-label="tw('drawer.remove.placeholder', { name: card.name })"
          :placeholder="tw('drawer.remove.placeholder', { name: card.name })"
          autocapitalize="off"
          spellcheck="false"
          class="au-metric"
        />
        <AuButton type="submit" tone="danger" :disabled="!armed || busy(target)">{{
          tw('drawer.remove.button')
        }}</AuButton>
      </form>
    </AuCard>

    <MetaSheet v-model:open="editing" :card="card" />
  </div>
</template>
