<script setup lang="ts">
import { onMounted } from 'vue';

import AppLayout from '@/layouts/AppLayout.vue';
import { useControlStore } from '@/stores/control';
import { useLiveStore } from '@/stores/live';

const live = useLiveStore();
const control = useControlStore();
onMounted(() => {
  live.connect();
  // Once per page load: is the control plane on, and is a stored key still good?
  void control.load();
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
