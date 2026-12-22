<script setup lang="ts">
import { AuConfirmHost } from 'audhumla';
import { onMounted, watch } from 'vue';
import { useRouter } from 'vue-router';

import AppLayout from '@/layouts/AppLayout.vue';
import LoginView from '@/views/LoginView.vue';
import { useControlStore } from '@/stores/control';
import { useLiveStore } from '@/stores/live';

const live = useLiveStore();
const control = useControlStore();
const router = useRouter();
onMounted(async () => {
  // Once per page load: is the control plane on, who are we, and is a
  // stored key still good? A failed login comes back as ?login_error=…:
  // the store turns it into a notice, the router drops it from the URL.
  await control.load();
  await router.isReady();
  const { login_error: _gone, ...query } = router.currentRoute.value.query;
  if (_gone !== undefined) void router.replace({ query });
});

// The live socket opens once the hub lets this browser read (right away
// without OIDC, after the login with it) and closes if the session ends.
watch(
  () => control.loaded && !control.needsLogin,
  (allowed) => (allowed ? live.connect() : live.disconnect()),
);
</script>

<template>
  <LoginView v-if="control.needsLogin" />
  <AppLayout v-else-if="control.loaded">
    <RouterView v-slot="{ Component }">
      <Transition name="bf-view">
        <component :is="Component" />
      </Transition>
    </RouterView>
  </AppLayout>
  <!-- confirm() from anywhere (a service action) opens its dialog here. -->
  <AuConfirmHost />
</template>
