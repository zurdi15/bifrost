<script setup lang="ts">
import { onMounted } from 'vue';
import { useRouter } from 'vue-router';

import AppLayout from '@/layouts/AppLayout.vue';
import { useControlStore } from '@/stores/control';
import { useLiveStore } from '@/stores/live';

const live = useLiveStore();
const control = useControlStore();
const router = useRouter();
onMounted(async () => {
  live.connect();
  // Once per page load: is the control plane on, who are we, and is a
  // stored key still good? A failed login comes back as ?login_error=…:
  // the store turns it into a notice, the router drops it from the URL.
  await control.load();
  await router.isReady();
  const { login_error: _gone, ...query } = router.currentRoute.value.query;
  if (_gone !== undefined) void router.replace({ query });
});
</script>

<template>
  <AppLayout>
    <RouterView v-slot="{ Component }">
      <Transition name="bf-view">
        <component :is="Component" />
      </Transition>
    </RouterView>
  </AppLayout>
</template>
