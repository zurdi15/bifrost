<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRoute, useRouter } from 'vue-router';
import { mdiTrashCanOutline } from '@mdi/js';

import BfButton from '@/lib/primitives/BfButton.vue';
import BfIcon from '@/lib/primitives/BfIcon.vue';
import BfCard from '@/lib/structural/BfCard.vue';
import { useControlStore } from '@/stores/control';

// The one irreversible-looking write (docs/control-plane.md, F12): the
// service leaves the repo, ArgoCD or the agent removes it, the data on disk
// stays. Typing the name is the confirmation — a yes/no is too easy here.
const props = defineProps<{ target: string; name: string; source: 'docker' | 'k8s' }>();

const { t } = useI18n();
const route = useRoute();
const router = useRouter();
const control = useControlStore();

const typed = ref('');
const armed = computed(() => typed.value.trim() === props.name);
const busy = computed(() => control.isBusy(props.target));
const root = ref<HTMLElement | null>(null);

// The ⋯ menu sends people here with #remove: land on the zone, not the top.
onMounted(() => {
  if (route.hash === '#remove') root.value?.scrollIntoView({ block: 'center' });
});

async function remove(): Promise<void> {
  if (!armed.value || busy.value) return;
  const action = await control.run(
    'gitops.app.remove',
    props.target,
    t('drawer.remove.label', { name: props.name }),
    {},
  );
  if (action) void router.push('/');
}
</script>

<template>
  <!-- A plain element for the ref: a component ref has no scrollIntoView. -->
  <div ref="root">
  <BfCard class="remove" :class="{ spotlight: route.hash === '#remove' }">
    <h3 class="card-title">{{ t('drawer.remove.title') }}</h3>
    <p class="hint">
      {{ source === 'k8s' ? t('drawer.remove.hintK8s') : t('drawer.remove.hintDocker') }}
    </p>
    <form class="row" @submit.prevent="remove">
      <input
        v-model="typed"
        class="field bf-metric"
        :placeholder="t('drawer.remove.placeholder', { name })"
        spellcheck="false"
        autocomplete="off"
      />
      <BfButton size="sm" :disabled="!armed || busy" class="danger">
        <BfIcon :path="mdiTrashCanOutline" :size="13" />
        {{ t('drawer.remove.button') }}
      </BfButton>
    </form>
  </BfCard>
  </div>
</template>

<style scoped>
.remove {
  border-color: color-mix(in srgb, var(--bf-status-down) 35%, var(--bf-line));
}
.remove.spotlight {
  border-color: var(--bf-status-down);
}
.card-title {
  margin: 0 0 0.4rem;
  font-size: 0.72rem;
  font-weight: 650;
  text-transform: uppercase;
  letter-spacing: 0.14em;
  color: var(--bf-status-down);
}
.hint {
  margin: 0 0 0.6rem;
  font-size: 0.76rem;
  color: var(--bf-ink-muted);
}
.row {
  display: flex;
  gap: 0.4rem;
  flex-wrap: wrap;
}
.field {
  flex: 1;
  min-width: 10rem;
  font: inherit;
  font-size: 0.8rem;
  padding: 0.3rem 0.55rem;
  background: var(--bf-surface-sunken);
  border: 1px solid var(--bf-line);
  border-radius: var(--bf-radius-ctl);
  color: var(--bf-ink);
  transition: border-color var(--bf-dur-150);
}
.field:focus {
  border-color: var(--bf-status-down);
  outline: none;
}
.danger:not(:disabled) {
  color: var(--bf-status-down);
  border-color: var(--bf-status-down);
  background: var(--bf-status-down-tint);
}
</style>
