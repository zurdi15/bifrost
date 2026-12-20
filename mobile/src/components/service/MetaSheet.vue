<script setup lang="ts">
import { AuAlert, AuButton, AuDialog, AuField, AuInput, AuSwitch } from 'audhumla';
import { computed, reactive, ref, watch } from 'vue';

import { hub } from '../../api/hub';
import type { ContainerInfo } from '../../api/types';
import { metaKey } from '../../domain/cards';
import { useWebT } from '../../lib/webI18n';
import { useSnapshot } from '../../stores/snapshot';

/**
 * The web card's "customize": the name, icon, link and group the Panel shows, and hiding it.
 * An empty field inherits what the service's bifrost.* labels say, and the field says so.
 */
const props = defineProps<{ card: ContainerInfo }>();
const open = defineModel<boolean>('open', { default: false });
const { tw } = useWebT();
const snapshot = useSnapshot();

const form = reactive({ name: '', icon: '', url: '', group: '', hide: false });
const busy = ref(false);
const error = ref<string | null>(null);
watch(open, (value) => {
  if (!value) return;
  const meta = props.card.meta;
  Object.assign(form, {
    name: meta.name ?? '',
    icon: meta.icon ?? '',
    url: meta.url ?? '',
    group: meta.group ?? '',
    hide: meta.hide ?? false,
  });
  error.value = null;
});

const inherited = computed(() => props.card.label_meta ?? {});
const placeholder = (key: 'name' | 'icon' | 'url' | 'group') =>
  inherited.value[key] ? tw('service.inherits', { value: inherited.value[key] }) : undefined;

async function save() {
  busy.value = true;
  error.value = null;
  try {
    await hub.putServiceMeta(props.card.node_uuid, metaKey(props.card), { ...form });
    await snapshot.load();
    open.value = false;
  } catch (e) {
    error.value = (e as Error).message;
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <AuDialog v-model:open="open" :title="tw('service.edit')" presentation="sheet">
    <form id="meta-form" class="grid grid-cols-[minmax(0,1fr)] gap-3" @submit.prevent="save">
      <AuField :label="tw('service.name')">
        <AuInput v-model="form.name" :placeholder="placeholder('name')" />
      </AuField>
      <AuField :label="tw('service.icon')">
        <AuInput
          v-model="form.icon"
          :placeholder="placeholder('icon')"
          autocapitalize="off"
          spellcheck="false"
        />
      </AuField>
      <AuField :label="tw('service.url')">
        <AuInput
          v-model="form.url"
          type="url"
          inputmode="url"
          :placeholder="placeholder('url')"
          autocapitalize="off"
          spellcheck="false"
        />
      </AuField>
      <AuField :label="tw('service.group')">
        <AuInput v-model="form.group" :placeholder="placeholder('group')" />
      </AuField>
      <AuSwitch v-model="form.hide">{{ tw('service.hide') }}</AuSwitch>
      <AuAlert v-if="error" tone="danger">{{ error }}</AuAlert>
    </form>
    <template #footer>
      <AuButton type="submit" form="meta-form" :loading="busy">{{ tw('service.save') }}</AuButton>
    </template>
  </AuDialog>
</template>
