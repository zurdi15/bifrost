<script setup lang="ts">
import '@xterm/xterm/css/xterm.css';

import { FitAddon } from '@xterm/addon-fit';
import { Terminal } from '@xterm/xterm';
import { Plug, Unplug } from '@lucide/vue';
import { AuAlert, AuButton, AuChip, AuInput, AuSelect, COLOR_SCHEME_CHANGE } from 'audhumla';
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';

import type { InspectK8sPod } from '../../api/types';
import { openExec, type ExecSession } from '../../api/ws';

/**
 * A shell in the container or pod (the web's terminal): every session is an action on the hub.
 * A phone keyboard has no Esc, Tab, Ctrl or arrows, so a row of keys sends them.
 */
const props = defineProps<{ target: string; pods?: InspectK8sPod[] }>();
const { t } = useI18n();

const SHELLS = ['/bin/sh', '/bin/bash', 'custom'];
const shell = ref('/bin/sh');
const custom = ref('');
const isK8s = computed(() => props.target.startsWith('k8s:'));
const pod = ref('');
const container = ref('');
const containers = computed(
  () => (props.pods ?? []).find((p) => p.name === pod.value)?.containers.map((c) => c.name) ?? [],
);
watch(pod, () => (container.value = ''));

type State = 'idle' | 'connecting' | 'live' | 'ended' | 'error';
const state = ref<State>('idle');
const reason = ref('');
const host = ref<HTMLDivElement | null>(null);
let term: Terminal | null = null;
let fit: FitAddon | null = null;
let observer: ResizeObserver | null = null;
let session: ExecSession | null = null;
const ctrl = ref(false);

function color(token: string): string {
  return getComputedStyle(document.documentElement).getPropertyValue(token).trim() || 'inherit';
}

function theme() {
  return {
    background: color('--au-surface-sunken'),
    foreground: color('--au-ink'),
    cursor: color('--au-accent'),
    selectionBackground: color('--au-accent-subtle'),
    red: color('--au-danger'),
    green: color('--au-success'),
    yellow: color('--au-warning'),
    blue: color('--au-chart-1'),
    magenta: color('--au-chart-5'),
    cyan: color('--au-chart-3'),
    white: color('--au-ink-muted'),
    brightBlack: color('--au-ink-faint'),
    brightWhite: color('--au-ink-strong'),
  };
}
/** xterm paints its own colours: it has to be told when the scheme changes. */
function repaint() {
  if (term) term.options.theme = theme();
}
window.addEventListener(COLOR_SCHEME_CHANGE, repaint);

function mount() {
  if (term || !host.value) return;
  term = new Terminal({
    cursorBlink: true,
    fontFamily: color('--au-font-mono') || 'monospace',
    fontSize: 12,
    scrollback: 5000,
    theme: theme(),
  });
  fit = new FitAddon();
  term.loadAddon(fit);
  term.open(host.value);
  fit.fit();
  term.onData((data) => {
    if (ctrl.value && data.length === 1) {
      const code = data.toUpperCase().charCodeAt(0);
      if (code >= 64 && code <= 95) data = String.fromCharCode(code - 64);
      ctrl.value = false;
    }
    session?.send(data);
  });
  term.onResize(({ cols, rows }) => session?.resize(cols, rows));
  observer = new ResizeObserver(() => fit?.fit());
  observer.observe(host.value);
}

async function connect() {
  session?.close();
  reason.value = '';
  state.value = 'connecting';
  await nextTick();
  mount();
  if (!term || !fit) return;
  term.reset();
  fit.fit();
  const cmd = (shell.value === 'custom' ? custom.value.trim() : shell.value) || '/bin/sh';
  session = openExec(
    {
      target: props.target,
      cmd: cmd.split(/\s+/),
      pod: isK8s.value ? pod.value : undefined,
      container: isK8s.value ? container.value : undefined,
      cols: term.cols,
      rows: term.rows,
    },
    {
      onOpen: () => {
        state.value = 'live';
        term?.focus();
      },
      onData: (bytes) => term?.write(bytes),
      onEnd: (code) => {
        state.value = 'ended';
        term?.write(`\r\n\x1b[2m${t('service.terminal.ended', { code: code ?? '?' })}\x1b[0m\r\n`);
      },
      onError: (error) => {
        state.value = 'error';
        reason.value = error;
      },
      onClose: () => {
        if (state.value === 'live' || state.value === 'connecting') {
          state.value = 'ended';
          term?.write(`\r\n\x1b[2m${t('service.terminal.closed')}\x1b[0m\r\n`);
        }
      },
    },
  );
}

function disconnect() {
  session?.close();
  session = null;
  state.value = 'ended';
}

const KEYS: { label: string; data: string }[] = [
  { label: 'Esc', data: '\x1b' },
  { label: 'Tab', data: '\t' },
  { label: '↑', data: '\x1b[A' },
  { label: '↓', data: '\x1b[B' },
  { label: '←', data: '\x1b[D' },
  { label: '→', data: '\x1b[C' },
  { label: '^C', data: '\x03' },
  { label: '^D', data: '\x04' },
  { label: '|', data: '|' },
  { label: '/', data: '/' },
  { label: '-', data: '-' },
];
function key(data: string) {
  session?.send(data);
  term?.focus();
}

onBeforeUnmount(() => {
  window.removeEventListener(COLOR_SCHEME_CHANGE, repaint);
  session?.close();
  observer?.disconnect();
  term?.dispose();
});

const tone = computed(() =>
  state.value === 'live'
    ? 'success'
    : state.value === 'connecting'
      ? 'warning'
      : state.value === 'error'
        ? 'danger'
        : 'neutral',
);
</script>

<template>
  <div class="grid grid-cols-[minmax(0,1fr)] gap-3">
    <div class="grid grid-cols-2 gap-2">
      <AuSelect
        v-model="shell"
        :label="t('service.terminal.shell')"
        :items="
          SHELLS.map((s) => ({
            value: s,
            label: s === 'custom' ? t('service.terminal.custom') : s,
          }))
        "
      />
      <AuInput
        v-if="shell === 'custom'"
        v-model="custom"
        :aria-label="t('service.terminal.custom')"
        placeholder="/usr/bin/fish"
        autocapitalize="off"
        spellcheck="false"
      />
      <template v-if="isK8s && pods?.length">
        <AuSelect
          v-model="pod"
          :label="t('service.logs.pod')"
          :items="[
            { value: '', label: t('service.logs.anyPod') },
            ...pods.map((p) => ({ value: p.name, label: p.name })),
          ]"
        />
        <AuSelect
          v-model="container"
          :label="t('service.logs.container')"
          :disabled="!pod"
          :items="[
            { value: '', label: t('service.logs.anyContainer') },
            ...containers.map((c) => ({ value: c, label: c })),
          ]"
        />
      </template>
    </div>
    <div class="flex items-center gap-2">
      <AuChip :tone="tone" dot>{{ t(`service.terminal.states.${state}`) }}</AuChip>
      <span class="flex-1" />
      <AuButton
        v-if="state === 'live' || state === 'connecting'"
        variant="secondary"
        :icon="Unplug"
        @click="disconnect"
      >
        {{ t('service.terminal.disconnect') }}
      </AuButton>
      <AuButton v-else :icon="Plug" @click="connect">{{ t('service.terminal.connect') }}</AuButton>
    </div>
    <AuAlert v-if="state === 'error'" tone="danger">{{ reason }}</AuAlert>
    <div
      ref="host"
      class="h-[50dvh] overflow-hidden rounded-card border border-line bg-surface-sunken p-1"
    />
    <div v-if="state === 'live'" class="au-no-scrollbar flex gap-1 overflow-x-auto pb-1">
      <AuButton
        size="sm"
        :variant="ctrl ? 'primary' : 'secondary'"
        :aria-pressed="ctrl"
        class="au-metric shrink-0"
        @click="ctrl = !ctrl"
      >
        Ctrl
      </AuButton>
      <AuButton
        v-for="k in KEYS"
        :key="k.label"
        size="sm"
        variant="secondary"
        class="au-metric shrink-0"
        @click="key(k.data)"
      >
        {{ k.label }}
      </AuButton>
    </div>
  </div>
</template>
