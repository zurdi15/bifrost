<script setup lang="ts">
import { computed, onScopeDispose, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { mdiLoginVariant } from '@mdi/js';

import BfIcon from '@/lib/primitives/BfIcon.vue';
import { useControlStore } from '@/stores/control';

// Who is signed in (F17), in the topbar's quiet register: an initial when
// there is a session, a login glyph when there isn't. Reading never needs
// it; the first write asks for it anyway, so this is just the shortcut.
const { t } = useI18n();
const control = useControlStore();
const open = ref(false);
const root = ref<HTMLElement | null>(null);

const name = computed(() => control.me?.name ?? '');
const initial = computed(() => name.value.slice(0, 1).toUpperCase() || '?');

function onPointerDown(event: PointerEvent): void {
  if (!root.value?.contains(event.target as Node)) open.value = false;
}
function onKey(event: KeyboardEvent): void {
  if (event.key === 'Escape') open.value = false;
}
watch(open, (isOpen) => {
  if (isOpen) {
    document.addEventListener('pointerdown', onPointerDown, true);
    document.addEventListener('keydown', onKey);
  } else {
    document.removeEventListener('pointerdown', onPointerDown, true);
    document.removeEventListener('keydown', onKey);
  }
});
onScopeDispose(() => (open.value = false));
</script>

<template>
  <div v-if="control.mode === 'oidc'" ref="root" class="identity">
    <button
      v-if="control.signedIn"
      type="button"
      class="avatar bf-tip-bl"
      :class="{ open }"
      :data-bf-tip="open ? undefined : name"
      :aria-label="t('identity.account', { name })"
      :aria-expanded="open"
      @click="open = !open"
    >
      {{ initial }}
    </button>
    <button
      v-else
      type="button"
      class="login bf-tip-bl"
      :data-bf-tip="t('identity.login')"
      :aria-label="t('identity.login')"
      @click="control.login()"
    >
      <BfIcon :path="mdiLoginVariant" :size="15" />
    </button>

    <div v-if="open" class="card">
      <span class="who">{{ name }}</span>
      <span class="role">{{
        control.me?.can_operate ? t('identity.operator') : t('identity.readOnly')
      }}</span>
      <button type="button" class="out" @click="control.logout()">
        {{ t('identity.logout') }}
      </button>
    </div>
  </div>
</template>

<style scoped>
.identity {
  position: relative;
  display: flex;
}
.avatar,
.login {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 24px;
  padding: 0;
  border: 1px solid var(--bf-line);
  border-radius: var(--bf-radius-pill);
  background: transparent;
  color: var(--bf-ink-secondary);
  font: inherit;
  font-size: 0.66rem;
  font-weight: 700;
  cursor: pointer;
  transition:
    color var(--bf-dur-150),
    border-color var(--bf-dur-150);
}
.avatar {
  border-color: var(--bf-brand);
  background: var(--bf-brand-tint);
  color: var(--bf-brand);
}
.login {
  border-color: transparent;
  color: var(--bf-ink-faint);
}
.login:hover,
.avatar:hover,
.avatar.open {
  color: var(--bf-ink);
}
.card {
  position: absolute;
  top: calc(100% + 0.6rem);
  right: 0;
  z-index: 12;
  min-width: 11rem;
  display: flex;
  flex-direction: column;
  gap: 0.15rem;
  padding: 0.7rem 0.8rem 0.5rem;
  border: 1px solid var(--bf-line);
  border-radius: var(--bf-radius-card);
  background: var(--bf-surface-raised);
  box-shadow: var(--bf-shadow-lift);
  transform-origin: top right;
  animation: identity-in var(--bf-dur-150) var(--bf-ease-spring) both;
}
@keyframes identity-in {
  from {
    opacity: 0;
    transform: scale(0.96);
  }
  to {
    opacity: 1;
    transform: none;
  }
}
.who {
  font-size: 0.85rem;
  font-weight: 600;
  color: var(--bf-ink-strong);
}
.role {
  font-size: 0.7rem;
  color: var(--bf-ink-muted);
}
.out {
  margin-top: 0.5rem;
  padding: 0.4rem 0;
  border: 0;
  border-top: 1px solid var(--bf-line);
  background: transparent;
  color: var(--bf-ink-secondary);
  font: inherit;
  font-size: 0.8rem;
  text-align: left;
  cursor: pointer;
}
.out:hover {
  color: var(--bf-status-down);
}
</style>
