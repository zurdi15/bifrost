<script setup lang="ts">
import { computed, ref } from 'vue';
import { useI18n } from 'vue-i18n';

import type { NodeInfo } from '@/api/types';
import BfButton from '@/lib/primitives/BfButton.vue';
import BfIcon from '@/lib/primitives/BfIcon.vue';
import BfCard from '@/lib/structural/BfCard.vue';
import { useControlStore } from '@/stores/control';
import { ACTION_ICON } from '@/utils/actionIcons';
import { hostActions, type HostAction } from '@/utils/targets';

// Reboot / shut down the machine behind a node (docs/control-plane.md, F14):
// only when its agent advertises host.control, and only after typing the
// node's name — a reboot kills the agent mid-sentence, so the card goes
// offline on its own and comes back when the host does.
const props = defineProps<{ node: NodeInfo }>();

const { t } = useI18n();
const control = useControlStore();

const actions = computed(() => hostActions(props.node));
const visible = computed(() => control.enabled && actions.value.length > 0);
const pending = ref<HostAction | null>(null);
const typed = ref('');
const matches = computed(() => typed.value.trim() === props.node.name);
const busy = computed(() => control.isBusy(`node:${props.node.uuid}`));

function arm(action: HostAction): void {
  pending.value = action;
  typed.value = '';
}
function disarm(): void {
  pending.value = null;
  typed.value = '';
}
async function fire(): Promise<void> {
  const action = pending.value;
  if (!action || !matches.value || busy.value) return;
  disarm();
  await control.run(
    action.kind,
    `node:${props.node.uuid}`,
    t(`host.${action.kind === 'host.reboot' ? 'rebootLabel' : 'shutdownLabel'}`, {
      name: props.node.name,
    }),
  );
}
</script>

<template>
  <BfCard v-if="visible" class="host">
    <header class="head">
      <span class="label">{{ t('host.title') }}</span>
      <span class="hint">{{ t('host.hint') }}</span>
    </header>
    <div v-if="!pending" class="buttons">
      <BfButton
        v-for="action in actions"
        :key="action.kind"
        size="sm"
        type="button"
        :class="{ danger: action.danger }"
        :disabled="busy || node.status !== 'online'"
        @click="arm(action)"
      >
        <BfIcon :path="ACTION_ICON[action.icon]" :size="13" />
        {{ t(action.labelKey) }}
      </BfButton>
    </div>
    <form v-else class="confirm" @submit.prevent="fire" @keydown.esc="disarm">
      <p class="confirm-text">
        {{ t('host.confirm', { action: t(pending.labelKey), name: node.name }) }}
      </p>
      <input
        v-model="typed"
        class="field bf-metric"
        :placeholder="node.name"
        autocomplete="off"
        spellcheck="false"
        autofocus
      />
      <BfButton size="sm" :variant="pending.danger ? undefined : 'primary'" :class="{ danger: pending.danger }" :disabled="!matches || busy">
        <BfIcon :path="ACTION_ICON[pending.icon]" :size="13" />
        {{ t(pending.labelKey) }}
      </BfButton>
      <BfButton size="sm" type="button" @click="disarm">{{ t('actions.no') }}</BfButton>
    </form>
  </BfCard>
</template>

<style scoped>
.host {
  margin-top: 0.9rem;
  display: flex;
  flex-direction: column;
  gap: 0.7rem;
}
.head {
  display: flex;
  align-items: baseline;
  gap: 0.8rem;
  flex-wrap: wrap;
}
.label {
  font-size: 0.7rem;
  font-weight: 650;
  text-transform: uppercase;
  letter-spacing: 0.12em;
  color: var(--bf-ink-muted);
}
.hint {
  font-size: 0.7rem;
  color: var(--bf-ink-faint);
}
.buttons {
  display: flex;
  gap: 0.5rem;
  flex-wrap: wrap;
}
.confirm {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  flex-wrap: wrap;
  padding: 0.6rem 0.75rem;
  border-radius: var(--bf-radius-ctl);
  background: var(--bf-status-down-tint);
}
.confirm-text {
  flex-basis: 100%;
  margin: 0;
  font-size: 0.78rem;
  font-weight: 600;
  color: var(--bf-ink-strong);
}
.field {
  font: inherit;
  font-size: 0.8rem;
  min-width: 12rem;
  padding: 0.3rem 0.55rem;
  background: var(--bf-surface-sunken);
  border: 1px solid var(--bf-line);
  border-radius: var(--bf-radius-ctl);
  color: var(--bf-ink);
}
.field:focus {
  border-color: var(--bf-brand);
  outline: none;
}
.danger:not(:disabled) {
  color: var(--bf-status-down);
  border-color: color-mix(in srgb, var(--bf-status-down) 45%, transparent);
}
.danger:not(:disabled):hover {
  background: var(--bf-status-down-tint);
}
</style>
