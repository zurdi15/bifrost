<script setup lang="ts">
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';

import BfButton from '@/lib/primitives/BfButton.vue';
import { useControlStore } from '@/stores/control';

// What a hub behind OIDC shows before anything else: the mark, one button,
// and why the last attempt failed, if it did. No data is fetched until the
// identity provider sends the browser back with a session.
const { t } = useI18n();
const control = useControlStore();

const error = computed(() => {
  const last = [...control.notices]
    .reverse()
    .find((n) => n.key.startsWith('control.notice.login.'));
  return last ? t(last.key) : null;
});
</script>

<template>
  <main class="login">
    <div class="card bf-rise-in">
      <img class="logo" src="/favicon.svg" alt="" width="44" height="44" />
      <h1 class="name">bifrost</h1>
      <p class="hint">{{ t('identity.gate') }}</p>
      <BfButton variant="primary" @click="control.login()">{{ t('identity.login') }}</BfButton>
      <p v-if="error" class="error" role="alert">{{ error }}</p>
    </div>
  </main>
</template>

<style scoped>
.login {
  min-height: 100dvh;
  display: grid;
  place-items: center;
  padding: 1.5rem;
}
.card {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 0.9rem;
  width: min(22rem, 100%);
  padding: 2rem 1.75rem 1.75rem;
  border: 1px solid var(--bf-line);
  border-radius: var(--bf-radius-card);
  background: var(--bf-surface);
  box-shadow: var(--bf-shadow-lift);
  text-align: center;
}
.logo {
  display: block;
}
.name {
  margin: 0;
  font-size: 1.1rem;
  font-weight: 650;
  letter-spacing: 0.14em;
  text-transform: uppercase;
  color: var(--bf-ink-strong);
}
.hint {
  margin: 0;
  font-size: 0.85rem;
  color: var(--bf-ink-muted);
}
.error {
  margin: 0;
  font-size: 0.8rem;
  color: var(--bf-status-down);
}
</style>
