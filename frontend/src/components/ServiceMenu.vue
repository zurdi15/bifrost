<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRouter } from 'vue-router';
import { mdiDotsHorizontal, mdiInformationOutline } from '@mdi/js';

import type { ContainerInfo } from '@/api/types';
import BfIcon from '@/lib/primitives/BfIcon.vue';
import { useControlStore } from '@/stores/control';
import { ACTION_ICON } from '@/utils/actionIcons';
import { availableActions, drawerPath, targetFor, type ServiceAction } from '@/utils/targets';

// The ⋯ menu of a service card: the actions its state allows, each going
// through control.run() (which sends the browser to log in when needed).
// Confirmations happen inline — the item turns into a yes/no row.
const props = withDefaults(
  defineProps<{
    card: ContainerInfo;
    /** Where the popover opens relative to the trigger. */
    placement?: 'up' | 'down';
    /** Hide the "details" entry (the drawer already is the details). */
    noDetails?: boolean;
  }>(),
  { placement: 'up', noDetails: false },
);

const { t, te } = useI18n();
const router = useRouter();
const control = useControlStore();

const target = computed(() => targetFor(props.card));
const actions = computed(() => availableActions(props.card));
const busy = computed(() => !!target.value && control.isBusy(target.value));
const displayName = computed(() => props.card.meta.name || props.card.name);

const open = ref(false);
const confirming = ref<string | null>(null);
const root = ref<HTMLElement | null>(null);

function label(action: ServiceAction): string {
  return te(action.labelKey) ? t(action.labelKey) : action.kind;
}

function toggle(): void {
  open.value = !open.value;
  confirming.value = null;
}

function close(): void {
  open.value = false;
  confirming.value = null;
}

async function pick(action: ServiceAction): Promise<void> {
  if (busy.value || !target.value) return;
  if (action.href) {
    close();
    void router.push(action.href);
    return;
  }
  if (action.confirm && confirming.value !== action.kind) {
    confirming.value = action.kind;
    return;
  }
  close();
  await control.run(
    action.kind,
    target.value,
    `${label(action)} ${displayName.value}`,
    action.params ?? {},
  );
}

function details(): void {
  close();
  if (target.value) void router.push(drawerPath(target.value));
}

function onDocPointerDown(event: PointerEvent): void {
  if (open.value && !root.value?.contains(event.target as Node)) close();
}
function onDocKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape') close();
}
onMounted(() => {
  document.addEventListener('pointerdown', onDocPointerDown);
  document.addEventListener('keydown', onDocKeydown);
});
onBeforeUnmount(() => {
  document.removeEventListener('pointerdown', onDocPointerDown);
  document.removeEventListener('keydown', onDocKeydown);
});
</script>

<template>
  <!-- Cards are links: nothing inside the menu may bubble into navigation. -->
  <span ref="root" class="menu" :class="placement" @click.stop.prevent @pointerdown.stop>
    <button
      type="button"
      class="trigger"
      :class="{ open, busy }"
      :aria-label="t('actions.menu')"
      :aria-expanded="open"
      @click="toggle"
    >
      <span v-if="busy" class="spinner" aria-hidden="true" />
      <BfIcon v-else :path="mdiDotsHorizontal" :size="14" />
    </button>

    <div v-if="open" class="popover bf-pop-in" role="menu">
      <p v-if="busy" class="busy-note">{{ t('actions.busy') }}</p>
      <template v-for="action in actions" :key="action.kind">
        <div v-if="confirming === action.kind" class="confirm" role="none">
          <span class="confirm-text" :class="{ danger: action.danger }">
            {{ label(action) }} {{ displayName }}?
          </span>
          <span v-if="action.noteKey" class="note">{{ t(action.noteKey) }}</span>
          <span class="confirm-row">
            <button
              type="button"
              class="yes"
              :class="{ danger: action.danger }"
              @click="pick(action)"
            >
              {{ t('actions.yes') }}
            </button>
            <button type="button" class="no" @click="confirming = null">
              {{ t('actions.no') }}
            </button>
          </span>
        </div>
        <button
          v-else
          type="button"
          role="menuitem"
          class="item"
          :class="{ danger: action.danger, highlight: action.highlight }"
          :disabled="busy"
          @click="pick(action)"
        >
          <BfIcon :path="ACTION_ICON[action.icon]" :size="14" />
          {{ label(action) }}
        </button>
      </template>
      <template v-if="!noDetails">
        <hr v-if="actions.length > 0" class="sep" />
        <button type="button" role="menuitem" class="item" @click="details">
          <BfIcon :path="mdiInformationOutline" :size="14" />
          {{ t('actions.details') }}
        </button>
      </template>
    </div>
  </span>
</template>

<style scoped>
.menu {
  position: relative;
  display: inline-flex;
}
.trigger {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 22px;
  height: 22px;
  padding: 0;
  border: 1px solid var(--bf-line);
  border-radius: var(--bf-radius-ctl);
  background: var(--bf-surface-raised);
  color: var(--bf-ink-secondary);
  cursor: pointer;
  transition:
    color var(--bf-dur-150),
    border-color var(--bf-dur-150);
}
.trigger:hover,
.trigger.open {
  color: var(--bf-ink);
  border-color: var(--bf-line-hover);
}
.trigger.busy {
  border-color: var(--bf-brand);
  color: var(--bf-brand);
}
/* A running action: the trigger becomes a spinning ring. */
.spinner {
  width: 10px;
  height: 10px;
  border-radius: 50%;
  border: 2px solid var(--bf-brand-tint);
  border-top-color: var(--bf-brand);
  animation: bf-rotate 0.9s linear infinite;
}
.popover {
  position: absolute;
  right: 0;
  z-index: 30;
  min-width: 11rem;
  display: flex;
  flex-direction: column;
  padding: 0.3rem;
  border: 1px solid var(--bf-line-strong);
  border-radius: var(--bf-radius-ctl);
  background: color-mix(in srgb, var(--bf-surface-raised) 96%, transparent);
  -webkit-backdrop-filter: blur(14px);
  backdrop-filter: blur(14px);
  box-shadow: var(--bf-shadow-lift);
  text-align: left;
}
.up .popover {
  bottom: calc(100% + 6px);
}
.down .popover {
  top: calc(100% + 6px);
}
.busy-note {
  margin: 0;
  padding: 0.35rem 0.55rem 0.45rem;
  font-size: 0.7rem;
  color: var(--bf-brand);
}
.item {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  width: 100%;
  padding: 0.42rem 0.55rem;
  border: 0;
  border-radius: var(--bf-radius-ctl);
  background: transparent;
  color: var(--bf-ink);
  font: inherit;
  font-size: 0.8rem;
  cursor: pointer;
  white-space: nowrap;
  transition: background-color var(--bf-dur-150);
}
.item:hover:not(:disabled) {
  background: var(--bf-brand-tint);
}
.item:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}
.item.danger {
  color: var(--bf-status-down);
}
/* Something to act on (drift, clone behind, OutOfSync): the brand tone. */
.item.highlight {
  color: var(--bf-brand);
}
.item.danger:hover:not(:disabled) {
  background: var(--bf-status-down-tint);
}
.sep {
  margin: 0.25rem 0.3rem;
  border: 0;
  border-top: 1px solid var(--bf-line);
}
/* Inline confirmation replaces the item: no modal, no focus jump. */
.confirm {
  display: flex;
  flex-direction: column;
  gap: 0.35rem;
  padding: 0.45rem 0.55rem;
  border-radius: var(--bf-radius-ctl);
  background: var(--bf-surface-sunken);
  animation: bf-fade-in var(--bf-dur-150) both;
}
.confirm-text {
  font-size: 0.8rem;
  font-weight: 600;
  color: var(--bf-ink-strong);
  white-space: nowrap;
}
.confirm-text.danger {
  color: var(--bf-status-down);
}
.note {
  font-size: 0.7rem;
  color: var(--bf-status-warn);
  white-space: normal;
  max-width: 16rem;
}
.confirm-row {
  display: flex;
  gap: 0.35rem;
}
.yes,
.no {
  flex: 1;
  padding: 0.28rem 0.5rem;
  border: 1px solid var(--bf-line-strong);
  border-radius: var(--bf-radius-ctl);
  background: transparent;
  color: var(--bf-ink);
  font: inherit;
  font-size: 0.75rem;
  font-weight: 600;
  cursor: pointer;
  transition:
    background-color var(--bf-dur-150),
    border-color var(--bf-dur-150);
}
.yes {
  background: var(--bf-brand-tint);
  border-color: transparent;
  color: var(--bf-brand);
}
.yes.danger {
  background: var(--bf-status-down-tint);
  color: var(--bf-status-down);
}
.yes:hover {
  border-color: currentColor;
}
.no:hover {
  border-color: var(--bf-line-hover);
}
</style>
