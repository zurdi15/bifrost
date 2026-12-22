<script setup lang="ts">
import { AuAccountMenu, AuIconButton, type AuMenuEntry } from 'audhumla';
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';
import { LogIn, LogOut } from '@lucide/vue';

import { useControlStore } from '@/stores/control';

// Who is signed in (F17), in the topbar's quiet register: their initials when
// there is a session, a login glyph when there isn't. Reading never needs
// it; the first write asks for it anyway, so this is just the shortcut.
const { t } = useI18n();
const control = useControlStore();

const items = computed<AuMenuEntry[]>(() => [
  { label: t('identity.logout'), icon: LogOut, onSelect: () => void control.logout() },
]);
</script>

<template>
  <template v-if="control.mode === 'oidc'">
    <AuAccountMenu
      v-if="control.signedIn"
      :name="control.me?.name ?? ''"
      :detail="control.me?.can_operate ? t('identity.operator') : t('identity.readOnly')"
      :items="items"
      size="md"
    />
    <AuIconButton
      v-else
      tooltip
      tooltip-side="bottom"
      size="sm"
      :icon="LogIn"
      :label="t('identity.login')"
      @click="control.login()"
    />
  </template>
</template>
