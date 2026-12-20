<script setup lang="ts">
import { AuAlert, AuButton, AuDialog, AuField, AuInput, AuSegmented } from 'audhumla';
import { ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';

import { hub } from '../../api/hub';
import { useWebT } from '../../lib/webI18n';
import { useSnapshot } from '../../stores/snapshot';

/** A host without an agent, watched from the hub: a URL, a ping or a port. */
const open = defineModel<boolean>('open', { default: false });
const { t } = useI18n();
const { tw } = useWebT();
const snapshot = useSnapshot();

const name = ref('');
const kind = ref<'http' | 'ping' | 'tcp'>('http');
const target = ref('');
const busy = ref(false);
const error = ref('');
watch(open, (value) => {
  if (!value) return;
  name.value = '';
  target.value = '';
  kind.value = 'http';
  error.value = '';
});
const PLACEHOLDER = {
  http: 'https://haos.lan:8123',
  ping: '192.168.1.10',
  tcp: '192.168.1.10:22',
} as const;

async function submit() {
  if (!name.value.trim() || !target.value.trim()) return;
  busy.value = true;
  error.value = '';
  try {
    await hub.addEndpoint({
      name: name.value.trim(),
      checks: [{ kind: kind.value, target: target.value.trim() }],
    });
    await snapshot.load();
    open.value = false;
  } catch {
    error.value = tw('endpoint.error');
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <AuDialog v-model:open="open" :title="t('nodes.addEndpoint')" presentation="sheet">
    <form id="endpoint-form" class="grid grid-cols-[minmax(0,1fr)] gap-3" @submit.prevent="submit">
      <AuField :label="t('nodes.name')">
        <AuInput
          v-model="name"
          :placeholder="tw('endpoint.name')"
          autocapitalize="off"
          spellcheck="false"
        />
      </AuField>
      <AuSegmented
        v-model="kind"
        block
        :label="t('nodes.checkKind')"
        :items="[
          { value: 'http', label: 'HTTP' },
          { value: 'ping', label: 'Ping' },
          { value: 'tcp', label: 'TCP' },
        ]"
      />
      <AuField :label="t('nodes.checkTarget')">
        <AuInput
          v-model="target"
          :placeholder="PLACEHOLDER[kind]"
          class="au-metric"
          autocapitalize="off"
          spellcheck="false"
        />
      </AuField>
      <AuAlert v-if="error" tone="danger">{{ error }}</AuAlert>
    </form>
    <template #footer>
      <AuButton
        type="submit"
        form="endpoint-form"
        :loading="busy"
        :disabled="!name.trim() || !target.trim()"
      >
        {{ tw('endpoint.save') }}
      </AuButton>
    </template>
  </AuDialog>
</template>
