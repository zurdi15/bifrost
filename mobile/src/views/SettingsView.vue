<script setup lang="ts">
import { BellRing, GitBranch, Gauge, KeyRound, LogOut, Send, ShieldAlert } from '@lucide/vue';
import {
  AuAlert,
  AuButton,
  AuCard,
  AuChip,
  AuListRow,
  AuSegmented,
  AuSelect,
  confirm,
  toast,
  type AuSelectItem,
  type ColorSchemePreference,
} from 'audhumla';
import { computed, onMounted, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRouter } from 'vue-router';

import { useScheme } from '../composables/useScheme';
import { locale, setLocale, type Locale } from '../i18n';
import { useWebT } from '../lib/webI18n';
import { usePush } from '../stores/push';
import { useSession } from '../stores/session';

const emit = defineEmits<{ signedOut: [] }>();
const { t } = useI18n();
const { tw } = useWebT();
const session = useSession();
const push = usePush();
const router = useRouter();
const HUB_PAGES = [
  { to: '/settings/access', key: 'access', icon: KeyRound },
  { to: '/settings/alerts', key: 'alerts', icon: BellRing },
  { to: '/settings/thresholds', key: 'thresholds', icon: Gauge },
  { to: '/settings/gitops', key: 'gitops', icon: GitBranch },
];
const appVersion = __APP_VERSION__;
const testing = ref(false);
const chosen = ref<string | undefined>(undefined);

const language = computed<Locale>({ get: () => locale.value, set: (value) => setLocale(value) });
const { preference, setPreference } = useScheme();
const theme = computed<ColorSchemePreference>({ get: () => preference.value, set: setPreference });
const themes = computed(() =>
  (['dark', 'light', 'system'] as const).map((value) => ({ value, label: tw(`scheme.${value}`) })),
);
const distributorItems = computed<AuSelectItem<string>[]>(() =>
  push.distributors.map((d) => ({ value: d.id, label: d.name })),
);
const pushState = computed(() => (push.registered ? 'ok' : (push.device?.push_state ?? 'none')));
const canPush = computed(() => !!session.saved?.token);

onMounted(async () => {
  if (!canPush.value) return;
  await push.refresh();
  chosen.value = push.current ?? push.distributors[0]?.id;
});

async function enable() {
  if (push.permission !== 'granted' && !(await push.askPermission())) return;
  if (!(await push.enable(chosen.value))) {
    toast({
      title: t(`onboarding.pushFailed.${push.failure ?? 'INTERNAL_ERROR'}`, push.failure ?? ''),
      tone: 'danger',
    });
  }
}

async function test() {
  testing.value = true;
  const result = await push.test();
  testing.value = false;
  if (result === 'received') toast({ title: t('settings.testOk'), tone: 'success' });
  else toast({ title: t(`onboarding.testResults.${result}`), tone: 'warning' });
}

async function logout() {
  const ok = await confirm({
    title: t('settings.logoutConfirm'),
    description: canPush.value ? t('settings.logoutHint') : undefined,
    confirmLabel: t('settings.logout'),
    cancelLabel: t('common.cancel'),
    tone: 'danger',
  });
  if (!ok) return;
  await session.logout();
  emit('signedOut');
}
</script>

<template>
  <div class="grid grid-cols-[minmax(0,1fr)] gap-4 p-4">
    <AuCard :title="t('settings.hub')">
      <div class="grid grid-cols-[minmax(0,1fr)] gap-2 text-sm">
        <p class="au-metric break-all text-ink">{{ session.hubUrl }}</p>
        <p class="text-ink-muted">
          {{ t('settings.version', { version: session.saved?.hubVersion ?? '—' }) }}
        </p>
        <AuAlert v-if="session.insecure" tone="warning" :icon="ShieldAlert">{{
          t('settings.insecure')
        }}</AuAlert>
        <p v-if="!canPush" class="text-ink-muted">{{ t('settings.openMode') }}</p>
      </div>
    </AuCard>

    <AuCard v-if="canPush" :title="t('settings.device')">
      <dl class="grid grid-cols-[minmax(0,1fr)] gap-2 text-sm">
        <div class="flex gap-4">
          <dt class="shrink-0 text-ink-muted">{{ t('settings.owner') }}</dt>
          <dd class="ms-auto min-w-0 truncate">{{ session.saved?.owner ?? '—' }}</dd>
        </div>
        <div class="flex gap-4">
          <dt class="shrink-0 text-ink-muted">{{ t('settings.deviceName') }}</dt>
          <dd class="ms-auto min-w-0 truncate">{{ push.device?.name ?? '—' }}</dd>
        </div>
      </dl>
    </AuCard>

    <AuCard v-if="canPush" :title="t('settings.notifications')">
      <div class="grid grid-cols-[minmax(0,1fr)] gap-3 text-sm">
        <div class="flex items-center gap-2">
          <AuChip
            :tone="pushState === 'ok' ? 'success' : pushState === 'gone' ? 'warning' : 'neutral'"
            dot
          >
            {{ t(`settings.pushState.${pushState}`) }}
          </AuChip>
          <span v-if="push.endpointHost" class="au-metric ms-auto truncate text-ink-muted">{{
            push.endpointHost
          }}</span>
        </div>
        <AuAlert v-if="push.permission === 'denied'" tone="warning">{{
          t('settings.permissionDenied')
        }}</AuAlert>
        <template v-if="!push.registered">
          <p v-if="!push.distributors.length" class="text-ink-muted">
            {{ t('onboarding.noDistributor') }}
          </p>
          <AuSelect
            v-else-if="push.distributors.length > 1"
            v-model="chosen"
            :items="distributorItems"
            :label="t('onboarding.distributor')"
          />
          <AuButton :disabled="!push.distributors.length" :loading="push.busy" @click="enable">{{
            t('settings.enable')
          }}</AuButton>
        </template>
        <div v-else class="flex flex-wrap gap-2">
          <AuButton :icon="Send" variant="secondary" :loading="testing" @click="test">{{
            t('settings.test')
          }}</AuButton>
          <AuButton variant="ghost" @click="push.disable">{{ t('settings.disable') }}</AuButton>
        </div>
      </div>
    </AuCard>

    <div class="grid grid-cols-[minmax(0,1fr)] gap-1.5">
      <h2 class="au-caption">{{ t('settings.hubSettings') }}</h2>
      <AuListRow
        v-for="page in HUB_PAGES"
        :key="page.to"
        :label="t(`titles.${page.key}`)"
        :sublabel="t(`settings.pages.${page.key}`)"
        chevron
        @click="router.push(page.to)"
      >
        <template #leading
          ><component :is="page.icon" class="size-5 text-ink-muted" aria-hidden="true"
        /></template>
      </AuListRow>
    </div>
    <AuCard :title="tw('scheme.title')">
      <AuSegmented v-model="theme" :items="themes" :label="tw('scheme.title')" block />
    </AuCard>
    <AuCard :title="t('settings.language')">
      <AuSegmented
        v-model="language"
        :items="[
          { value: 'es', label: 'Español' },
          { value: 'en', label: 'English' },
        ]"
        :label="t('settings.language')"
        block
      />
    </AuCard>

    <AuButton variant="secondary" tone="danger" :icon="LogOut" block @click="logout">{{
      t('settings.logout')
    }}</AuButton>
    <p class="au-caption text-center">{{ t('settings.app', { version: appVersion }) }}</p>
  </div>
</template>
