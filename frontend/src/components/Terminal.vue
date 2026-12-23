<script setup lang="ts">
import { WEB_TONE } from '@/tokens';
import { AuButton, AuChip, AuInput, AuSelect, COLOR_SCHEME_CHANGE } from 'audhumla';
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { RefreshCw } from '@lucide/vue';
import { Terminal } from '@xterm/xterm';
import { FitAddon } from '@xterm/addon-fit';
import '@xterm/xterm/css/xterm.css';

import type { InspectK8sPod } from '@/api/types';
import { wsUrl } from '@/api/ws';
import BfIcon from '@/components/BfIcon.vue';
import { useControlStore } from '@/stores/control';

// An interactive shell over /api/ws/exec (docs/control-plane.md, F14): the
// first frame names the target and the shell, then raw bytes flow both
// ways — docker.exec on the node's agent or pods/exec on the cluster, the
// terminal does not care. Every session is an action row on the hub.
const props = defineProps<{
  target: string;
  /** k8s: pods (with containers) to pick from, from the drawer's inspect. */
  pods?: InspectK8sPod[];
}>();

const { t } = useI18n();
const control = useControlStore();

const SHELLS = ['/bin/sh', '/bin/bash'];
const shell = ref(SHELLS[0]);
const customShell = ref('');
const isK8s = computed(() => props.target.startsWith('k8s:'));
const pod = ref('');
const container = ref('');
const containersOf = computed(
  () => props.pods?.find((p) => p.name === pod.value)?.containers.map((c) => c.name) ?? [],
);
const command = computed<string[]>(() => {
  const chosen = shell.value === 'custom' ? customShell.value.trim() : shell.value;
  return chosen ? chosen.split(/\s+/) : [SHELLS[0]];
});

type State = 'idle' | 'off' | 'locked' | 'connecting' | 'live' | 'ended' | 'error';
const state = ref<State>('idle');
const reason = ref('');
const exitCode = ref<number | null>(null);
const host = ref<HTMLDivElement | null>(null);

let term: Terminal | null = null;
let fit: FitAddon | null = null;
let observer: ResizeObserver | null = null;
let socket: WebSocket | null = null;
const encoder = new TextEncoder();

/** A token's colour as the browser resolves it — xterm wants a plain colour
 * string and the palette holds modern rgb()/color-mix() notation. */
function tokenColor(token: string): string {
  const probe = document.createElement('span');
  probe.style.color = `var(${token})`;
  probe.style.position = 'absolute';
  probe.style.visibility = 'hidden';
  document.body.appendChild(probe);
  const resolved = getComputedStyle(probe).color;
  probe.remove();
  return resolved;
}

function theme(): Record<string, string> {
  return {
    background: tokenColor('--bf-surface-sunken'),
    foreground: tokenColor('--bf-ink'),
    cursor: tokenColor('--bf-brand'),
    cursorAccent: tokenColor('--bf-surface-sunken'),
    selectionBackground: tokenColor('--bf-brand-tint'),
    black: tokenColor('--bf-ansi-black'),
    red: tokenColor('--bf-status-down'),
    green: tokenColor('--bf-status-up'),
    yellow: tokenColor('--bf-status-warn'),
    blue: tokenColor('--bf-chart-1'),
    magenta: tokenColor('--bf-chart-5'),
    cyan: tokenColor('--bf-aurora-2'),
    white: tokenColor('--bf-ink-secondary'),
    brightBlack: tokenColor('--bf-ink-faint'),
    brightRed: tokenColor('--bf-chart-8'),
    brightGreen: tokenColor('--bf-aurora-1'),
    brightYellow: tokenColor('--bf-chart-4'),
    brightBlue: tokenColor('--bf-aurora-3'),
    brightMagenta: tokenColor('--bf-aurora-4'),
    brightCyan: tokenColor('--bf-chart-3'),
    brightWhite: tokenColor('--bf-ink-strong'),
  };
}

/** xterm paints its own colours: it has to be told when the scheme changes. */
function repaint(): void {
  if (term) term.options.theme = theme();
}

function mountTerminal(): void {
  if (term || !host.value) return;
  const mono = getComputedStyle(document.documentElement).getPropertyValue('--bf-font-mono').trim();
  term = new Terminal({
    cursorBlink: true,
    fontFamily: mono || 'monospace',
    fontSize: 13,
    lineHeight: 1.2,
    scrollback: 5000,
    theme: theme(),
  });
  fit = new FitAddon();
  term.loadAddon(fit);
  term.open(host.value);
  fit.fit();
  term.onData((data) => {
    if (socket?.readyState === WebSocket.OPEN && state.value === 'live') {
      socket.send(encoder.encode(data));
    }
  });
  term.onResize(({ cols, rows }) => {
    if (socket?.readyState === WebSocket.OPEN && state.value === 'live') {
      socket.send(JSON.stringify({ resize: { cols, rows } }));
    }
  });
  observer = new ResizeObserver(() => fit?.fit());
  observer.observe(host.value);
}

function disconnect(): void {
  const current = socket;
  socket = null;
  if (current) {
    current.onclose = null;
    current.close();
  }
}

async function connect(): Promise<void> {
  disconnect();
  reason.value = '';
  exitCode.value = null;
  if (!control.enabled) {
    state.value = 'off';
    return;
  }
  if (!(await control.ensureUnlocked())) {
    state.value = 'locked';
    return;
  }
  await nextTick();
  mountTerminal();
  if (!term || !fit) return;
  term.reset();
  fit.fit();
  state.value = 'connecting';
  const ws = new WebSocket(wsUrl('/api/ws/exec'));
  ws.binaryType = 'arraybuffer';
  socket = ws;
  ws.onopen = () => {
    ws.send(
      JSON.stringify({
        target: props.target,
        cmd: command.value,
        pod: isK8s.value && pod.value ? pod.value : undefined,
        container: isK8s.value && container.value ? container.value : undefined,
        cols: term?.cols ?? 120,
        rows: term?.rows ?? 32,
      }),
    );
  };
  ws.onmessage = (event: MessageEvent<ArrayBuffer | string>) => {
    if (socket !== ws || !term) return;
    if (typeof event.data !== 'string') {
      term.write(new Uint8Array(event.data));
      return;
    }
    try {
      const frame = JSON.parse(event.data);
      if (frame.ok === true) {
        state.value = 'live';
        term.focus();
      } else if (typeof frame.error === 'string') {
        state.value = 'error';
        reason.value = frame.error;
      } else if (frame.end === true) {
        exitCode.value = typeof frame.exit_code === 'number' ? frame.exit_code : null;
        state.value = 'ended';
        term.write(`\r\n\x1b[2m${t('terminal.ended', { code: exitCode.value ?? '?' })}\x1b[0m\r\n`);
      }
    } catch {
      /* junk frame */
    }
  };
  ws.onclose = () => {
    if (socket !== ws) return;
    socket = null;
    if (state.value === 'live' || state.value === 'connecting') {
      state.value = 'ended';
      term?.write(`\r\n\x1b[2m${t('terminal.closed')}\x1b[0m\r\n`);
    }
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
      return t('terminal.live');
    case 'connecting':
      return t('terminal.connecting');
    case 'ended':
      return t('terminal.ended', { code: exitCode.value ?? '?' });
    case 'error':
      return t('terminal.error', { error: reason.value });
    default:
      return '';
  }
});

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
watch(
  () => control.enabled,
  (on) => on && state.value === 'off' && void connect(),
);

onMounted(() => {
  window.addEventListener(COLOR_SCHEME_CHANGE, repaint);
  void connect();
});
onBeforeUnmount(() => {
  window.removeEventListener(COLOR_SCHEME_CHANGE, repaint);
  disconnect();
  observer?.disconnect();
  term?.dispose();
  term = null;
  fit = null;
});
</script>

<template>
  <div class="terminal">
    <div class="bar">
      <label class="ctl">
        <span class="ctl-label">{{ t('terminal.shell') }}</span>
        <AuSelect v-model="shell" size="sm" :items="[...SHELLS.map((s) => ({ value: s as string, label: s as string })), { value: 'custom', label: t('terminal.custom') }]" :label="t('terminal.shell')" class="bf-metric w-auto" :disabled="state === 'live' || state === 'connecting'" />
      </label>
      <AuInput size="sm"
        v-if="shell === 'custom'"
        v-model="customShell"
        class="field bf-metric w-auto"
        :placeholder="t('terminal.customPlaceholder')"
        spellcheck="false"
        :disabled="state === 'live' || state === 'connecting'"
        @keydown.enter="connect"
      />
      <template v-if="isK8s && pods && pods.length > 0">
        <label class="ctl">
          <span class="ctl-label">{{ t('logs.pod') }}</span>
          <AuSelect v-model="pod" size="sm" :items="pods.map((p) => ({ value: p.name, label: p.name }))" :label="t('logs.pod')" class="bf-metric w-auto" :disabled="state === 'live'" />
        </label>
        <label v-if="containersOf.length > 1" class="ctl">
          <span class="ctl-label">{{ t('logs.container') }}</span>
          <AuSelect v-model="container" size="sm" :items="containersOf.map((c) => ({ value: c, label: c }))" :label="t('logs.container')" class="bf-metric w-auto" :disabled="state === 'live'" />
        </label>
      </template>
      <span class="spacer" />
      <AuChip size="sm" class="bf-metric" v-if="statusText" :tone="WEB_TONE[tone]">{{ statusText }}</AuChip>
      <AuButton
        v-if="state !== 'off' && state !== 'locked'"
        size="sm"
        type="button"
        :variant="state === 'ended' || state === 'error' ? 'primary' : undefined"
        @click="connect"
      >
        <BfIcon :icon="RefreshCw" :size="13" />
        {{ state === 'live' ? t('terminal.restart') : t('terminal.reconnect') }}
      </AuButton>
    </div>

    <p v-if="state === 'off'" class="notice">{{ t('terminal.off') }}</p>
    <p v-else-if="state === 'locked'" class="notice">
      {{ t('terminal.locked') }}
      <AuButton size="sm" variant="primary" type="button" @click="connect">
        {{ t('logs.unlock') }}
      </AuButton>
    </p>
    <div v-show="state !== 'off' && state !== 'locked'" ref="host" class="screen" />
    <p class="hint">{{ t('terminal.hint') }}</p>
  </div>
</template>

<style scoped>
.terminal {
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
.field {
  max-width: 14rem;
}
.spacer {
  flex: 1;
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
/* The screen: xterm paints its own canvas inside; the frame is ours. */
.screen {
  height: clamp(18rem, 60vh, 40rem);
  padding: 0.5rem 0.4rem 0.5rem 0.7rem;
  border: 1px solid var(--bf-line);
  border-radius: var(--bf-radius-ctl);
  background: var(--bf-surface-sunken);
  overflow: hidden;
}
.screen :deep(.xterm) {
  height: 100%;
}
.screen :deep(.xterm-viewport) {
  background: transparent !important;
}
.hint {
  margin: 0;
  font-size: 0.68rem;
  color: var(--bf-ink-faint);
}
</style>
