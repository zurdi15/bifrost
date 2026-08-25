<script setup lang="ts">
import { nextTick, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { mdiKeyVariant } from '@mdi/js';

import BfButton from '@/lib/primitives/BfButton.vue';
import BfIcon from '@/lib/primitives/BfIcon.vue';
import { useControlStore } from '@/stores/control';

// The one place the operator key is typed. Mounted once in the app shell;
// the control store opens it (control.prompt) and every write waits on it.
const { t } = useI18n();
const control = useControlStore();

const key = ref('');
const input = ref<HTMLInputElement | null>(null);

watch(
  () => control.prompt,
  async (open) => {
    if (!open) return;
    key.value = '';
    await nextTick();
    input.value?.focus();
  },
);

async function submit(): Promise<void> {
  if (!key.value.trim() || control.prompt?.busy) return;
  await control.submitKey(key.value);
}
</script>

<template>
  <Teleport to="body">
    <div
      v-if="control.prompt"
      class="veil"
      @pointerdown.self="control.cancelPrompt()"
      @keydown.esc="control.cancelPrompt()"
    >
      <form
        class="dialog bf-pop-in"
        role="dialog"
        aria-modal="true"
        :aria-label="t('control.title')"
        @submit.prevent="submit"
      >
        <span class="glyph" aria-hidden="true">
          <BfIcon :path="mdiKeyVariant" :size="18" />
        </span>
        <h2 class="title">{{ t('control.title') }}</h2>
        <p class="hint">{{ t('control.hint') }}</p>
        <input
          ref="input"
          v-model="key"
          type="password"
          autocomplete="off"
          spellcheck="false"
          class="field bf-metric"
          :placeholder="t('control.placeholder')"
          :disabled="control.prompt.busy"
          :aria-invalid="control.prompt.error ? 'true' : undefined"
        />
        <p v-if="control.prompt.error" class="error" role="alert">
          {{ t(`control.${control.prompt.error}`) }}
        </p>
        <span class="row">
          <BfButton type="button" size="sm" @click="control.cancelPrompt()">
            {{ t('control.cancel') }}
          </BfButton>
          <BfButton size="sm" variant="primary" :disabled="control.prompt.busy || !key.trim()">
            {{ t('control.unlock') }}
          </BfButton>
        </span>
      </form>
    </div>
  </Teleport>
</template>

<style scoped>
.veil {
  position: fixed;
  inset: 0;
  z-index: 60;
  display: grid;
  place-items: center;
  padding: 1rem;
  background: var(--bf-overlay);
  -webkit-backdrop-filter: blur(6px);
  backdrop-filter: blur(6px);
  animation: bf-fade-in var(--bf-dur-150) both;
}
.dialog {
  display: flex;
  flex-direction: column;
  gap: 0.6rem;
  width: min(22rem, 100%);
  padding: 1.25rem 1.3rem 1.1rem;
  border: 1px solid var(--bf-line-strong);
  border-radius: var(--bf-radius-card);
  background: color-mix(in srgb, var(--bf-surface-raised) 94%, transparent);
  box-shadow: var(--bf-shadow-lift);
}
.glyph {
  display: inline-flex;
  width: 34px;
  height: 34px;
  align-items: center;
  justify-content: center;
  border-radius: var(--bf-radius-ctl);
  background: var(--bf-brand-tint);
  color: var(--bf-brand);
}
.title {
  margin: 0.2rem 0 0;
  font-size: 1rem;
  font-weight: 650;
  color: var(--bf-ink-strong);
}
.hint {
  margin: 0;
  font-size: 0.8rem;
  line-height: 1.45;
  color: var(--bf-ink-muted);
}
.field {
  font: inherit;
  font-family: var(--bf-font-mono);
  font-size: 0.85rem;
  padding: 0.5rem 0.65rem;
  background: var(--bf-surface-sunken);
  border: 1px solid var(--bf-line);
  border-radius: var(--bf-radius-ctl);
  color: var(--bf-ink);
  letter-spacing: 0.08em;
}
.field:focus {
  border-color: var(--bf-brand);
  outline: none;
}
.field[aria-invalid='true'] {
  border-color: var(--bf-status-down);
}
.error {
  margin: 0;
  font-size: 0.78rem;
  color: var(--bf-status-down);
}
.row {
  display: flex;
  justify-content: flex-end;
  gap: 0.4rem;
  margin-top: 0.3rem;
}
</style>
