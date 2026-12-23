<script setup lang="ts">
import { ChartLine } from '@lucide/vue';
import { AuChip } from 'audhumla';
import { useI18n } from 'vue-i18n';

import type { RouteCheck } from '@/api/types';
import BfIcon from '@/components/BfIcon.vue';
import StatusDot from '@/components/StatusDot.vue';

/** The last probe of a hostname the gateway serves; opens its history. */
defineProps<{ host: string; check?: RouteCheck | null; paused?: boolean }>();
defineEmits<{ history: [] }>();

const { t } = useI18n();

function tip(check: RouteCheck): string {
  if (!check.ok) return t('gateway.down');
  const parts = [`HTTP ${check.status}`];
  if (check.latency_ms != null) parts.push(`${Math.round(check.latency_ms)} ms`);
  if (check.cert_days != null) parts.push(`cert ${check.cert_days}d`);
  return parts.join(' · ');
}
</script>

<template>
  <AuChip v-if="paused" size="sm" class="bf-tip-bottom" :data-bf-tip="t('gateway.pausedTip')">
    {{ t('gateway.paused') }}
  </AuChip>
  <template v-else-if="check">
    <button
      type="button"
      class="bf-tip-bottom check"
      :data-bf-tip="tip(check)"
      :aria-label="`${t('gateway.history')}: ${host}`"
      @click="$emit('history')"
    >
      <StatusDot :status="check.ok ? 'online' : 'offline'" />
      <span v-if="check.ok && check.latency_ms != null" class="bf-metric">
        {{ Math.round(check.latency_ms) }} ms
      </span>
      <BfIcon :icon="ChartLine" :size="14" />
    </button>
    <AuChip
      v-if="check.cert_days != null && check.cert_days <= 14"
      size="sm"
      class="bf-metric"
      tone="warning"
    >
      cert {{ check.cert_days }}d
    </AuChip>
  </template>
</template>

<style scoped>
.check {
  display: inline-flex;
  align-items: center;
  gap: 0.45rem;
  padding: 0.25rem 0.5rem;
  border: 1px solid transparent;
  border-radius: var(--bf-radius-ctl);
  background: none;
  font-size: 0.72rem;
  color: var(--bf-ink-muted);
  cursor: pointer;
}
.check:hover {
  border-color: var(--bf-line-strong);
  color: var(--bf-ink);
}
.check:focus-visible {
  outline: none;
  box-shadow: var(--bf-focus);
}
</style>
