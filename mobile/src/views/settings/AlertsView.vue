<script setup lang="ts">
import { BellRing, Plus, Send, Trash2 } from '@lucide/vue';
import {
  AuAlert,
  AuButton,
  AuCard,
  AuChip,
  AuEmptyState,
  AuField,
  AuIconButton,
  AuInput,
  AuSelect,
  AuSkeleton,
  AuSwitch,
  toast,
} from 'audhumla';
import { computed, onMounted, reactive, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';

import type { AlertRule } from '../../api/extra';
import { hub } from '../../api/hub';
import type { AlertKind } from '../../api/types';
import { useWebT } from '../../lib/webI18n';

/** The hub's alert rules: what reaches the inbox, the phones, ntfy, a webhook or Telegram. */
const { t } = useI18n();
const { tw } = useWebT();
const rules = ref<AlertRule[] | null>(null);
const kinds = ref<AlertKind[]>([]);
const error = ref('');

async function load() {
  try {
    rules.value = await hub.alertRules();
  } catch (e) {
    error.value = (e as Error).message;
    rules.value ??= [];
  }
}
onMounted(async () => {
  await load();
  kinds.value = await hub.alertKinds().catch(() => []);
});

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
const kindItems = computed(() => {
  const families = [...new Set(kinds.value.map((k) => k.topic.split('.')[0] ?? k.topic))].sort();
  return [
    { value: '*', label: tw('alerts.anyKind') },
    ...families.map((f) => ({ value: `${f}.*`, label: `${f}.*` })),
    ...kinds.value.map((k) => ({ value: k.topic, label: `${k.topic} — ${k.label}` })),
  ];
});
const SEVERITIES = [
  { value: 'warning', label: 'warning' },
  { value: 'info', label: 'info' },
];
const notifiers = computed(() => [
  { value: 'inbox', label: tw('alerts.inboxOnly') },
  { value: 'push', label: tw('alerts.push') },
  { value: 'ntfy', label: 'ntfy' },
  { value: 'webhook', label: 'webhook' },
  { value: 'telegram', label: 'telegram' },
]);
const targetPlaceholder = computed(
  () =>
    ({
      push: tw('alerts.pushTarget'),
      ntfy: 'https://ntfy.sh/mi-topic',
      telegram: 'chat id (-100123456789)',
    })[draft.notifier] ?? 'https://…/webhook',
);

/** "cronjob=backup, status=offline|degraded" → {cronjob: "backup", status: [...]}. */
function parseMatch(text: string): Record<string, string | string[]> | null {
  const out: Record<string, string | string[]> = {};
  for (const part of text.split(',')) {
    const [key, ...rest] = part.split('=');
    const value = rest.join('=').trim();
    if (!key?.trim() || !value) continue;
    out[key.trim()] = value.includes('|') ? value.split('|').map((v) => v.trim()) : value;
  }
  return Object.keys(out).length ? out : null;
}
const matchText = (match: Record<string, unknown> | null) =>
  match
    ? Object.entries(match)
        .map(([k, v]) => `${k}=${Array.isArray(v) ? v.join('|') : String(v)}`)
        .join(', ')
    : '';

const adding = ref(false);
const busy = ref(false);
const canAdd = computed(
  () => !!draft.name.trim() && (draft.notifier === 'inbox' || !!draft.target.trim()),
);
async function add() {
  if (!canAdd.value) return;
  busy.value = true;
  try {
    await hub.createAlertRule({
      name: draft.name.trim(),
      kind: draft.kind,
      min_severity: draft.min_severity,
      notifier: draft.notifier,
      target: draft.notifier === 'inbox' ? '' : draft.target.trim(),
      match: parseMatch(draft.match),
    });
    Object.assign(draft, { name: '', target: draft.notifier === 'push' ? '*' : '', match: '' });
    adding.value = false;
    await load();
  } catch {
    toast({ title: tw('alerts.addFail'), tone: 'danger' });
  } finally {
    busy.value = false;
  }
}
async function write(fn: () => Promise<unknown>) {
  try {
    await fn();
  } catch (e) {
    toast({ title: t('actions.refused'), description: (e as Error).message, tone: 'danger' });
  }
  await load();
}
const toggle = (rule: AlertRule) =>
  write(() => hub.patchAlertRule(rule.id, { enabled: !rule.enabled }));
const remove = (rule: AlertRule) => write(() => hub.deleteAlertRule(rule.id));
async function test(rule: AlertRule) {
  try {
    await hub.testAlertRule(rule.id);
    toast({ title: tw('alerts.testOk'), tone: 'success' });
  } catch {
    toast({ title: tw('alerts.testFail'), tone: 'danger' });
  }
}
</script>

<template>
  <div class="grid grid-cols-[minmax(0,1fr)] gap-3 p-4 pb-8">
    <AuAlert v-if="error" tone="danger">{{ error }}</AuAlert>
    <template v-if="rules === null"><AuSkeleton v-for="n in 3" :key="n" class="h-24" /></template>
    <AuEmptyState
      v-else-if="!rules.length"
      :icon="BellRing"
      :title="tw('alerts.empty')"
      class="py-12"
    />
    <AuCard
      v-for="rule in rules ?? []"
      :key="rule.id"
      :class="rule.enabled ? undefined : 'opacity-60'"
    >
      <div class="flex items-center gap-2">
        <span class="min-w-0 flex-1 truncate font-medium">{{ rule.name }}</span>
        <AuSwitch
          :model-value="rule.enabled"
          :aria-label="tw(rule.enabled ? 'alerts.disable' : 'alerts.enable')"
          @update:model-value="toggle(rule)"
        />
      </div>
      <div class="mt-2 flex flex-wrap gap-1.5">
        <AuChip size="sm" class="au-metric">{{ rule.kind }}</AuChip>
        <AuChip size="sm" :tone="rule.min_severity === 'warning' ? 'warning' : 'neutral'"
          >≥ {{ rule.min_severity }}</AuChip
        >
        <AuChip size="sm" class="au-metric">{{
          rule.notifier === 'inbox' ? tw('alerts.inboxOnly') : rule.notifier
        }}</AuChip>
      </div>
      <p v-if="rule.target" class="au-metric mt-1.5 text-xs break-all text-ink-muted">
        {{ rule.target }}
      </p>
      <p v-if="rule.match" class="au-metric mt-0.5 text-xs break-all text-ink-muted">
        {{ matchText(rule.match) }}
      </p>
      <div class="mt-2 flex justify-end gap-1">
        <AuButton
          v-if="rule.notifier !== 'inbox'"
          size="sm"
          variant="ghost"
          :icon="Send"
          @click="test(rule)"
          >{{ tw('alerts.test') }}</AuButton
        >
        <AuIconButton
          :icon="Trash2"
          variant="ghost"
          :label="t('common.delete')"
          @click="remove(rule)"
        />
      </div>
    </AuCard>

    <AuButton
      v-if="!adding"
      variant="ghost"
      :icon="Plus"
      class="justify-self-start"
      @click="adding = true"
      >{{ tw('alerts.add') }}</AuButton
    >
    <AuCard v-else>
      <form class="grid grid-cols-[minmax(0,1fr)] gap-3" @submit.prevent="add">
        <AuField :label="tw('alerts.name')">
          <AuInput v-model="draft.name" />
        </AuField>
        <AuField :label="t('alerts.kind')">
          <AuSelect v-model="draft.kind" :label="t('alerts.kind')" :items="kindItems" />
        </AuField>
        <AuField :label="t('alerts.severity')">
          <AuSelect
            v-model="draft.min_severity"
            :label="t('alerts.severity')"
            :items="SEVERITIES"
          />
        </AuField>
        <AuField :label="t('alerts.notifier')">
          <AuSelect v-model="draft.notifier" :label="t('alerts.notifier')" :items="notifiers" />
        </AuField>
        <AuField v-if="draft.notifier !== 'inbox'" :label="t('alerts.target')">
          <AuInput
            v-model="draft.target"
            :placeholder="targetPlaceholder"
            class="au-metric"
            autocapitalize="off"
            spellcheck="false"
          />
        </AuField>
        <AuField :label="tw('alerts.match')">
          <AuInput
            v-model="draft.match"
            :placeholder="tw('alerts.matchPlaceholder')"
            class="au-metric"
            autocapitalize="off"
            spellcheck="false"
          />
        </AuField>
        <div class="flex gap-2">
          <AuButton type="submit" :loading="busy" :disabled="!canAdd">{{
            tw('alerts.add')
          }}</AuButton>
          <AuButton variant="ghost" @click="adding = false">{{ t('common.cancel') }}</AuButton>
        </div>
      </form>
    </AuCard>
  </div>
</template>
