<script setup lang="ts">
import { Browser } from '@capacitor/browser';
import { ExternalLink, ShieldAlert } from '@lucide/vue';
import {
  AuAlert,
  AuButton,
  AuField,
  AuInput,
  AuLoginScreen,
  AuSelect,
  AuSpinner,
  type AuSelectItem,
} from 'audhumla';
import { computed, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';

import { normalizeHubUrl } from '../api/client';
import { isAndroid } from '../native';
import { usePush, type TestResult } from '../stores/push';
import { useSession, type HubCheck } from '../stores/session';

const props = defineProps<{ offeredHub: string | null }>();
const emit = defineEmits<{ done: [] }>();
const { t } = useI18n();
const session = useSession();
const push = usePush();

type Step = 'hub' | 'login' | 'permission' | 'push' | 'done';
const step = ref<Step>('hub');
const url = ref('');
const checking = ref(false);
const checked = ref<HubCheck | null>(null);
const urlError = ref<string | null>(null);
const chosen = ref<string | undefined>(undefined);
const testResult = ref<TestResult | null>(null);
const testing = ref(false);
const pushError = ref<string | null>(null);

const NTFY = 'https://f-droid.org/packages/io.heckel.ntfy/';

const insecure = computed(() => normalizeHubUrl(url.value)?.startsWith('http://') ?? false);
const distributorItems = computed<AuSelectItem<string>[]>(() =>
  push.distributors.map((d) => ({ value: d.id, label: d.name })),
);

onMounted(() => {
  // A session already there (the app was closed mid-setup): go on from notifications.
  if (session.signedIn) {
    url.value = session.hubUrl;
    step.value = session.saved?.token ? 'permission' : 'done';
  } else if (props.offeredHub) url.value = props.offeredHub;
  else if (!isAndroid) url.value = location.origin;
});

watch(
  () => props.offeredHub,
  (hub) => hub && step.value === 'hub' && (url.value = hub),
);

// The login comes back through a deep link that App.vue hands to the session.
watch(
  () => session.signedIn,
  (signedIn) => {
    if (signedIn && (step.value === 'login' || step.value === 'hub')) {
      step.value = session.saved?.token ? 'permission' : 'done';
    }
  },
);

async function checkHub() {
  urlError.value = null;
  const normalized = normalizeHubUrl(url.value);
  if (!normalized) {
    urlError.value = t('onboarding.problems.not-bifrost');
    return;
  }
  url.value = normalized;
  checking.value = true;
  const result = await session.check(normalized);
  checking.value = false;
  checked.value = result;
  if (result.problem) {
    urlError.value = t(`onboarding.problems.${result.problem}`, {
      version: result.version ? ` ${result.version}` : '',
      mode: result.mode,
    });
    return;
  }
  if (result.mode === 'open') {
    await session.connectOpen(result);
    step.value = 'done';
  } else step.value = 'login';
}

async function login() {
  await session.startLogin(url.value);
}

async function allow() {
  await push.askPermission();
  await push.refresh();
  chosen.value = push.current ?? push.distributors[0]?.id;
  step.value = 'push';
}

async function enablePush() {
  pushError.value = null;
  testResult.value = null;
  if (!(await push.enable(chosen.value))) {
    pushError.value = t(
      `onboarding.pushFailed.${push.failure ?? 'INTERNAL_ERROR'}`,
      push.failure ?? '',
    );
    return;
  }
  testing.value = true;
  testResult.value = await push.test();
  testing.value = false;
}

async function getNtfy() {
  if (isAndroid) await Browser.open({ url: NTFY });
  else window.open(NTFY, '_blank', 'noopener');
}

async function refreshDistributors() {
  await push.refresh();
  chosen.value = push.current ?? push.distributors[0]?.id;
}

function changeHub() {
  step.value = 'hub';
  void session.logout();
}
</script>

<template>
  <AuLoginScreen
    :title="t('onboarding.title')"
    :description="t('onboarding.subtitle')"
    logo="/icon.svg"
  >
    <form
      v-if="step === 'hub'"
      class="grid grid-cols-[minmax(0,1fr)] gap-3 text-start"
      @submit.prevent="checkHub"
    >
      <AuField
        :label="t('onboarding.hubLabel')"
        :hint="t('onboarding.hubHint')"
        :error="urlError ?? undefined"
      >
        <AuInput
          v-model="url"
          type="url"
          inputmode="url"
          autocomplete="url"
          autocapitalize="off"
          spellcheck="false"
          :placeholder="t('onboarding.hubPlaceholder')"
        />
      </AuField>
      <AuAlert v-if="insecure" tone="warning" :icon="ShieldAlert">{{
        t('onboarding.insecure')
      }}</AuAlert>
      <AuButton type="submit" :loading="checking" :disabled="!url.trim()" block>{{
        t('onboarding.continue')
      }}</AuButton>
    </form>

    <div v-else-if="step === 'login'" class="grid grid-cols-[minmax(0,1fr)] gap-3">
      <p class="text-sm text-ink-muted">{{ t('onboarding.loginBody', { hub: url }) }}</p>
      <AuAlert v-if="session.loginError" tone="danger">
        {{ t(`onboarding.loginErrors.${session.loginError}`, t('onboarding.loginErrors.failed')) }}
      </AuAlert>
      <p
        v-if="session.loggingIn"
        class="flex items-center justify-center gap-2 text-sm text-ink-muted"
      >
        <AuSpinner :label="t('onboarding.waitingLogin')" /> {{ t('onboarding.waitingLogin') }}
      </p>
      <AuButton block @click="login">{{ t('onboarding.login') }}</AuButton>
      <AuButton variant="ghost" block @click="step = 'hub'">{{
        t('onboarding.changeHub')
      }}</AuButton>
    </div>

    <div v-else-if="step === 'permission'" class="grid grid-cols-[minmax(0,1fr)] gap-3">
      <h2 class="font-display text-base text-ink-strong">{{ t('onboarding.permissionTitle') }}</h2>
      <p class="text-sm text-ink-muted">{{ t('onboarding.permissionBody') }}</p>
      <AuButton block @click="allow">{{ t('onboarding.allow') }}</AuButton>
      <AuButton variant="ghost" block @click="step = 'done'">{{ t('onboarding.later') }}</AuButton>
    </div>

    <div v-else-if="step === 'push'" class="grid grid-cols-[minmax(0,1fr)] gap-3 text-start">
      <h2 class="text-center font-display text-base text-ink-strong">
        {{ t('onboarding.pushTitle') }}
      </h2>
      <p class="text-sm text-ink-muted">{{ t('onboarding.pushBody') }}</p>
      <AuAlert v-if="push.permission === 'denied'" tone="warning">{{
        t('onboarding.denied')
      }}</AuAlert>
      <template v-if="!push.distributors.length">
        <AuAlert tone="info">{{ t('onboarding.noDistributor') }}</AuAlert>
        <AuButton variant="secondary" :icon="ExternalLink" block @click="getNtfy">{{
          t('onboarding.getNtfy')
        }}</AuButton>
        <AuButton variant="ghost" block @click="refreshDistributors">{{
          t('common.retry')
        }}</AuButton>
      </template>
      <template v-else-if="testResult !== 'received'">
        <AuSelect
          v-if="push.distributors.length > 1"
          v-model="chosen"
          :items="distributorItems"
          :label="t('onboarding.distributor')"
        />
        <AuAlert v-if="pushError" tone="danger">{{ pushError }}</AuAlert>
        <AuAlert v-if="testResult" tone="warning">{{
          t(`onboarding.testResults.${testResult}`)
        }}</AuAlert>
        <p v-if="testing" class="flex items-center gap-2 text-sm text-ink-muted">
          <AuSpinner :label="t('onboarding.testing')" /> {{ t('onboarding.testing') }}
        </p>
        <AuButton block :loading="push.busy || testing" @click="enablePush">{{
          t('onboarding.enable')
        }}</AuButton>
      </template>
      <AuAlert v-else tone="success">{{ t('onboarding.testOk') }}</AuAlert>
      <AuButton
        :variant="testResult === 'received' ? 'primary' : 'ghost'"
        block
        @click="emit('done')"
      >
        {{ testResult === 'received' ? t('onboarding.finish') : t('onboarding.later') }}
      </AuButton>
    </div>

    <div v-else class="grid grid-cols-[minmax(0,1fr)] gap-3">
      <p v-if="session.saved?.mode === 'open'" class="text-sm text-ink-muted">
        {{ t('onboarding.openMode') }}
      </p>
      <AuButton block @click="emit('done')">{{ t('onboarding.finish') }}</AuButton>
      <AuButton v-if="session.saved?.mode === 'open'" variant="ghost" block @click="changeHub">{{
        t('onboarding.changeHub')
      }}</AuButton>
    </div>
  </AuLoginScreen>
</template>
