<script setup lang="ts">
import { Browser } from '@capacitor/browser';
import { Archive, ArchiveRestore, ExternalLink } from '@lucide/vue';
import { AuButton, AuChip, AuDialog, AuRelativeTime, AuSkeleton } from 'audhumla';
import { ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';

import { hub } from '../api/hub';
import type { HubAction, NotificationDetail } from '../api/types';
import { toneOf } from '../domain/inbox';
import { joinParts } from '../lib/format';
import { isAndroid } from '../native';
import { useActions } from '../stores/actions';
import { useInbox } from '../stores/inbox';

const props = defineProps<{ id: number | null; action: string | null }>();
const emit = defineEmits<{ close: [] }>();
const { t } = useI18n();
const inbox = useInbox();
const actions = useActions();

const open = ref(false);
const detail = ref<NotificationDetail | null>(null);
const loading = ref(false);
const missing = ref(false);

async function load(id: number) {
  open.value = true;
  loading.value = true;
  missing.value = false;
  detail.value = await inbox.detail(id);
  missing.value = !detail.value;
  loading.value = false;
  // Opened from a notification's button: that action, asked for once more here.
  const wanted = props.action && detail.value?.actions.find((a) => a.id === props.action);
  if (wanted) void runAction(wanted);
}

watch(
  () => props.id,
  (id) => (id === null ? (open.value = false) : void load(id)),
  { immediate: true },
);
watch(open, (value) => !value && emit('close'));

async function runAction(action: HubAction) {
  await actions.run(`notification-${props.id}-${action.id}`, {
    question: `${action.label}?`,
    description: detail.value?.title,
    confirmLabel: action.label,
    destructive: action.destructive,
    submit: () => hub.action(action.kind, action.target, action.params),
  });
}

async function openLink(url: string) {
  if (isAndroid) await Browser.open({ url });
  else window.open(url, '_blank', 'noopener');
}

async function toggleArchive() {
  if (!detail.value) return;
  if (detail.value.archived_at) await inbox.unarchive(detail.value.id);
  else await inbox.archive(detail.value.id);
  open.value = false;
}
</script>

<template>
  <AuDialog
    v-model:open="open"
    :title="detail?.title ?? t('nav.inbox')"
    presentation="sheet"
    size="lg"
  >
    <div v-if="loading" class="grid grid-cols-[minmax(0,1fr)] gap-3">
      <AuSkeleton class="h-5 w-2/3" />
      <AuSkeleton class="h-24" />
    </div>
    <p v-else-if="missing" class="text-ink-muted">{{ t('inbox.notFound') }}</p>
    <div v-else-if="detail" class="grid grid-cols-[minmax(0,1fr)] gap-5">
      <div class="flex flex-wrap items-center gap-2 text-sm text-ink-muted">
        <AuChip :tone="toneOf(detail.status)" size="sm" dot>{{
          t(`status.${detail.status}`, detail.status)
        }}</AuChip>
        <span>{{ joinParts(detail.project, detail.host) }}</span>
        <AuRelativeTime :value="detail.ts * 1000" class="ms-auto" />
      </div>
      <p v-if="detail.body" class="text-base whitespace-pre-wrap break-words text-ink">
        {{ detail.body }}
      </p>

      <div v-if="detail.actions.length" class="grid grid-cols-[minmax(0,1fr)] gap-2">
        <h3 class="au-caption">{{ t('inbox.actions') }}</h3>
        <div class="flex flex-wrap gap-2">
          <AuButton
            v-for="action in detail.actions"
            :key="action.id"
            :variant="action.destructive ? 'secondary' : 'primary'"
            :tone="action.destructive ? 'danger' : undefined"
            :loading="actions.running.has(`notification-${detail.id}-${action.id}`)"
            @click="runAction(action)"
          >
            {{ action.label }}
          </AuButton>
        </div>
      </div>

      <div class="flex flex-wrap gap-2">
        <AuButton
          v-if="detail.url"
          variant="secondary"
          :icon="ExternalLink"
          @click="openLink(detail.url)"
        >
          {{ t('inbox.openLink') }}
        </AuButton>
        <AuButton
          variant="ghost"
          :icon="detail.archived_at ? ArchiveRestore : Archive"
          @click="toggleArchive"
        >
          {{ detail.archived_at ? t('inbox.unarchive') : t('inbox.archive') }}
        </AuButton>
      </div>

      <div class="grid grid-cols-[minmax(0,1fr)] gap-2">
        <h3 class="au-caption">{{ t('inbox.deliveries') }}</h3>
        <p v-if="!detail.deliveries.length" class="text-sm text-ink-muted">
          {{ t('inbox.noDeliveries') }}
        </p>
        <ul v-else class="grid grid-cols-[minmax(0,1fr)] gap-1 text-sm">
          <li v-for="(d, i) in detail.deliveries" :key="i" class="flex items-center gap-2">
            <AuChip
              size="sm"
              :tone="
                d.status === 'sent'
                  ? 'success'
                  : d.status === 'failed' || d.status === 'gone'
                    ? 'danger'
                    : 'neutral'
              "
            >
              {{ d.status }}
            </AuChip>
            <span class="min-w-0 flex-1 truncate">{{ d.channel }} · {{ d.target }}</span>
            <span v-if="d.last_error" class="truncate text-danger">{{ d.last_error }}</span>
          </li>
        </ul>
      </div>
    </div>
  </AuDialog>
</template>
