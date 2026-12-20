<script setup lang="ts">
import { RefreshCw } from '@lucide/vue';
import { AuAlert, AuButton, AuLogView, AuSelect, AuSwitch, type AuLogLine } from 'audhumla';
import { computed, onBeforeUnmount, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';

import type { InspectK8sPod } from '../../api/types';
import { streamLogs } from '../../api/ws';

/** A service's log, live: the tail to start from, and for k8s the pod, container, previous run. */
const props = defineProps<{ target: string; name: string; pods?: InspectK8sPod[] }>();
const { t } = useI18n();

const TAILS = [100, 200, 500, 1000];
const isK8s = computed(() => props.target.startsWith('k8s:'));
const tail = ref('200');
const pod = ref('');
const container = ref('');
const previous = ref(false);
const wrap = ref(false);
const lines = ref<AuLogLine[]>([]);
const notice = ref<{ tone: 'warning' | 'danger'; text: string } | null>(null);
let stop: (() => void) | null = null;
let partial = '';

const podItems = computed(() => [
  { value: '', label: t('service.logs.anyPod') },
  ...(props.pods ?? []).map((p) => ({ value: p.name, label: p.name })),
]);
const containerItems = computed(() => [
  { value: '', label: t('service.logs.anyContainer') },
  ...((props.pods ?? []).find((p) => p.name === pod.value)?.containers ?? []).map((c) => ({
    value: c.name,
    label: c.name,
  })),
]);
watch(pod, () => (container.value = ''));

function connect() {
  stop?.();
  lines.value = [];
  notice.value = null;
  partial = '';
  stop = streamLogs(
    props.target,
    {
      onLog: (chunk) => {
        const parts = (partial + chunk).split('\n');
        partial = parts.pop() ?? '';
        if (parts.length)
          lines.value = [...lines.value, ...parts.map((text) => ({ text }))].slice(-5000);
      },
      onEnd: (reason) =>
        (notice.value = reason
          ? { tone: 'warning', text: t('services.logEnded', { reason }) }
          : null),
      onError: (error) =>
        (notice.value = { tone: 'danger', text: t('services.logError', { error }) }),
    },
    {
      tail: Number(tail.value),
      pod: isK8s.value ? pod.value : undefined,
      container: isK8s.value ? container.value : undefined,
      previous: isK8s.value && previous.value,
    },
  );
}
watch(() => props.target, connect, { immediate: true });
onBeforeUnmount(() => stop?.());
</script>

<template>
  <div class="grid grid-cols-[minmax(0,1fr)] gap-3">
    <div class="grid grid-cols-2 gap-2">
      <AuSelect
        v-model="tail"
        :label="t('service.logs.tail')"
        :items="TAILS.map((n) => ({ value: String(n), label: t('service.logs.lines', { n }) }))"
      />
      <AuButton variant="secondary" :icon="RefreshCw" @click="connect">{{
        t('service.logs.reconnect')
      }}</AuButton>
      <template v-if="isK8s && pods?.length">
        <AuSelect v-model="pod" :label="t('service.logs.pod')" :items="podItems" />
        <AuSelect
          v-model="container"
          :label="t('service.logs.container')"
          :items="containerItems"
          :disabled="!pod"
        />
        <AuSwitch v-model="previous" class="col-span-2">{{ t('service.logs.previous') }}</AuSwitch>
      </template>
    </div>
    <AuAlert v-if="notice" :tone="notice.tone">{{ notice.text }}</AuAlert>
    <AuLogView
      v-model:wrap="wrap"
      :lines="lines"
      :label="t('services.logsTitle', { name })"
      class="h-[62dvh]"
    />
  </div>
</template>
