<script setup lang="ts">
import { AuMenu, confirm, type AuMenuEntry } from 'audhumla';
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRouter } from 'vue-router';
import { Ellipsis, Info } from '@lucide/vue';

import type { ContainerInfo } from '@/api/types';
import BfIcon from '@/lib/primitives/BfIcon.vue';
import { useControlStore } from '@/stores/control';
import { ACTION_ICON } from '@/utils/actionIcons';
import { availableActions, drawerPath, targetFor, type ServiceAction } from '@/utils/targets';

// The ⋯ menu of a service card: the actions its state allows, each going
// through control.run() (which sends the browser to log in when needed).
// Actions that need it are confirmed in a dialog first, as in the app.
const props = withDefaults(
  defineProps<{
    card: ContainerInfo;
    /** Where the menu opens relative to the trigger. */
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

function label(action: ServiceAction): string {
  return te(action.labelKey) ? t(action.labelKey) : action.kind;
}

async function pick(action: ServiceAction): Promise<void> {
  if (busy.value || !target.value) return;
  if (action.href) {
    void router.push(action.href);
    return;
  }
  if (action.confirm) {
    const ok = await confirm({
      title: `${label(action)} ${displayName.value}?`,
      description: action.noteKey ? t(action.noteKey) : undefined,
      confirmLabel: label(action),
      cancelLabel: t('actions.cancel'),
      tone: action.danger ? 'danger' : 'default',
    });
    if (!ok) return;
  }
  await control.run(
    action.kind,
    target.value,
    `${label(action)} ${displayName.value}`,
    action.params ?? {},
  );
}

const items = computed<AuMenuEntry[]>(() => [
  ...(busy.value ? [{ type: 'label' as const, label: t('actions.busy') }] : []),
  ...actions.value.map((action) => ({
    label: label(action),
    icon: ACTION_ICON[action.icon],
    tone: action.danger ? ('danger' as const) : action.highlight ? ('accent' as const) : ('default' as const),
    disabled: busy.value,
    onSelect: () => void pick(action),
  })),
  ...(props.noDetails
    ? []
    : [
        ...(actions.value.length > 0 ? [{ type: 'separator' as const }] : []),
        {
          label: t('actions.details'),
          icon: Info,
          onSelect: () => {
            if (target.value) void router.push(drawerPath(target.value));
          },
        },
      ]),
]);
</script>

<template>
  <!-- Cards are links: nothing inside the menu may bubble into navigation. -->
  <span class="menu" @click.stop.prevent @pointerdown.stop>
    <AuMenu :items="items" :title="t('actions.menu')" :side="placement === 'up' ? 'top' : 'bottom'" align="end">
      <template #trigger>
        <button type="button" class="trigger" :class="{ busy }" :aria-label="t('actions.menu')">
          <span v-if="busy" class="spinner" aria-hidden="true" />
          <BfIcon v-else :icon="Ellipsis" :size="14" />
        </button>
      </template>
    </AuMenu>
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
.trigger[aria-expanded='true'] {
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
</style>
