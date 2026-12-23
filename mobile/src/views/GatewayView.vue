<script setup lang="ts">
import { ChartLine, Route } from '@lucide/vue';
import {
  AuAlert,
  AuCard,
  AuChip,
  AuEmptyState,
  AuIconButton,
  AuPullToRefresh,
  AuSkeleton,
  AuStatusDot,
} from 'audhumla';
import { computed, onMounted, ref, watch } from 'vue';

import type { GatewayReport, GatewayRoute } from '../api/extra';
import { hub } from '../api/hub';
import type { RouteCheck } from '../api/types';
import ServiceHistory from '../components/ServiceHistory.vue';
import { openExternal } from '../lib/open';
import { useWebT } from '../lib/webI18n';
import { useSnapshot } from '../stores/snapshot';

/** What the gateway serves: routed containers and their checks, the cluster's Ingresses, the rest. */
const { tw, has } = useWebT();
const snapshot = useSnapshot();
const report = ref<GatewayReport | null>(null);
const loaded = ref(false);
const error = ref('');
/** The host whose response history is open. */
const historyOf = ref<string | null>(null);
async function load() {
  try {
    report.value = await hub.gateway();
    error.value = '';
  } catch (e) {
    error.value = (e as Error).message;
  } finally {
    loaded.value = true;
  }
}
onMounted(load);
// Only what routing reads: a stats tick does not reload.
const fingerprint = computed(() =>
  Object.values(snapshot.snapshot?.containers ?? {})
    .flat()
    .map((s) => `${s.node_uuid}/${s.name}:${s.meta.url ?? ''}:${s.ports.join()}`)
    .sort()
    .join('|'),
);
watch(fingerprint, load);
watch(() => snapshot.versions.k8s, load);

function checkTone(check: RouteCheck | null | undefined) {
  if (!check) return 'neutral' as const;
  if (!check.ok) return 'danger' as const;
  return check.cert_days !== null && check.cert_days <= 14
    ? ('warning' as const)
    : ('success' as const);
}
function checkText(check: RouteCheck | null | undefined) {
  if (!check) return '';
  if (!check.ok) return tw('gateway.down');
  const parts = [`HTTP ${check.status}`];
  if (check.latency_ms !== null) parts.push(`${Math.round(check.latency_ms)} ms`);
  if (check.cert_days !== null) parts.push(`cert ${check.cert_days}d`);
  return parts.join(' · ');
}
const url = (r: GatewayRoute) => `https://${r.host}${r.path ?? ''}`;
const reason = (key: string) =>
  has(`gateway.reasons.${key}`) ? tw(`gateway.reasons.${key}`) : key;
</script>

<template>
  <AuPullToRefresh
    class="app-fill"
    @refresh="load"
  >
    <div class="grid grid-cols-[minmax(0,1fr)] gap-4 p-4 pb-8">
      <AuAlert v-if="error" tone="danger">{{ error }}</AuAlert>
      <AuSkeleton v-if="!loaded" class="h-48" />
      <template v-else-if="report">
        <AuAlert v-if="!report.domain" tone="info">{{ tw('gateway.noDomain') }}</AuAlert>
        <p v-else class="au-metric text-sm text-ink-muted">*.{{ report.domain }}</p>

        <section class="grid grid-cols-[minmax(0,1fr)] gap-2">
          <h2 class="font-display text-lg">
            {{ tw('gateway.routed') }} · <span class="au-metric">{{ report.routes.length }}</span>
          </h2>
          <AuEmptyState
            v-if="!report.routes.length"
            :icon="Route"
            :title="tw('gateway.noRoutes')"
            class="py-8"
          />
          <AuCard
            v-for="r in report.routes"
            :key="r.host + (r.path ?? '')"
            class="grid gap-1"
            :class="r.hide ? 'opacity-70' : undefined"
          >
            <div class="flex items-center gap-2">
              <button
                type="button"
                class="au-metric flex min-w-0 flex-1 items-center gap-2 text-start text-sm text-accent"
                @click="openExternal(url(r))"
              >
                <AuStatusDot :tone="checkTone(r.check)" :label="checkText(r.check) || r.host" />
                <span class="min-w-0 break-all">{{ r.host }}{{ r.path ?? '' }}</span>
              </button>
              <AuIconButton
                v-if="r.check"
                :icon="ChartLine"
                :label="`${tw('gateway.history')}: ${r.host}`"
                size="sm"
                @click="historyOf = r.host"
              />
            </div>
            <span class="au-metric text-xs text-ink-muted"
              >{{ r.container }} · {{ r.node }} · :{{ r.port }}</span
            >
            <div class="flex flex-wrap gap-1.5">
              <AuChip size="sm">{{
                tw(r.source === 'derived' ? 'gateway.derived' : 'gateway.explicit')
              }}</AuChip>
              <AuChip v-if="r.hide" size="sm" tone="neutral">{{ tw('gateway.hidden') }}</AuChip>
              <AuChip v-if="r.check" size="sm" :tone="checkTone(r.check)" class="au-metric">{{
                checkText(r.check)
              }}</AuChip>
            </div>
          </AuCard>
        </section>

        <section class="grid grid-cols-[minmax(0,1fr)] gap-2">
          <h2 class="font-display text-lg">
            {{ tw('gateway.cluster') }} ·
            <span class="au-metric">{{ report.ingresses.length }}</span>
          </h2>
          <p v-if="!report.ingresses.length" class="text-sm text-ink-muted">
            {{ tw('gateway.noIngresses') }}
          </p>
          <AuCard
            v-for="i in report.ingresses"
            :key="`${i.namespace}/${i.name}/${i.host}`"
            class="grid gap-1"
          >
            <div class="flex items-center gap-2">
              <button
                type="button"
                class="au-metric flex min-w-0 flex-1 items-center gap-2 text-start text-sm text-accent"
                @click="openExternal(`${i.tls ? 'https' : 'http'}://${i.host}`)"
              >
                <AuStatusDot
                  :tone="checkTone(i.check)"
                  :label="i.paused ? tw('gateway.paused') : checkText(i.check) || i.host"
                />
                <span class="min-w-0 break-all">{{ i.host }}</span>
              </button>
              <AuIconButton
                v-if="i.check"
                :icon="ChartLine"
                :label="`${tw('gateway.history')}: ${i.host}`"
                size="sm"
                @click="historyOf = i.host"
              />
            </div>
            <span class="au-metric text-xs text-ink-muted">{{ i.namespace }} · {{ i.name }}</span>
            <div v-if="i.paused || i.check" class="flex flex-wrap gap-1.5">
              <AuChip v-if="i.paused" size="sm">{{ tw('gateway.paused') }}</AuChip>
              <AuChip v-else size="sm" :tone="checkTone(i.check)" class="au-metric">{{
                checkText(i.check)
              }}</AuChip>
            </div>
          </AuCard>
        </section>

        <section class="grid grid-cols-[minmax(0,1fr)] gap-2">
          <h2 class="font-display text-lg">
            {{ tw('gateway.excluded') }} ·
            <span class="au-metric">{{ report.excluded.length }}</span>
          </h2>
          <p v-if="!report.excluded.length" class="text-sm text-ink-muted">
            {{ tw('gateway.allRouted') }}
          </p>
          <AuCard
            v-for="x in report.excluded"
            :key="`${x.node}/${x.container}`"
            class="grid gap-0.5"
          >
            <span class="au-metric text-sm"
              >{{ x.container }} <span class="text-ink-muted">· {{ x.node }}</span></span
            >
            <span class="text-xs text-ink-muted"
              >{{ reason(x.reason)
              }}<template v-if="x.detail">
                — <span class="au-metric">{{ x.detail }}</span></template
              ></span
            >
          </AuCard>
        </section>
      </template>
    </div>
    <ServiceHistory :host="historyOf" @close="historyOf = null" />
  </AuPullToRefresh>
</template>
