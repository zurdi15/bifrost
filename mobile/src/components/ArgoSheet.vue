<script setup lang="ts">
import { RefreshCw, RotateCcw, Undo2 } from '@lucide/vue';
import { AuAlert, AuButton, AuChip, AuDialog, AuRelativeTime, AuStatusDot } from 'audhumla';
import { computed, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';

import { hub } from '../api/hub';
import type { ArgoApp } from '../api/types';
import { deploysOf, healthTone, rollbackOf, shortRev, syncTone } from '../domain/argo';
import { toneOf } from '../domain/inbox';
import { useActions } from '../stores/actions';
import { useInbox } from '../stores/inbox';

const props = defineProps<{ app: ArgoApp | null; target: string | null }>();
const emit = defineEmits<{ close: [] }>();
const { t } = useI18n();
const actions = useActions();
const inbox = useInbox();

const open = ref(false);
watch(
  () => props.app?.name,
  (name) => (open.value = !!name),
  { immediate: true },
);
watch(open, (value) => !value && emit('close'));

const deploys = computed(() =>
  props.app ? deploysOf(props.app.name, inbox.items).slice(0, 5) : [],
);
const rollback = computed(() => rollbackOf(deploys.value));

type Op = 'refresh' | 'hardRefresh' | 'syncNow';
const OPS: Record<Op, { kind: string; params: Record<string, unknown> }> = {
  refresh: { kind: 'argo.refresh', params: {} },
  hardRefresh: { kind: 'argo.refresh', params: { hard: true } },
  syncNow: { kind: 'argo.sync', params: {} },
};

async function run(op: Op) {
  const app = props.app;
  const target = props.target;
  if (!app || !target) return;
  const label = t(`argo.${op}`);
  await actions.run(`argo:${app.name}:${op}`, {
    question: t('argo.confirm', { verb: label, name: app.name }),
    confirmLabel: label,
    submit: () => hub.action(OPS[op].kind, target, OPS[op].params),
  });
}

async function revert() {
  const app = props.app;
  const back = rollback.value;
  if (!app || !back) return;
  await actions.run(`argo:${app.name}:revert`, {
    question: t('argo.revertConfirm', { name: app.name }),
    description: t('argo.revertHint'),
    confirmLabel: t('argo.revert'),
    destructive: true,
    submit: () => hub.action(back.kind, back.target, back.params),
  });
}
</script>

<template>
  <AuDialog
    v-if="props.app"
    v-model:open="open"
    :title="props.app.name"
    :description="props.app.namespace ?? undefined"
    presentation="sheet"
    size="lg"
  >
    <div class="grid grid-cols-[minmax(0,1fr)] gap-5">
      <div class="flex flex-wrap gap-2">
        <AuChip :tone="syncTone(props.app.sync_status)" dot>{{
          props.app.sync_status ?? '—'
        }}</AuChip>
        <AuChip :tone="healthTone(props.app.health_status)" dot>{{
          props.app.health_status ?? '—'
        }}</AuChip>
      </div>
      <dl class="grid grid-cols-[minmax(0,1fr)] gap-2 text-sm">
        <div class="grid grid-cols-[minmax(0,1fr)] gap-0.5">
          <dt class="au-caption">{{ t('argo.revision') }}</dt>
          <dd class="au-metric">
            {{ shortRev(props.app.revision)
            }}<template v-if="props.app.target_revision">
              · {{ props.app.target_revision }}</template
            >
          </dd>
        </div>
        <div v-if="props.app.path" class="grid grid-cols-[minmax(0,1fr)] gap-0.5">
          <dt class="au-caption">{{ t('argo.path') }}</dt>
          <dd class="au-metric break-all">{{ props.app.path }}</dd>
        </div>
        <div v-if="props.app.conditions.length" class="grid grid-cols-[minmax(0,1fr)] gap-0.5">
          <dt class="au-caption">{{ t('argo.conditions') }}</dt>
          <dd v-for="(c, i) in props.app.conditions" :key="i" class="text-warning">
            {{ c.type }}: {{ c.message }}
          </dd>
        </div>
      </dl>

      <AuAlert v-if="!props.target" tone="info">{{ t('argo.cannotOperate') }}</AuAlert>
      <div v-else class="flex flex-wrap gap-2">
        <AuButton
          :icon="RefreshCw"
          variant="secondary"
          :loading="actions.running.has(`argo:${props.app.name}:refresh`)"
          @click="run('refresh')"
        >
          {{ t('argo.refresh') }}
        </AuButton>
        <AuButton
          :icon="RefreshCw"
          variant="secondary"
          :loading="actions.running.has(`argo:${props.app.name}:hardRefresh`)"
          @click="run('hardRefresh')"
        >
          {{ t('argo.hardRefresh') }}
        </AuButton>
        <AuButton
          :icon="RotateCcw"
          :loading="actions.running.has(`argo:${props.app.name}:syncNow`)"
          @click="run('syncNow')"
        >
          {{ t('argo.syncNow') }}
        </AuButton>
        <AuButton
          v-if="rollback"
          :icon="Undo2"
          variant="secondary"
          tone="danger"
          :loading="actions.running.has(`argo:${props.app.name}:revert`)"
          @click="revert"
        >
          {{ t('argo.revert') }}
        </AuButton>
      </div>

      <div class="grid grid-cols-[minmax(0,1fr)] gap-2">
        <h3 class="au-caption">{{ t('argo.deploys') }}</h3>
        <p v-if="!deploys.length" class="text-sm text-ink-muted">{{ t('argo.noDeploys') }}</p>
        <ul v-else class="grid grid-cols-[minmax(0,1fr)] gap-2 text-sm">
          <li v-for="d in deploys" :key="d.id" class="flex items-center gap-2">
            <AuStatusDot :tone="toneOf(d.status)" :label="t(`status.${d.status}`, d.status)" />
            <span class="min-w-0 flex-1 truncate">{{ d.title }}</span>
            <AuRelativeTime :value="d.ts * 1000" class="text-xs text-ink-muted" />
          </li>
        </ul>
      </div>
    </div>
  </AuDialog>
</template>
