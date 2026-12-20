<script setup lang="ts">
import { Copy, KeyRound, Plus, Smartphone } from '@lucide/vue';
import {
  AuAlert,
  AuButton,
  AuCard,
  AuChip,
  AuField,
  AuInput,
  AuListRow,
  AuSegmented,
  AuSkeleton,
  confirm,
  type AuChipTone,
} from 'audhumla';
import { computed, onMounted, ref } from 'vue';
import { useI18n } from 'vue-i18n';

import { hub } from '../../api/hub';
import type { CreatedToken, DeviceInfo, MachineTokenInfo, SessionInfo } from '../../api/types';
import { locale } from '../../i18n';
import { useWebT } from '../../lib/webI18n';
import { formatRelative } from '../../utils/format';

/**
 * Who may act on this hub: the phones with the app, the machine tokens (bots, notification
 * producers) and the browser sessions. A new token is shown once, here.
 */
const { t } = useI18n();
const { tw } = useWebT();

const tokens = ref<MachineTokenInfo[] | null>(null);
const devices = ref<DeviceInfo[]>([]);
const sessions = ref<SessionInfo[] | null>(null);
const created = ref<CreatedToken | null>(null);
const copied = ref(false);
const error = ref('');
const now = ref(Math.floor(Date.now() / 1000));
const draft = ref<{ kind: 'service' | 'producer'; name: string }>({ kind: 'service', name: '' });

const active = computed(() =>
  (tokens.value ?? []).filter((tk) => tk.revoked_at === null && tk.kind !== 'device'),
);
const phones = computed(() => devices.value.filter((d) => d.revoked_at === null));

async function load() {
  now.value = Math.floor(Date.now() / 1000);
  const [tk, dv, ss] = await Promise.allSettled([hub.tokens(), hub.devices(), hub.sessions()]);
  tokens.value = tk.status === 'fulfilled' ? tk.value : [];
  devices.value = dv.status === 'fulfilled' ? dv.value : [];
  sessions.value = ss.status === 'fulfilled' ? ss.value : [];
}
onMounted(load);

async function create() {
  const name = draft.value.name.trim();
  if (!name) return;
  error.value = '';
  try {
    created.value = await hub.createToken({ kind: draft.value.kind, name });
    copied.value = false;
    draft.value.name = '';
  } catch {
    error.value = tw('access.createFail');
  }
  await load();
}
async function copy() {
  if (!created.value) return;
  try {
    await navigator.clipboard.writeText(created.value.token);
    copied.value = true;
  } catch {
    /* the token stays selectable */
  }
}
async function confirmThen(question: string, fn: () => Promise<unknown>) {
  const ok = await confirm({
    title: question,
    confirmLabel: tw('access.revoke'),
    cancelLabel: t('common.cancel'),
    tone: 'danger',
  });
  if (!ok) return;
  try {
    await fn();
  } catch {
    error.value = tw('access.revokeFail');
  }
  await load();
}
const revoke = (tk: MachineTokenInfo) =>
  confirmThen(t('access.revokeAsk', { name: tk.name }), async () => {
    await hub.revokeToken(tk.id);
    if (created.value?.id === tk.id) created.value = null;
  });
const revokeDevice = (d: DeviceInfo) =>
  confirmThen(t('access.revokeAsk', { name: d.name ?? d.model ?? `#${d.id}` }), () =>
    hub.revokeDevice(d.id),
  );
const endSession = (s: SessionInfo) =>
  confirmThen(t('access.endAsk'), () => hub.revokeSession(s.id));

const when = (ts: number | null) =>
  ts === null ? tw('access.never') : formatRelative(ts, now.value, locale.value);
function browserOf(ua: string | null) {
  if (!ua) return '—';
  const browser = /Firefox|Edg|Chrome|Safari/.exec(ua)?.[0]?.replace('Edg', 'Edge') ?? '';
  const os =
    /Android|iPhone|iPad|Mac OS X|Windows|Linux/.exec(ua)?.[0]?.replace('Mac OS X', 'macOS') ?? '';
  return [browser, os].filter(Boolean).join(' · ') || ua.slice(0, 40);
}
const PUSH_TONE: Record<DeviceInfo['push_state'], AuChipTone> = {
  ok: 'success',
  gone: 'warning',
  none: 'neutral',
};
</script>

<template>
  <div class="grid grid-cols-[minmax(0,1fr)] gap-5 p-4 pb-8">
    <AuAlert v-if="error" tone="danger">{{ error }}</AuAlert>

    <section class="grid grid-cols-[minmax(0,1fr)] gap-2">
      <h2 class="font-display text-lg">{{ tw('access.devices') }}</h2>
      <p v-if="tokens !== null && !phones.length" class="text-sm text-ink-muted">
        {{ tw('access.noDevices') }}
      </p>
      <AuListRow
        v-for="d in phones"
        :key="d.id"
        :label="d.name ?? d.model ?? `#${d.id}`"
        :sublabel="
          [
            d.owner,
            d.app_version && `v${d.app_version}`,
            tw('access.lastSeen', { when: when(d.last_used_at) }),
          ]
            .filter(Boolean)
            .join(' · ')
        "
      >
        <template #leading
          ><Smartphone class="size-5 text-ink-muted" aria-hidden="true"
        /></template>
        <template #trailing>
          <span class="grid justify-items-end gap-1">
            <AuChip size="sm" :tone="PUSH_TONE[d.push_state]">{{
              tw(`access.push.${d.push_state}`)
            }}</AuChip>
            <AuButton size="sm" variant="ghost" tone="danger" @click="revokeDevice(d)">{{
              tw('access.revoke')
            }}</AuButton>
          </span>
        </template>
      </AuListRow>
    </section>

    <section class="grid grid-cols-[minmax(0,1fr)] gap-2">
      <h2 class="font-display text-lg">{{ tw('access.tokens') }}</h2>
      <AuSkeleton v-if="tokens === null" class="h-16" />
      <p v-else-if="!active.length" class="text-sm text-ink-muted">{{ tw('access.noTokens') }}</p>
      <AuListRow
        v-for="tk in active"
        :key="tk.id"
        :label="tk.name"
        :sublabel="`${tk.prefix}… · ${tw('access.lastUsed', { when: when(tk.last_used_at) })}`"
      >
        <template #leading><KeyRound class="size-5 text-ink-muted" aria-hidden="true" /></template>
        <template #trailing>
          <span class="grid justify-items-end gap-1">
            <AuChip size="sm" :tone="tk.kind === 'producer' ? 'neutral' : 'success'">{{
              tw(`access.kind.${tk.kind}`)
            }}</AuChip>
            <AuButton size="sm" variant="ghost" tone="danger" @click="revoke(tk)">{{
              tw('access.revoke')
            }}</AuButton>
          </span>
        </template>
      </AuListRow>

      <AuCard v-if="created" class="border-accent">
        <p class="text-sm">{{ tw('access.onceWarning', { name: created.name }) }}</p>
        <p class="au-metric mt-2 rounded-ctl bg-surface-sunken p-2 text-xs break-all select-all">
          {{ created.token }}
        </p>
        <div class="mt-3 flex gap-2">
          <AuButton size="sm" variant="secondary" :icon="Copy" @click="copy">{{
            tw(copied ? 'access.copied' : 'access.copy')
          }}</AuButton>
          <AuButton size="sm" variant="ghost" @click="created = null">{{
            tw('access.done')
          }}</AuButton>
        </div>
      </AuCard>

      <AuCard>
        <form class="grid grid-cols-[minmax(0,1fr)] gap-3" @submit.prevent="create">
          <AuSegmented
            v-model="draft.kind"
            block
            :label="tw('access.kindLabel')"
            :items="[
              { value: 'service', label: tw('access.kind.service') },
              { value: 'producer', label: tw('access.kind.producer') },
            ]"
          />
          <p class="text-xs text-ink-muted">{{ tw(`access.kindHint.${draft.kind}`) }}</p>
          <AuField :label="t('nodes.name')">
            <AuInput
              v-model="draft.name"
              :placeholder="tw('access.namePlaceholder')"
              autocapitalize="off"
              spellcheck="false"
            />
          </AuField>
          <AuButton
            type="submit"
            variant="secondary"
            :icon="Plus"
            :disabled="!draft.name.trim()"
            class="justify-self-start"
          >
            {{ tw('access.create') }}
          </AuButton>
        </form>
      </AuCard>
    </section>

    <section v-if="sessions?.length" class="grid grid-cols-[minmax(0,1fr)] gap-2">
      <h2 class="font-display text-lg">{{ tw('access.sessions') }}</h2>
      <AuListRow
        v-for="s in sessions"
        :key="s.id"
        :label="browserOf(s.user_agent)"
        :sublabel="
          [s.ip, tw('access.lastSeen', { when: when(s.last_seen_at) })].filter(Boolean).join(' · ')
        "
      >
        <template #trailing>
          <AuButton size="sm" variant="ghost" tone="danger" @click="endSession(s)">{{
            tw('access.endSession')
          }}</AuButton>
        </template>
      </AuListRow>
    </section>
  </div>
</template>
