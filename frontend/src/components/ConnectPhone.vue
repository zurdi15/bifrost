<script setup lang="ts">
import { AuButton } from 'audhumla';
import { computed, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import { encode } from 'uqr';

import BfCard from '@/lib/structural/BfCard.vue';

// Settings → Access → Phones: a QR the Bifrost app reads at onboarding, so nobody types
// the hub's address on a phone keyboard (docs/notifications.md, F20). The app opens
// dev.zurdi.bifrost://connect?hub=<origin>, checks the hub and goes on to the login.
const { t } = useI18n();
const open = ref(false);

const link = computed(
  () => `dev.zurdi.bifrost://connect?hub=${encodeURIComponent(window.location.origin)}`,
);

// One path for every dark module: drawn here, coloured by the stylesheet (tokens).
const qr = computed(() => {
  const { size, data } = encode(link.value, { ecc: 'M', border: 3 });
  let d = '';
  data.forEach((row, y) =>
    row.forEach((dark, x) => {
      if (dark) d += `M${x} ${y}h1v1h-1z`;
    }),
  );
  return { size, d };
});
</script>

<template>
  <div class="connect">
    <AuButton variant="secondary" v-if="!open" size="sm" @click="open = true">{{ t('access.connect.open') }}</AuButton>
    <BfCard v-else class="card bf-rise-in">
      <svg
        class="qr"
        :viewBox="`0 0 ${qr.size} ${qr.size}`"
        role="img"
        :aria-label="t('access.connect.qrLabel')"
        shape-rendering="crispEdges"
      >
        <rect class="qr-paper" :width="qr.size" :height="qr.size" />
        <path class="qr-ink" :d="qr.d" />
      </svg>
      <div class="text">
        <p class="lead">{{ t('access.connect.lead') }}</p>
        <ol class="steps">
          <li>{{ t('access.connect.install') }}</li>
          <li>{{ t('access.connect.scan') }}</li>
          <li>{{ t('access.connect.login') }}</li>
        </ol>
        <code class="origin bf-metric">{{ link }}</code>
        <div class="actions">
          <AuButton variant="secondary" size="sm" @click="open = false">{{ t('access.done') }}</AuButton>
        </div>
      </div>
    </BfCard>
  </div>
</template>

<style scoped>
.connect {
  margin-top: 0.6rem;
}
.card {
  display: flex;
  gap: 1rem;
  flex-wrap: wrap;
  align-items: flex-start;
}
.qr {
  width: 10.5rem;
  height: 10.5rem;
  flex: none;
  border-radius: var(--bf-radius-ctl);
}
.qr-paper {
  fill: var(--bf-ink-strong);
}
.qr-ink {
  fill: var(--bf-bg);
}
.text {
  flex: 1;
  min-width: 14rem;
  display: grid;
  gap: 0.5rem;
}
.lead {
  margin: 0;
  font-size: 0.85rem;
  font-weight: 600;
  color: var(--bf-ink-strong);
}
.steps {
  margin: 0;
  padding-left: 1.1rem;
  list-style: decimal;
  font-size: 0.8rem;
  color: var(--bf-ink-secondary);
  display: grid;
  gap: 0.2rem;
}
.origin {
  font-size: 0.7rem;
  color: var(--bf-ink-muted);
  overflow-wrap: anywhere;
}
.actions {
  display: flex;
  gap: 0.4rem;
}
</style>
