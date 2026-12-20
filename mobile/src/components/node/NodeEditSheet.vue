<script setup lang="ts">
import { Trash2 } from '@lucide/vue';
import { AuAlert, AuButton, AuDialog, AuField, AuInput, toast } from 'audhumla';
import { reactive, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRouter } from 'vue-router';

import { hub } from '../../api/hub';
import type { NodeInfo } from '../../api/types';
import { useWebT } from '../../lib/webI18n';
import { useMetrics } from '../../stores/metrics';
import { useSnapshot } from '../../stores/snapshot';

/** The node's name, the dashboard it links to and the port of its UI; and forgetting it. */
const props = defineProps<{ node: NodeInfo }>();
const open = defineModel<boolean>('open', { default: false });
const { t } = useI18n();
const { tw } = useWebT();
const snapshot = useSnapshot();
const metrics = useMetrics();
const router = useRouter();

const form = reactive({ name: '', url: '', port: '' });
const busy = ref(false);
const error = ref<string | null>(null);
const removing = ref(false);
const typed = ref('');
watch(open, (value) => {
  if (!value) return;
  Object.assign(form, {
    name: props.node.name,
    url: props.node.url ?? '',
    port: props.node.ui_port ? String(props.node.ui_port) : '',
  });
  error.value = null;
  removing.value = false;
  typed.value = '';
});

async function save() {
  busy.value = true;
  error.value = null;
  try {
    await hub.patchNode(props.node.uuid, {
      name: form.name.trim() || undefined,
      url: form.url.trim(),
      ui_port: Number(form.port) || 0,
    });
    await snapshot.load();
    open.value = false;
  } catch (e) {
    error.value = (e as Error).message;
  } finally {
    busy.value = false;
  }
}
async function remove() {
  if (typed.value.trim() !== props.node.name) return;
  busy.value = true;
  try {
    await hub.deleteNode(props.node.uuid);
    metrics.drop(props.node.uuid);
    open.value = false;
    toast({ title: t('nodes.removed', { name: props.node.name }), tone: 'success' });
    await router.replace('/nodes');
    await snapshot.load();
  } catch (e) {
    error.value = (e as Error).message;
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <AuDialog v-model:open="open" :title="t('nodes.edit')" presentation="sheet">
    <form id="node-form" class="grid grid-cols-[minmax(0,1fr)] gap-3" @submit.prevent="save">
      <AuField :label="t('nodes.name')">
        <AuInput v-model="form.name" autocapitalize="off" spellcheck="false" />
      </AuField>
      <AuField :label="tw('nodes.openUrl')">
        <AuInput
          v-model="form.url"
          type="url"
          inputmode="url"
          :placeholder="tw('detail.urlPlaceholder')"
          autocapitalize="off"
          spellcheck="false"
        />
      </AuField>
      <AuField :label="t('nodes.uiPort')">
        <AuInput
          v-model="form.port"
          inputmode="numeric"
          :placeholder="tw('detail.uiPortPlaceholder')"
        />
      </AuField>
      <AuAlert v-if="error" tone="danger">{{ error }}</AuAlert>
    </form>
    <div class="mt-6 grid grid-cols-[minmax(0,1fr)] gap-2 border-t border-line pt-4">
      <AuButton
        v-if="!removing"
        variant="ghost"
        tone="danger"
        :icon="Trash2"
        class="justify-self-start"
        @click="removing = true"
      >
        {{ tw('nodes.remove') }}
      </AuButton>
      <form v-else class="grid grid-cols-[minmax(0,1fr)] gap-2" @submit.prevent="remove">
        <AuAlert tone="danger">{{ t('nodes.removeHint') }}</AuAlert>
        <AuField :label="t('nodes.typeName', { name: node.name })">
          <AuInput v-model="typed" autocomplete="off" autocapitalize="off" spellcheck="false" />
        </AuField>
        <AuButton
          type="submit"
          tone="danger"
          :loading="busy"
          :disabled="typed.trim() !== node.name"
        >
          {{ tw('nodes.remove') }}
        </AuButton>
      </form>
    </div>
    <template #footer>
      <AuButton type="submit" form="node-form" :loading="busy && !removing">{{
        t('common.save')
      }}</AuButton>
    </template>
  </AuDialog>
</template>
