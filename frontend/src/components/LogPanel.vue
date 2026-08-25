<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { mdiBroom, mdiRefresh } from '@mdi/js';

import { getOperatorKey } from '@/api/operator';
import type { InspectK8sPod } from '@/api/types';
import { wsUrl } from '@/api/ws';
import BfButton from '@/lib/primitives/BfButton.vue';
import BfChip from '@/lib/primitives/BfChip.vue';
import BfIcon from '@/lib/primitives/BfIcon.vue';
import { useControlStore } from '@/stores/control';

// Live container logs over /api/ws/logs. Docker targets stream through the
// node's agent, k8s targets through pods/log — the panel does not care,
// it sends the first frame and renders what comes back.
const props = defineProps<{
  target: string;
  /** k8s: pods (with containers) to pick from, from the drawer's inspect. */
  pods?: InspectK8sPod[];
}>();

const { t } = useI18n();
const control = useControlStore();

const TAILS = [100, 200, 500, 1000];
const MAX_CHARS = 512_000;

const isK8s = computed(() => props.target.startsWith('k8s:'));
const tail = ref(200);
const follow = ref(true);
const pod = ref('');
const container = ref('');
const previous = ref(false);

const containersOf = computed(
  () => props.pods?.find((p) => p.name === pod.value)?.containers.map((c) => c.name) ?? [],
);

type State = 'idle' | 'off' | 'locked' | 'connecting' | 'live' | 'ended' | 'error';
const state = ref<State>('idle');
const reason = ref('');
const text = ref('');
const lineCount = ref(0);
const pre = ref<HTMLPreElement | null>(null);
let socket: WebSocket | null = null;

function scrollDown(): void {
  void nextTick(() => {
    if (pre.value && follow.value) pre.value.scrollTop = pre.value.scrollHeight;
  });
}

function onScroll(): void {
  const el = pre.value;
  if (!el) return;
  // Scrolling up pauses following; back at the bottom resumes it.
  follow.value = el.scrollHeight - el.scrollTop - el.clientHeight < 12;
}

function disconnect(): void {
  const current = socket;
  socket = null;
  if (current) {
    current.onclose = null;
    current.close();
  }
}

function clear(): void {
  text.value = '';
  lineCount.value = 0;
}

async function connect(): Promise<void> {
  disconnect();
  clear();
  reason.value = '';
  if (!control.enabled) {
    state.value = 'off';
    return;
  }
  if (!(await control.ensureUnlocked())) {
    state.value = 'locked';
    return;
  }
  state.value = 'connecting';
  const ws = new WebSocket(wsUrl('/api/ws/logs'));
  socket = ws;
  ws.onopen = () => {
    ws.send(
      JSON.stringify({
        operator: getOperatorKey() ?? '',
        target: props.target,
        tail: tail.value,
        pod: isK8s.value && pod.value ? pod.value : undefined,
        container: isK8s.value && container.value ? container.value : undefined,
        previous: isK8s.value ? previous.value : undefined,
      }),
    );
  };
  ws.onmessage = (raw: MessageEvent<string>) => {
    if (socket !== ws) return;
    try {
      const frame = JSON.parse(raw.data);
      if (frame.ok === true) {
        state.value = 'live';
      } else if (typeof frame.error === 'string') {
        state.value = 'error';
        reason.value = frame.error;
      } else if (typeof frame.log === 'string') {
        text.value = (text.value + frame.log).slice(-MAX_CHARS);
        lineCount.value += (frame.log.match(/\n/g) ?? []).length;
        scrollDown();
      } else if (frame.end === true) {
        state.value = 'ended';
        reason.value = typeof frame.reason === 'string' ? frame.reason : '';
      }
    } catch {
      /* junk frame */
    }
  };
  ws.onclose = () => {
    if (socket !== ws) return;
    socket = null;
    if (state.value === 'live' || state.value === 'connecting') state.value = 'ended';
  };
  ws.onerror = () => ws.close();
}

const tone = computed(() => {
  switch (state.value) {
    case 'live':
      return 'up';
    case 'connecting':
      return 'warn';
    case 'error':
      return 'down';
    default:
      return 'unknown';
  }
});
const statusText = computed(() => {
  switch (state.value) {
    case 'live':
      return t('logs.live');
    case 'connecting':
      return t('logs.connecting');
    case 'ended':
      return reason.value ? t('logs.endedReason', { reason: reason.value }) : t('logs.ended');
    case 'error':
      return t('logs.error', { error: reason.value });
    default:
      return '';
  }
});

// Pick a default pod/container as soon as inspect data arrives.
watch(
  () => props.pods,
  (pods) => {
    if (!pods?.length) return;
    if (!pods.some((p) => p.name === pod.value)) pod.value = pods[0].name;
    const names = pods.find((p) => p.name === pod.value)?.containers.map((c) => c.name) ?? [];
    if (!names.includes(container.value)) container.value = names[0] ?? '';
  },
  { immediate: true },
);

watch([tail, pod, container, previous], () => {
  if (state.value !== 'idle' && state.value !== 'off') void connect();
});
watch(follow, (on) => on && scrollDown());
watch(
  () => control.enabled,
  (on) => on && state.value === 'off' && void connect(),
);

onMounted(() => void connect());
onBeforeUnmount(disconnect);
</script>

<template>
  <div class="log-panel">
    <div class="bar">
      <label class="ctl">
        <span class="ctl-label">{{ t('logs.tail') }}</span>
        <select v-model.number="tail" class="field bf-metric">
          <option v-for="n in TAILS" :key="n" :value="n">{{ n }}</option>
        </select>
      </label>
      <template v-if="isK8s && pods && pods.length > 0">
        <label class="ctl">
          <span class="ctl-label">{{ t('logs.pod') }}</span>
          <select v-model="pod" class="field bf-metric">
            <option v-for="p in pods" :key="p.name" :value="p.name">{{ p.name }}</option>
          </select>
        </label>
        <label v-if="containersOf.length > 1" class="ctl">
          <span class="ctl-label">{{ t('logs.container') }}</span>
          <select v-model="container" class="field bf-metric">
            <option v-for="c in containersOf" :key="c" :value="c">{{ c }}</option>
          </select>
        </label>
        <label class="ctl check">
          <input v-model="previous" type="checkbox" />
          {{ t('logs.previous') }}
        </label>
      </template>
      <label class="ctl check">
        <input v-model="follow" type="checkbox" />
        {{ t('logs.follow') }}
      </label>
      <span class="spacer" />
      <span v-if="lineCount > 0" class="count bf-metric">{{ t('logs.lines', { n: lineCount }) }}</span>
      <BfChip v-if="statusText" :tone="tone" mono>{{ statusText }}</BfChip>
      <BfButton size="sm" type="button" :aria-label="t('logs.clear')" @click="clear">
        <BfIcon :path="mdiBroom" :size="13" />
      </BfButton>
      <BfButton
        v-if="state !== 'off'"
        size="sm"
        type="button"
        :aria-label="t('logs.reconnect')"
        @click="connect"
      >
        <BfIcon :path="mdiRefresh" :size="13" />
      </BfButton>
    </div>

    <p v-if="state === 'off'" class="notice">{{ t('logs.off') }}</p>
    <p v-else-if="state === 'locked'" class="notice">
      {{ t('logs.locked') }}
      <BfButton size="sm" variant="primary" type="button" @click="connect">
        {{ t('logs.unlock') }}
      </BfButton>
    </p>
    <pre
      v-else
      ref="pre"
      class="out bf-metric"
      :class="{ empty: !text }"
      @scroll="onScroll"
    >{{ text || t('logs.empty') }}</pre>
  </div>
</template>

<style scoped>
.log-panel {
  display: flex;
  flex-direction: column;
  gap: 0.55rem;
  min-height: 0;
}
.bar {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  flex-wrap: wrap;
}
.ctl {
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  font-size: 0.72rem;
  color: var(--bf-ink-muted);
}
.ctl-label {
  text-transform: uppercase;
  letter-spacing: 0.08em;
  font-size: 0.62rem;
}
.check {
  cursor: pointer;
}
.field {
  font: inherit;
  font-size: 0.75rem;
  padding: 0.25rem 0.45rem;
  background: var(--bf-surface-sunken);
  border: 1px solid var(--bf-line);
  border-radius: var(--bf-radius-ctl);
  color: var(--bf-ink);
  max-width: 14rem;
}
.field:focus {
  border-color: var(--bf-brand);
  outline: none;
}
.spacer {
  flex: 1;
}
.count {
  font-size: 0.66rem;
  color: var(--bf-ink-faint);
}
.notice {
  margin: 0;
  display: flex;
  align-items: center;
  gap: 0.6rem;
  flex-wrap: wrap;
  padding: 1rem;
  border: 1px dashed var(--bf-line-strong);
  border-radius: var(--bf-radius-ctl);
  color: var(--bf-ink-muted);
  font-size: 0.82rem;
}
.out {
  margin: 0;
  height: min(60vh, 36rem);
  overflow: auto;
  padding: 0.7rem 0.85rem;
  border: 1px solid var(--bf-line);
  border-radius: var(--bf-radius-ctl);
  background: var(--bf-surface-sunken);
  font-size: 0.72rem;
  line-height: 1.5;
  color: var(--bf-ink-secondary);
  white-space: pre-wrap;
  word-break: break-word;
  overscroll-behavior: contain;
}
.out.empty {
  color: var(--bf-ink-faint);
}
</style>
