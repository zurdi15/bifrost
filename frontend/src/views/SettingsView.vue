<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';

import { CSRF_HEADERS, api as hub } from '@/api/client';
import type { AlertKind } from '@/api/types';
import AccessSettings from '@/components/AccessSettings.vue';
import ThresholdSettings from '@/components/ThresholdSettings.vue';
import GitopsStatus from '@/components/GitopsStatus.vue';
import BfButton from '@/lib/primitives/BfButton.vue';
import BfChip from '@/lib/primitives/BfChip.vue';
import BfCard from '@/lib/structural/BfCard.vue';
import { useControlStore } from '@/stores/control';
import { useUiStore } from '@/stores/ui';

interface AlertRule {
  id: number;
  name: string;
  kind: string;
  min_severity: string;
  notifier: string;
  target: string;
  cooldown_s: number;
  enabled: boolean;
  match: Record<string, unknown> | null;
}

const { t } = useI18n();
const ui = useUiStore();
const control = useControlStore();

const rules = ref<AlertRule[]>([]);
const feedback = ref('');
const draft = reactive({
  name: '',
  kind: '*',
  min_severity: 'warning',
  notifier: 'inbox',
  target: '',
  match: '',
});

// A push rule reaches every phone unless told otherwise.
watch(
  () => draft.notifier,
  (notifier, before) => {
    if (notifier === 'push' && !draft.target.trim()) draft.target = '*';
    else if (before === 'push' && draft.target === '*') draft.target = '';
  },
);

// What a rule can match on comes from the hub's notification catalogue;
// prefix wildcards (deploy.*) are offered for every family it has.
const kinds = ref<AlertKind[]>([]);
const kindOptions = computed(() => {
  const families = [...new Set(kinds.value.map((k) => k.topic.split('.')[0]))].sort();
  return [
    { value: '*', label: t('alerts.anyKind') },
    ...families.map((f) => ({ value: `${f}.*`, label: `${f}.*` })),
    ...kinds.value.map((k) => ({ value: k.topic, label: `${k.topic} — ${k.label}` })),
  ];
});

/** "cronjob=backup, status=offline|degraded" → {cronjob: "backup", status: [...]}. */
function parseMatch(text: string): Record<string, string | string[]> | null {
  const out: Record<string, string | string[]> = {};
  for (const part of text.split(',')) {
    const [key, ...rest] = part.split('=');
    const value = rest.join('=').trim();
    if (!key?.trim() || !value) continue;
    out[key.trim()] = value.includes('|') ? value.split('|').map((v) => v.trim()) : value;
  }
  return Object.keys(out).length > 0 ? out : null;
}

function matchText(match: Record<string, unknown> | null): string {
  if (!match) return '';
  return Object.entries(match)
    .map(([k, v]) => `${k}=${Array.isArray(v) ? v.join('|') : String(v)}`)
    .join(', ');
}

async function api<T>(path: string, init?: RequestInit): Promise<T> {
  // Writes to rules need a login once the hub has OIDC (N12); reads never.
  if (init?.method && !(await control.ensureIdentity())) throw new Error('login');
  const response = await fetch(`/api/v1${path}`, {
    headers: { 'Content-Type': 'application/json', ...CSRF_HEADERS },
    ...init,
  });
  if (response.status === 401 && control.mode === 'oidc') control.login();
  if (!response.ok) throw new Error(String(response.status));
  return response.status === 204 ? (undefined as T) : response.json();
}

async function load(): Promise<void> {
  rules.value = await api<AlertRule[]>('/alert-rules');
}
onMounted(async () => {
  await load();
  try {
    kinds.value = await hub.alertKinds();
  } catch {
    /* the picker falls back to '*' */
  }
});

async function addRule(): Promise<void> {
  const needsTarget = draft.notifier !== 'inbox';
  if (!draft.name.trim() || (needsTarget && !draft.target.trim())) return;
  feedback.value = '';
  try {
    await api('/alert-rules', {
      method: 'POST',
      body: JSON.stringify({
        name: draft.name,
        kind: draft.kind,
        min_severity: draft.min_severity,
        notifier: draft.notifier,
        target: needsTarget ? draft.target : '',
        match: parseMatch(draft.match),
      }),
    });
  } catch {
    feedback.value = t('alerts.addFail');
    return;
  }
  draft.name = '';
  draft.target = '';
  draft.match = '';
  await load();
}

/** A write the hub may refuse (or a login may interrupt): the list is
 * re-read either way, and nothing is thrown at the click handler. */
async function write(path: string, init: RequestInit): Promise<void> {
  try {
    await api(path, init);
  } catch {
    /* refused or off to log in */
  }
  await load();
}

function toggle(rule: AlertRule): Promise<void> {
  return write(`/alert-rules/${rule.id}`, {
    method: 'PATCH',
    body: JSON.stringify({ enabled: !rule.enabled }),
  });
}

function remove(rule: AlertRule): Promise<void> {
  return write(`/alert-rules/${rule.id}`, { method: 'DELETE' });
}

async function test(rule: AlertRule): Promise<void> {
  feedback.value = '';
  try {
    await api(`/alert-rules/${rule.id}/test`, { method: 'POST' });
    feedback.value = t('alerts.testOk');
  } catch {
    feedback.value = t('alerts.testFail');
  }
}
</script>

<template>
  <section>
    <GitopsStatus class="gitops-card" />
    <AccessSettings v-if="control.mode === 'oidc' || control.mode === 'key'" />

    <header class="section-head">
      <h2 class="title">{{ t('alerts.title') }}</h2>
      <span v-if="feedback" class="feedback bf-metric">{{ feedback }}</span>
    </header>

    <!-- Adding rules is a layout-edit affordance, like every other "add". -->
    <BfCard v-if="ui.editing" class="add">
      <form class="form" @submit.prevent="addRule">
        <input v-model="draft.name" class="field" :placeholder="t('alerts.name')" required />
        <select v-model="draft.kind" class="field kind">
          <option v-for="kind in kindOptions" :key="kind.value" :value="kind.value">{{ kind.label }}</option>
        </select>
        <select v-model="draft.min_severity" class="field">
          <option value="warning">warning</option>
          <option value="info">info</option>
        </select>
        <select v-model="draft.notifier" class="field">
          <option value="inbox">{{ t('alerts.inboxOnly') }}</option>
          <option value="push">{{ t('alerts.push') }}</option>
          <option value="ntfy">ntfy</option>
          <option value="webhook">webhook</option>
          <option value="telegram">telegram</option>
        </select>
        <input
          v-if="draft.notifier !== 'inbox'"
          v-model="draft.target"
          class="field target bf-metric"
          :placeholder="
            draft.notifier === 'push'
              ? t('alerts.pushTarget')
              : draft.notifier === 'ntfy'
              ? 'https://ntfy.sh/mi-topic'
              : draft.notifier === 'telegram'
                ? 'chat id (p.ej. -100123456789)'
                : 'https://…/webhook'
          "
          required
        />
        <input
          v-model="draft.match"
          class="field match bf-metric"
          :placeholder="t('alerts.matchPlaceholder')"
          :aria-label="t('alerts.match')"
        />
        <BfButton size="sm" variant="primary">{{ t('alerts.add') }}</BfButton>
      </form>
    </BfCard>

    <p v-if="rules.length === 0" class="empty">{{ t('alerts.empty') }}</p>

    <div class="rules bf-stagger">
      <BfCard v-for="(rule, i) in rules" :key="rule.id" class="rule" :style="{ '--i': i }">
        <span class="name">{{ rule.name }}</span>
        <BfChip tone="brand" mono>{{ rule.kind }}</BfChip>
        <BfChip :tone="rule.min_severity === 'warning' ? 'warn' : 'neutral'">
          ≥ {{ rule.min_severity }}
        </BfChip>
        <BfChip mono>{{ rule.notifier === 'inbox' ? t('alerts.inboxOnly') : rule.notifier }}</BfChip>
        <BfChip v-if="rule.match" mono>{{ matchText(rule.match) }}</BfChip>
        <span class="target bf-metric">{{ rule.target }}</span>
        <span class="spacer" />
        <BfButton v-if="rule.notifier !== 'inbox'" size="sm" @click="test(rule)">{{ t('alerts.test') }}</BfButton>
        <BfButton size="sm" @click="toggle(rule)">
          {{ rule.enabled ? t('alerts.disable') : t('alerts.enable') }}
        </BfButton>
        <BfButton size="sm" @click="remove(rule)">✕</BfButton>
      </BfCard>
    </div>

    <ThresholdSettings />
  </section>
</template>

<style scoped>
.gitops-card {
  margin-top: 1rem;
}
.section-head {
  display: flex;
  align-items: center;
  gap: 0.75rem;
  margin: 1rem 0 1.1rem;
}
.title {
  margin: 0;
  font-size: 0.85rem;
  font-weight: 650;
  text-transform: uppercase;
  letter-spacing: 0.14em;
  color: var(--bf-ink-secondary);
}
.feedback {
  font-size: 0.75rem;
  color: var(--bf-brand);
}
.add {
  margin-bottom: 1rem;
}
.form {
  display: flex;
  gap: 0.4rem;
  flex-wrap: wrap;
  align-items: center;
}
.field {
  font: inherit;
  font-size: 0.8rem;
  padding: 0.32rem 0.6rem;
  background: var(--bf-surface-sunken);
  border: 1px solid var(--bf-line);
  border-radius: var(--bf-radius-ctl);
  color: var(--bf-ink);
}
.field:focus {
  border-color: var(--bf-brand);
  outline: none;
}
.target {
  min-width: 16rem;
  flex: 1;
}
.kind {
  max-width: 20rem;
}
.match {
  min-width: 12rem;
}
.empty {
  color: var(--bf-ink-muted);
  padding: 2rem 0;
  text-align: center;
}
.rules {
  display: flex;
  flex-direction: column;
  gap: 0.6rem;
}
.rule {
  display: flex;
  align-items: center;
  gap: 0.6rem;
  flex-wrap: wrap;
}
.rule.name {
  font-weight: 600;
}
.name {
  font-weight: 600;
  color: var(--bf-ink-strong);
  font-size: 0.9rem;
}
.rule .target {
  font-size: 0.72rem;
  color: var(--bf-ink-muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 24rem;
}
.spacer {
  flex: 1;
}
</style>
