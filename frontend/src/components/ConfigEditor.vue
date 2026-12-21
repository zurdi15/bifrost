<script setup lang="ts">
import { AuButton } from 'audhumla';
import { computed, reactive, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { mdiClose, mdiLockOutline, mdiPlus, mdiSourceCommit } from '@mdi/js';

import { ApiError, api } from '@/api/client';
import type { GitopsConfig } from '@/api/types';
import BfChip from '@/lib/primitives/BfChip.vue';
import BfIcon from '@/lib/primitives/BfIcon.vue';
import BfCard from '@/lib/structural/BfCard.vue';
import { useControlStore } from '@/stores/control';
import { useLiveStore } from '@/stores/live';

// ConfigMap and Secret editors for a k8s app (docs/control-plane.md, F12).
// Both are commits: the ConfigMap edit sends only what changed (removed
// keys as null); the Secret edit rewrites the whole file, because sops only
// ever shows key names — every value must be typed again.
const props = defineProps<{ target: string; name: string }>();

const { t } = useI18n();
const control = useControlStore();
const live = useLiveStore();

const config = ref<GitopsConfig | null>(null);
const state = ref<'loading' | 'ok' | 'error' | 'off'>('loading');
const error = ref('');

interface Row {
  key: string;
  value: string;
}
const cmRows = reactive<Row[]>([]);
const cmOriginal = ref<Record<string, string>>({});
const cmCreating = ref(false);
const secretRows = reactive<Row[]>([]);
const secretKeys = ref<string[]>([]);

async function load(): Promise<void> {
  state.value = 'loading';
  try {
    config.value = await api.gitopsConfig(props.target);
    cmOriginal.value = { ...(config.value.configmap?.data ?? {}) };
    cmRows.splice(0, cmRows.length, ...Object.entries(cmOriginal.value).map(([key, value]) => ({ key, value })));
    cmCreating.value = false;
    secretKeys.value = config.value.secret?.keys ?? [];
    secretRows.splice(0, secretRows.length, ...secretKeys.value.map((key) => ({ key, value: '' })));
    state.value = 'ok';
  } catch (err) {
    if (err instanceof ApiError && err.status === 404) {
      state.value = 'off';
      return;
    }
    error.value = err instanceof ApiError ? (err.detail ?? err.message) : String(err);
    state.value = 'error';
  }
}
watch(() => props.target, load, { immediate: true });
// A commit on this target moved the files: reload once the action is done.
watch(
  () =>
    control.recent
      .filter((a) => a.target === props.target && a.status !== 'queued' && a.status !== 'running')
      .map((a) => a.id)
      .join(','),
  load,
);
watch(() => live.gitopsVersion, load);

// ── ConfigMap ──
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
const cmRestart = ref(true);
const busy = computed(() => control.isBusy(props.target));
const showConfigmap = computed(() => !!config.value?.configmap || cmCreating.value);

async function commitConfig(): Promise<void> {
  if (cmChanges.value === 0 || busy.value) return;
  await control.run(
    'gitops.config.set',
    props.target,
    t('drawer.config.commitLabel', { name: props.name }),
    { data: cmData.value, restart: cmRestart.value },
  );
}

// ── Secret ──
const secretComplete = computed(
  () => secretRows.length > 0 && secretRows.every((r) => !r.key.trim() || r.value !== ''),
);
const secretTouched = computed(() => secretRows.some((r) => r.value !== '' || !secretKeys.value.includes(r.key)));
async function commitSecret(): Promise<void> {
  if (!secretComplete.value || busy.value) return;
  const data: Record<string, string> = {};
  for (const row of secretRows) if (row.key.trim()) data[row.key.trim()] = row.value;
  await control.run(
    'gitops.secret.set',
    props.target,
    t('drawer.config.secretLabel', { name: props.name }),
    { data },
  );
}
</script>

<template>
  <div class="editors">
    <p v-if="state === 'loading'" class="muted">{{ t('drawer.inspect.loading') }}</p>
    <p v-else-if="state === 'off'" class="muted">{{ t('gitops.offHint') }}</p>
    <p v-else-if="state === 'error'" class="err">{{ error }}</p>
    <template v-else-if="config">
      <BfCard class="editor">
        <header class="head">
          <h3 class="card-title">{{ t('drawer.config.configmap') }}</h3>
          <span v-if="config.configmap" class="file bf-metric">{{ config.configmap.file }}</span>
          <span class="spacer" />
          <BfChip v-if="cmChanges > 0" tone="brand" mono>{{ t('drawer.config.changes', { n: cmChanges }) }}</BfChip>
        </header>
        <template v-if="showConfigmap">
          <div v-for="(row, i) in cmRows" :key="i" class="row">
            <input v-model="row.key" class="field bf-metric" :placeholder="t('scaffold.key')" spellcheck="false" />
            <input v-model="row.value" class="field bf-metric" :placeholder="t('scaffold.value')" spellcheck="false" />
            <button type="button" class="x" :aria-label="t('scaffold.remove')" @click="cmRows.splice(i, 1)">
              <BfIcon :path="mdiClose" :size="13" />
            </button>
          </div>
          <div class="actions">
            <AuButton variant="secondary" size="sm" type="button" @click="cmRows.push({ key: '', value: '' })">
              <BfIcon :path="mdiPlus" :size="13" />
              {{ t('drawer.config.addKey') }}
            </AuButton>
            <span class="spacer" />
            <label class="check">
              <input v-model="cmRestart" type="checkbox" />
              {{ t('drawer.config.restart') }}
            </label>
            <AuButton
              size="sm"
              variant="primary"
              type="button"
              :disabled="cmChanges === 0 || busy || !control.enabled"
              @click="commitConfig"
            >
              <BfIcon :path="mdiSourceCommit" :size="13" />
              {{ t('drawer.config.commit') }}
            </AuButton>
          </div>
        </template>
        <div v-else class="empty-row">
          <span class="muted">{{ t('drawer.config.noConfigmap') }}</span>
          <AuButton variant="secondary" size="sm" type="button" :disabled="!control.enabled" @click="cmCreating = true; cmRows.push({ key: '', value: '' })">
            <BfIcon :path="mdiPlus" :size="13" />
            {{ t('drawer.config.createConfigmap') }}
          </AuButton>
        </div>
      </BfCard>

      <BfCard class="editor">
        <header class="head">
          <h3 class="card-title">{{ t('drawer.config.secrets') }}</h3>
          <span v-if="config.secret" class="file bf-metric">{{ config.secret.file }}</span>
          <span class="spacer" />
          <BfChip tone="unknown" mono>
            <BfIcon :path="mdiLockOutline" :size="11" />
            {{ t('drawer.config.writeOnly') }}
          </BfChip>
        </header>
        <p class="hint">{{ t('drawer.config.secretsHint') }}</p>
        <div v-for="(row, i) in secretRows" :key="i" class="row">
          <input
            v-model="row.key"
            class="field bf-metric"
            :placeholder="t('scaffold.key')"
            :readonly="secretKeys.includes(row.key) && row.key !== ''"
            spellcheck="false"
          />
          <input
            v-model="row.value"
            class="field bf-metric"
            :class="{ bad: row.key.trim() && !row.value && secretTouched }"
            type="password"
            autocomplete="new-password"
            :placeholder="t('drawer.config.secretValue')"
          />
          <button type="button" class="x" :aria-label="t('scaffold.remove')" @click="secretRows.splice(i, 1)">
            <BfIcon :path="mdiClose" :size="13" />
          </button>
        </div>
        <div class="actions">
          <AuButton variant="secondary" size="sm" type="button" @click="secretRows.push({ key: '', value: '' })">
            <BfIcon :path="mdiPlus" :size="13" />
            {{ t('drawer.config.addKey') }}
          </AuButton>
          <span class="spacer" />
          <AuButton
            size="sm"
            variant="primary"
            type="button"
            :disabled="!secretComplete || busy || !control.enabled"
            @click="commitSecret"
          >
            <BfIcon :path="mdiSourceCommit" :size="13" />
            {{ t('drawer.config.commitSecret') }}
          </AuButton>
        </div>
      </BfCard>
    </template>
  </div>
</template>

<style scoped>
.editors {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(20rem, 1fr));
  gap: 1rem;
  margin-bottom: 1rem;
}
.editor {
  display: flex;
  flex-direction: column;
  gap: 0.45rem;
  min-width: 0;
}
.head {
  display: flex;
  align-items: center;
  gap: 0.6rem;
  flex-wrap: wrap;
}
.card-title {
  margin: 0;
  font-size: 0.72rem;
  font-weight: 650;
  text-transform: uppercase;
  letter-spacing: 0.14em;
  color: var(--bf-ink-secondary);
}
.file {
  font-size: 0.68rem;
  color: var(--bf-ink-faint);
}
.spacer {
  flex: 1;
}
.hint {
  margin: 0;
  font-size: 0.72rem;
  color: var(--bf-ink-muted);
}
.row {
  display: flex;
  gap: 0.4rem;
  align-items: center;
}
.field {
  flex: 1;
  min-width: 0;
  font: inherit;
  font-size: 0.78rem;
  padding: 0.3rem 0.55rem;
  background: var(--bf-surface-sunken);
  border: 1px solid var(--bf-line);
  border-radius: var(--bf-radius-ctl);
  color: var(--bf-ink);
  transition: border-color var(--bf-dur-150);
}
.field:focus {
  border-color: var(--bf-brand);
  outline: none;
}
.field:read-only {
  color: var(--bf-ink-secondary);
}
.field.bad {
  border-color: var(--bf-status-down);
}
.x {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 26px;
  height: 26px;
  flex: none;
  border: 1px solid var(--bf-line);
  border-radius: var(--bf-radius-ctl);
  background: transparent;
  color: var(--bf-ink-muted);
  cursor: pointer;
  transition: color var(--bf-dur-150);
}
.x:hover {
  color: var(--bf-status-down);
}
.actions {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  flex-wrap: wrap;
  padding-top: 0.2rem;
}
.check {
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  font-size: 0.74rem;
  color: var(--bf-ink-secondary);
}
.empty-row {
  display: flex;
  align-items: center;
  gap: 0.6rem;
  flex-wrap: wrap;
}
.muted {
  margin: 0;
  font-size: 0.78rem;
  color: var(--bf-ink-muted);
}
.err {
  margin: 0;
  font-size: 0.78rem;
  color: var(--bf-status-down);
}
</style>
