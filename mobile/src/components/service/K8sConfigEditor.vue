<script setup lang="ts">
import { KeyRound, Plus, X } from '@lucide/vue';
import {
  AuAlert,
  AuButton,
  AuCard,
  AuChip,
  AuIconButton,
  AuInput,
  AuSkeleton,
  AuSwitch,
} from 'audhumla';
import { computed, reactive, ref, watch } from 'vue';

import { ApiError } from '../../api/client';
import { hub } from '../../api/hub';
import type { GitopsConfig } from '../../api/types';
import { useRunAction } from '../../lib/runAction';
import { useWebT } from '../../lib/webI18n';
import { useSnapshot } from '../../stores/snapshot';

/**
 * A k8s app's ConfigMap and Secret, as the web edits them: both are commits. The ConfigMap sends
 * only what changed (removed keys as null); the Secret rewrites the whole file, because sops only
 * shows key names, so every value is typed again.
 */
const props = defineProps<{ target: string; name: string; canAct: boolean }>();
const { tw } = useWebT();
const snapshot = useSnapshot();
const { run, busy } = useRunAction();

interface Row {
  key: string;
  value: string;
}
const config = ref<GitopsConfig | null>(null);
const state = ref<'loading' | 'ok' | 'error' | 'off'>('loading');
const error = ref('');
const cmRows = reactive<Row[]>([]);
const cmOriginal = ref<Record<string, string>>({});
const cmCreating = ref(false);
const cmRestart = ref(true);
const secretRows = reactive<Row[]>([]);
const secretKeys = ref<string[]>([]);

async function load() {
  state.value = config.value ? state.value : 'loading';
  try {
    config.value = await hub.gitopsConfig(props.target);
    cmOriginal.value = { ...(config.value.configmap?.data ?? {}) };
    cmRows.splice(
      0,
      cmRows.length,
      ...Object.entries(cmOriginal.value).map(([key, value]) => ({ key, value })),
    );
    cmCreating.value = false;
    secretKeys.value = config.value.secret?.keys ?? [];
    secretRows.splice(0, secretRows.length, ...secretKeys.value.map((key) => ({ key, value: '' })));
    state.value = 'ok';
  } catch (e) {
    if (e instanceof ApiError && e.status === 404) {
      state.value = 'off';
      return;
    }
    error.value = (e as Error).message;
    state.value = 'error';
  }
}
watch(() => props.target, load, { immediate: true });
watch(() => snapshot.versions.gitops, load);

const cmData = computed<Record<string, string | null>>(() => {
  const out: Record<string, string | null> = {};
  const seen = new Set<string>();
  for (const row of cmRows) {
    const key = row.key.trim();
    if (!key) continue;
    seen.add(key);
    if (cmOriginal.value[key] !== row.value) out[key] = row.value;
  }
  for (const key of Object.keys(cmOriginal.value)) if (!seen.has(key)) out[key] = null;
  return out;
});
const cmChanges = computed(() => Object.keys(cmData.value).length);
const showConfigmap = computed(() => !!config.value?.configmap || cmCreating.value);

function commitConfig() {
  if (!cmChanges.value) return;
  void run({
    kind: 'gitops.config.set',
    target: props.target,
    label: tw('drawer.config.commitLabel', { name: props.name }),
    params: { data: cmData.value, restart: cmRestart.value },
  });
}

const secretComplete = computed(
  () => secretRows.length > 0 && secretRows.every((r) => !r.key.trim() || r.value !== ''),
);
function commitSecret() {
  if (!secretComplete.value) return;
  const data: Record<string, string> = {};
  for (const row of secretRows) if (row.key.trim()) data[row.key.trim()] = row.value;
  void run({
    kind: 'gitops.secret.set',
    target: props.target,
    label: tw('drawer.config.secretLabel', { name: props.name }),
    params: { data },
    note: tw('drawer.config.secretsHint'),
  });
}
</script>

<template>
  <div v-if="state !== 'off'" class="grid grid-cols-[minmax(0,1fr)] gap-4">
    <AuSkeleton v-if="state === 'loading'" class="h-32" />
    <AuAlert v-else-if="state === 'error'" tone="danger">{{ error }}</AuAlert>
    <template v-else>
      <AuCard>
        <div class="mb-3 flex items-center gap-2">
          <h3 class="flex-1 font-display text-base">{{ tw('drawer.config.configmap') }}</h3>
          <AuChip v-if="cmChanges" size="sm" tone="warning">{{
            tw('drawer.config.changes', { n: cmChanges })
          }}</AuChip>
        </div>
        <template v-if="showConfigmap">
          <p v-if="config?.configmap" class="au-metric mb-2 text-xs break-all text-ink-muted">
            {{ config.configmap.file }}
          </p>
          <div class="grid grid-cols-[minmax(0,1fr)] gap-3">
            <div
              v-for="(row, i) in cmRows"
              :key="i"
              class="grid grid-cols-[minmax(0,1fr)_auto] gap-1.5"
            >
              <AuInput
                v-model="row.key"
                :aria-label="`key ${i + 1}`"
                placeholder="KEY"
                class="au-metric"
                autocapitalize="off"
                spellcheck="false"
              />
              <AuIconButton
                :icon="X"
                :label="tw('actions.dismiss')"
                variant="ghost"
                :disabled="!canAct"
                @click="cmRows.splice(i, 1)"
              />
              <AuInput
                v-model="row.value"
                :aria-label="`value ${i + 1}`"
                class="au-metric col-span-2"
                autocapitalize="off"
                spellcheck="false"
              />
            </div>
          </div>
          <div class="mt-3 flex flex-wrap items-center gap-2">
            <AuButton
              size="sm"
              variant="secondary"
              :icon="Plus"
              :disabled="!canAct"
              @click="cmRows.push({ key: '', value: '' })"
            >
              {{ tw('drawer.config.addKey') }}
            </AuButton>
            <AuSwitch v-model="cmRestart">{{ tw('drawer.config.restart') }}</AuSwitch>
          </div>
          <AuButton
            class="mt-3"
            :disabled="!canAct || !cmChanges || busy(target)"
            @click="commitConfig"
          >
            {{ tw('drawer.config.commit') }}
          </AuButton>
        </template>
        <template v-else>
          <p class="text-sm text-ink-muted">{{ tw('drawer.config.noConfigmap') }}</p>
          <AuButton
            v-if="canAct"
            class="mt-3"
            size="sm"
            variant="secondary"
            :icon="Plus"
            @click="
              cmCreating = true;
              cmRows.push({ key: '', value: '' });
            "
          >
            {{ tw('drawer.config.createConfigmap') }}
          </AuButton>
        </template>
      </AuCard>

      <AuCard v-if="config?.secret">
        <div class="mb-2 flex items-center gap-2">
          <KeyRound class="size-4 text-ink-muted" aria-hidden="true" />
          <h3 class="flex-1 font-display text-base">{{ tw('drawer.config.secrets') }}</h3>
          <AuChip size="sm" tone="neutral">{{ tw('drawer.config.writeOnly') }}</AuChip>
        </div>
        <p class="au-metric mb-1 text-xs break-all text-ink-muted">{{ config.secret.file }}</p>
        <p class="mb-3 text-xs text-ink-muted">{{ tw('drawer.config.secretsHint') }}</p>
        <div class="grid grid-cols-[minmax(0,1fr)] gap-3">
          <div
            v-for="(row, i) in secretRows"
            :key="i"
            class="grid grid-cols-[minmax(0,1fr)_auto] gap-1.5"
          >
            <AuInput
              v-model="row.key"
              :aria-label="`secret key ${i + 1}`"
              placeholder="KEY"
              class="au-metric"
              autocapitalize="off"
              spellcheck="false"
            />
            <AuIconButton
              :icon="X"
              :label="tw('actions.dismiss')"
              variant="ghost"
              :disabled="!canAct"
              @click="secretRows.splice(i, 1)"
            />
            <AuInput
              v-model="row.value"
              type="password"
              :aria-label="tw('drawer.config.secretValue')"
              :placeholder="tw('drawer.config.secretValue')"
              class="col-span-2"
              autocomplete="off"
            />
          </div>
        </div>
        <AuButton
          class="mt-3"
          size="sm"
          variant="secondary"
          :icon="Plus"
          :disabled="!canAct"
          @click="secretRows.push({ key: '', value: '' })"
        >
          {{ tw('drawer.config.addKey') }}
        </AuButton>
        <AuButton
          class="mt-3 block"
          :disabled="!canAct || !secretComplete || busy(target)"
          @click="commitSecret"
        >
          {{ tw('drawer.config.commitSecret') }}
        </AuButton>
      </AuCard>
    </template>
  </div>
</template>
