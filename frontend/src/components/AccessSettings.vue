<script setup lang="ts">
import { WEB_TONE } from '@/tokens';
import { AuButton, AuCard, AuChip } from 'audhumla';
import { computed, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { Copy } from '@lucide/vue';

import { api } from '@/api/client';
import type { CreatedToken, DeviceInfo, MachineTokenInfo, SessionInfo } from '@/api/types';
import BfIcon from '@/lib/primitives/BfIcon.vue';
import ConnectPhone from '@/components/ConnectPhone.vue';
import { useControlStore } from '@/stores/control';
import { formatRelative } from '@/utils/format';

// Settings → Access (docs/notifications.md, F17): the machine tokens that
// may act on this hub (the app's devices, bots, notification producers) and
// the signed-in user's browser sessions. A new token is shown once, here.
const { t, locale } = useI18n();
const control = useControlStore();

const tokens = ref<MachineTokenInfo[]>([]);
const devices = ref<DeviceInfo[]>([]);
const sessions = ref<SessionInfo[]>([]);
const created = ref<CreatedToken | null>(null);
const copied = ref(false);
const error = ref('');
const draft = ref<{ kind: 'service' | 'producer'; name: string }>({
  kind: 'service',
  name: '',
});
const now = ref(Math.floor(Date.now() / 1000));

// Phones have their own list (with their push state): not repeated here.
const active = computed(() =>
  tokens.value.filter((tk) => tk.revoked_at === null && tk.kind !== 'device'),
);
const phones = computed(() => devices.value.filter((d) => d.revoked_at === null));

async function load(): Promise<void> {
  now.value = Math.floor(Date.now() / 1000);
  if (!control.unlocked) return;
  try {
    tokens.value = await api.tokens();
  } catch {
    tokens.value = [];
  }
  try {
    devices.value = await api.devices();
  } catch {
    devices.value = [];
  }
  if (control.signedIn) {
    try {
      sessions.value = await api.sessions();
    } catch {
      sessions.value = [];
    }
  }
}
onMounted(load);
watch(() => control.unlocked, load);

async function unlock(): Promise<void> {
  if (await control.ensureUnlocked()) await load();
}

async function create(): Promise<void> {
  const name = draft.value.name.trim();
  if (!name) return;
  error.value = '';
  if (!(await control.ensureUnlocked())) return;
  try {
    created.value = await api.createToken({ kind: draft.value.kind, name });
    copied.value = false;
    draft.value.name = '';
  } catch {
    error.value = t('access.createFail');
  }
  await load();
}

async function copy(): Promise<void> {
  if (!created.value) return;
  try {
    await navigator.clipboard.writeText(created.value.token);
    copied.value = true;
  } catch {
    /* no clipboard (http): the token is selectable */
  }
}

async function revoke(token: MachineTokenInfo): Promise<void> {
  if (!(await control.ensureUnlocked())) return;
  try {
    await api.revokeToken(token.id);
  } catch {
    error.value = t('access.revokeFail');
  }
  if (created.value?.id === token.id) created.value = null;
  await load();
}

async function revokeDevice(device: DeviceInfo): Promise<void> {
  if (!(await control.ensureUnlocked())) return;
  try {
    await api.revokeDevice(device.id);
  } catch {
    error.value = t('access.revokeFail');
  }
  await load();
}

const pushTone = (state: DeviceInfo['push_state']) =>
  state === 'ok' ? 'up' : state === 'gone' ? 'warn' : 'neutral';

async function endSession(session: SessionInfo): Promise<void> {
  try {
    await api.revokeSession(session.id);
  } catch {
    error.value = t('access.revokeFail');
  }
  await load();
}

const when = (ts: number | null): string =>
  ts === null ? t('access.never') : formatRelative(ts, now.value, String(locale.value));

/** "Firefox on Linux"-ish, without a user-agent parser. */
function browserOf(ua: string | null): string {
  if (!ua) return '—';
  const browser = /Firefox|Edg|Chrome|Safari/.exec(ua)?.[0]?.replace('Edg', 'Edge') ?? '';
  const os =
    /Android|iPhone|iPad|Mac OS X|Windows|Linux/.exec(ua)?.[0]?.replace('Mac OS X', 'macOS') ?? '';
  return [browser, os].filter(Boolean).join(' · ') || ua.slice(0, 40);
}

const tone = (kind: string) =>
  kind === 'device' ? 'brand' : kind === 'producer' ? 'neutral' : 'up';
</script>

<template>
  <section class="access">
    <header class="section-head">
      <h2 class="title">{{ t('access.title') }}</h2>
      <span v-if="error" class="error bf-metric">{{ error }}</span>
    </header>

    <AuCard v-if="!control.unlocked" class="locked">
      <span>{{ t('access.loginHint') }}</span>
      <AuButton size="sm" variant="primary" @click="unlock">
        {{ t('identity.login') }}
      </AuButton>
    </AuCard>

    <template v-else>
      <AuCard v-if="created" class="created bf-rise-in">
        <p class="warn">
          {{ t('access.onceWarning', { name: created.name }) }}
        </p>
        <div class="secret-row">
          <code class="secret bf-metric">{{ created.token }}</code>
          <AuButton variant="secondary" size="sm" :aria-label="t('access.copy')" @click="copy">
            <BfIcon :icon="Copy" :size="14" />
            {{ copied ? t('access.copied') : t('access.copy') }}
          </AuButton>
          <AuButton variant="secondary" size="sm" @click="created = null">{{ t('access.done') }}</AuButton>
        </div>
      </AuCard>

      <h3 class="sub">{{ t('access.devices') }}</h3>
      <p v-if="phones.length === 0" class="empty">
        {{ t('access.noDevices') }}
      </p>
      <ul v-else class="rows">
        <li v-for="device in phones" :key="device.id" class="row">
          <span class="name">{{ device.name }}</span>
          <span class="prefix bf-metric">#{{ device.id }}</span>
          <AuChip size="sm" :tone="WEB_TONE[pushTone(device.push_state)]" :title="device.push_host ?? undefined">
            {{ t(`access.push.${device.push_state}`) }}
          </AuChip>
          <span v-if="device.owner" class="meta">{{ device.owner }}</span>
          <span v-if="device.model || device.app_version" class="meta bf-metric">
            {{
              [device.model, device.app_version && `v${device.app_version}`]
                .filter(Boolean)
                .join(' · ')
            }}
          </span>
          <span class="spacer" />
          <span class="meta bf-metric">
            {{ t('access.lastUsed', { when: when(device.last_used_at) }) }}
          </span>
          <AuButton variant="secondary" size="sm" @click="revokeDevice(device)">{{ t('access.revoke') }}</AuButton>
        </li>
      </ul>
      <ConnectPhone />

      <h3 class="sub">{{ t('access.tokens') }}</h3>
      <p v-if="active.length === 0" class="empty">{{ t('access.noTokens') }}</p>
      <ul v-else class="rows">
        <li v-for="token in active" :key="token.id" class="row">
          <span class="name">{{ token.name }}</span>
          <AuChip size="sm" :tone="WEB_TONE[tone(token.kind)]">{{ t(`access.kind.${token.kind}`) }}</AuChip>
          <span class="prefix bf-metric">{{ token.prefix }}…</span>
          <AuChip size="sm" class="bf-metric" v-for="scope in token.scopes" :key="scope">{{ scope }}</AuChip>
          <span v-if="token.owner_name" class="meta">{{ token.owner_name }}</span>
          <span class="spacer" />
          <span class="meta bf-metric" :title="token.last_used_ip ?? undefined">
            {{ t('access.lastUsed', { when: when(token.last_used_at) }) }}
          </span>
          <AuButton variant="secondary" size="sm" @click="revoke(token)">{{ t('access.revoke') }}</AuButton>
        </li>
      </ul>

      <form class="form" @submit.prevent="create">
        <select v-model="draft.kind" class="field" :aria-label="t('access.kindLabel')">
          <option value="service">{{ t('access.kind.service') }}</option>
          <option value="producer">{{ t('access.kind.producer') }}</option>
        </select>
        <input
          v-model="draft.name"
          class="field"
          :placeholder="t('access.namePlaceholder')"
          required
        />
        <AuButton type="submit" size="sm" variant="primary">{{ t('access.create') }}</AuButton>
        <span class="hint">{{ t(`access.kindHint.${draft.kind}`) }}</span>
      </form>

      <template v-if="control.signedIn">
        <h3 class="sub">{{ t('access.sessions') }}</h3>
        <ul class="rows">
          <li v-for="session in sessions" :key="session.id" class="row">
            <span class="name">{{ browserOf(session.user_agent) }}</span>
            <AuChip size="sm" v-if="session.current" tone="success">{{ t('access.thisBrowser') }}</AuChip>
            <span class="meta bf-metric">{{ session.ip ?? '' }}</span>
            <span class="spacer" />
            <span class="meta bf-metric">{{
              t('access.lastSeen', { when: when(session.last_seen_at) })
            }}</span>
            <AuButton variant="secondary" v-if="!session.current" size="sm" @click="endSession(session)">
              {{ t('access.endSession') }}
            </AuButton>
          </li>
        </ul>
      </template>
    </template>
  </section>
</template>

<style scoped>
.access {
  margin-top: 1rem;
}
.section-head {
  display: flex;
  align-items: center;
  gap: 0.75rem;
  margin: 1rem 0 0.8rem;
}
.title {
  margin: 0;
  font-size: 0.85rem;
  font-weight: 650;
  text-transform: uppercase;
  letter-spacing: 0.14em;
  color: var(--bf-ink-secondary);
}
.sub {
  margin: 1rem 0 0.45rem;
  font-size: 0.68rem;
  font-weight: 650;
  text-transform: uppercase;
  letter-spacing: 0.12em;
  color: var(--bf-ink-faint);
}
.error {
  font-size: 0.75rem;
  color: var(--bf-status-down);
}
.locked {
  display: flex;
  align-items: center;
  gap: 0.8rem;
  flex-wrap: wrap;
  font-size: 0.8rem;
  color: var(--bf-ink-muted);
}
.created {
  margin-bottom: 0.6rem;
  border-color: var(--bf-brand);
}
.warn {
  margin: 0 0 0.5rem;
  font-size: 0.8rem;
  color: var(--bf-ink);
}
.secret-row {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  flex-wrap: wrap;
}
.secret {
  flex: 1;
  min-width: 0;
  padding: 0.35rem 0.6rem;
  border-radius: var(--bf-radius-ctl);
  background: var(--bf-surface-sunken);
  font-size: 0.75rem;
  color: var(--bf-ink-strong);
  overflow-wrap: anywhere;
  user-select: all;
}
.empty {
  margin: 0;
  font-size: 0.8rem;
  color: var(--bf-ink-muted);
}
.rows {
  list-style: none;
  margin: 0;
  padding: 0;
  border: 1px solid var(--bf-line);
  border-radius: var(--bf-radius-card);
  background: var(--bf-surface);
}
.row {
  display: flex;
  align-items: center;
  gap: 0.55rem;
  flex-wrap: wrap;
  padding: 0.5rem 0.8rem;
  border-bottom: 1px solid var(--bf-line);
}
.row:last-child {
  border-bottom: 0;
}
.name {
  font-size: 0.85rem;
  font-weight: 600;
  color: var(--bf-ink-strong);
}
.prefix,
.meta {
  font-size: 0.7rem;
  color: var(--bf-ink-muted);
}
.spacer {
  flex: 1;
}
/* "Add" lives at the bottom, aligned left. */
.form {
  display: flex;
  align-items: center;
  gap: 0.4rem;
  flex-wrap: wrap;
  margin-top: 0.6rem;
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
.hint {
  font-size: 0.7rem;
  color: var(--bf-ink-faint);
}
</style>
