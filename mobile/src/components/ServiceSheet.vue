<script setup lang="ts">
import { Browser } from '@capacitor/browser';
import { ExternalLink, Info, Play, RotateCcw, ScrollText, Square } from '@lucide/vue';
import { AuButton, AuChip, AuDialog, AuSkeleton, type AuChipTone } from 'audhumla';
import { computed, ref, watch, type Component } from 'vue';
import { useI18n } from 'vue-i18n';

import { hub } from '../api/hub';
import type { InspectInfo } from '../api/types';
import { healthTone, shortRev, syncTone } from '../domain/argo';
import {
  actionsFor,
  CONDITION_TONE,
  conditionOf,
  type Service,
  type ServiceVerb,
} from '../domain/services';
import { isAndroid } from '../native';
import { useActions } from '../stores/actions';
import StreamLogSheet from './StreamLogSheet.vue';

const props = defineProps<{ service: Service | null }>();
const emit = defineEmits<{ close: [] }>();
const { t } = useI18n();
const actions = useActions();

const open = ref(false);
const logs = ref(false);
const inspect = ref<InspectInfo | null>(null);
const inspecting = ref(false);
const inspectError = ref<string | null>(null);

watch(
  () => props.service?.target,
  (target) => {
    open.value = !!target;
    inspect.value = null;
    inspectError.value = null;
  },
  { immediate: true },
);
watch(open, (value) => !value && emit('close'));

const VERB_ICON: Record<ServiceVerb, Component> = {
  restart: RotateCcw,
  stop: Square,
  start: Play,
  resume: Play,
};
const condition = computed(() => (props.service ? conditionOf(props.service) : 'unknown'));
const verbs = computed(() => (props.service ? actionsFor(props.service) : []));

async function run(kind: string, verb: ServiceVerb) {
  const service = props.service;
  if (!service) return;
  const label = t(`services.verbs.${verb}`);
  await actions.run(`${service.target}:${kind}`, {
    question: t('services.confirm', { verb: label, name: service.name }),
    confirmLabel: label,
    destructive: verb === 'stop',
    submit: () => hub.action(kind, service.target),
  });
}

async function loadInspect() {
  if (!props.service) return;
  inspecting.value = true;
  inspectError.value = null;
  try {
    inspect.value = await hub.inspect(props.service.target);
  } catch (error) {
    inspectError.value = (error as Error).message;
  } finally {
    inspecting.value = false;
  }
}

async function openUrl(url: string) {
  if (isAndroid) await Browser.open({ url });
  else window.open(url, '_blank', 'noopener');
}

const podTone = (ready: boolean): AuChipTone => (ready ? 'success' : 'danger');
</script>

<template>
  <AuDialog
    v-if="props.service"
    v-model:open="open"
    :title="props.service.name"
    :description="props.service.group"
    presentation="sheet"
    size="lg"
  >
    <div class="grid grid-cols-[minmax(0,1fr)] gap-5">
      <div class="flex flex-wrap gap-2">
        <AuChip :tone="CONDITION_TONE[condition]" dot>{{
          t(`services.conditions.${condition}`)
        }}</AuChip>
        <AuChip v-if="props.service.update" tone="info">{{
          t('services.updateTo', { tag: props.service.update })
        }}</AuChip>
        <template v-if="props.service.argo">
          <AuChip :tone="syncTone(props.service.argo.sync)">{{
            props.service.argo.sync ?? '—'
          }}</AuChip>
          <AuChip :tone="healthTone(props.service.argo.health)">{{
            props.service.argo.health ?? '—'
          }}</AuChip>
          <AuChip tone="neutral" class="au-metric">{{
            shortRev(props.service.argo.revision)
          }}</AuChip>
        </template>
      </div>

      <dl class="grid grid-cols-[minmax(0,1fr)] gap-2 text-sm">
        <div v-if="props.service.reason" class="grid grid-cols-[minmax(0,1fr)] gap-0.5">
          <dt class="au-caption">{{ t('services.reason') }}</dt>
          <dd class="text-danger">{{ props.service.reason }}</dd>
        </div>
        <div v-if="props.service.image" class="grid grid-cols-[minmax(0,1fr)] gap-0.5">
          <dt class="au-caption">{{ t('services.image') }}</dt>
          <dd class="au-metric break-all">{{ props.service.image }}</dd>
        </div>
      </dl>

      <div class="flex flex-wrap gap-2">
        <AuButton
          v-for="[kind, verb] in verbs"
          :key="kind"
          :variant="verb === 'stop' ? 'secondary' : 'primary'"
          :tone="verb === 'stop' ? 'danger' : undefined"
          :icon="VERB_ICON[verb]"
          :loading="actions.running.has(`${props.service.target}:${kind}`)"
          @click="run(kind, verb)"
        >
          {{ t(`services.verbs.${verb}`) }}
        </AuButton>
      </div>
      <div class="flex flex-wrap gap-2">
        <AuButton variant="secondary" :icon="ScrollText" @click="logs = true">{{
          t('services.logs')
        }}</AuButton>
        <AuButton variant="secondary" :icon="Info" :loading="inspecting" @click="loadInspect">{{
          t('services.inspect')
        }}</AuButton>
        <AuButton
          v-if="props.service.url"
          variant="ghost"
          :icon="ExternalLink"
          @click="openUrl(props.service.url)"
        >
          {{ t('services.open') }}
        </AuButton>
      </div>

      <AuSkeleton v-if="inspecting && !inspect" class="h-24" />
      <p v-else-if="inspectError" class="text-sm text-danger">{{ inspectError }}</p>
      <div
        v-else-if="inspect?.source === 'k8s'"
        class="grid grid-cols-[minmax(0,1fr)] gap-3 text-sm"
      >
        <h3 class="au-caption">{{ t('services.pods') }}</h3>
        <ul class="grid grid-cols-[minmax(0,1fr)] gap-2">
          <li
            v-for="pod in inspect.pods"
            :key="pod.name"
            class="grid grid-cols-[minmax(0,1fr)] gap-1 rounded-ctl border border-line p-3"
          >
            <div class="flex items-center gap-2">
              <AuChip size="sm" :tone="podTone(pod.ready)" dot>{{ pod.phase }}</AuChip>
              <span class="au-metric min-w-0 flex-1 truncate">{{ pod.name }}</span>
              <span class="au-metric text-ink-muted">{{
                t('services.restarts', { n: pod.restarts })
              }}</span>
            </div>
            <p
              v-for="c in pod.containers.filter((c) => c.reason)"
              :key="c.name"
              class="text-danger"
            >
              {{ c.name }}: {{ c.reason }}<template v-if="c.message"> — {{ c.message }}</template>
            </p>
          </li>
        </ul>
        <template v-if="inspect.events.length">
          <h3 class="au-caption">{{ t('services.events') }}</h3>
          <ul class="grid grid-cols-[minmax(0,1fr)] gap-1">
            <li v-for="(e, i) in inspect.events" :key="i">
              <strong>{{ e.reason }}</strong
              >: {{ e.message }}
            </li>
          </ul>
        </template>
      </div>
      <dl
        v-else-if="inspect?.source === 'docker'"
        class="grid grid-cols-[minmax(0,1fr)] gap-2 text-sm"
      >
        <div v-if="inspect.ports.length" class="grid grid-cols-[minmax(0,1fr)] gap-0.5">
          <dt class="au-caption">Ports</dt>
          <dd class="au-metric">{{ inspect.ports.join(', ') }}</dd>
        </div>
        <div class="grid grid-cols-[minmax(0,1fr)] gap-0.5">
          <dt class="au-caption">Restart</dt>
          <dd class="au-metric">{{ inspect.restart_policy || '—' }}</dd>
        </div>
        <div v-if="inspect.mounts.length" class="grid grid-cols-[minmax(0,1fr)] gap-0.5">
          <dt class="au-caption">Mounts</dt>
          <dd v-for="m in inspect.mounts" :key="m.destination" class="au-metric break-all">
            {{ m.source }} → {{ m.destination }}
          </dd>
        </div>
      </dl>
    </div>
  </AuDialog>
  <StreamLogSheet
    v-if="props.service && logs"
    v-model:open="logs"
    :target="props.service.target"
    :name="props.service.name"
  />
</template>
