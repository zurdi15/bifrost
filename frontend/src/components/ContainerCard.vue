<script setup lang="ts">
import { AuButton } from 'audhumla';
import { computed, reactive, ref, watch, watchEffect } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRouter } from 'vue-router';
import {
  mdiInformationOutline,
  mdiOpenInNew,
  mdiPackageUp,
  mdiVectorDifference,
  mdiPencil,
  mdiServer,
} from '@mdi/js';

import { api } from '@/api/client';
import type { ContainerInfo } from '@/api/types';
import ServiceMenu from '@/components/ServiceMenu.vue';
import BfChip from '@/lib/primitives/BfChip.vue';
import BfIcon from '@/lib/primitives/BfIcon.vue';
import BfCard from '@/lib/structural/BfCard.vue';
import BfStatusDot from '@/lib/data/BfStatusDot.vue';
import { desyncMs } from '@/composables/useDesync';
import { useControlStore } from '@/stores/control';
import { useIconStore } from '@/stores/icons';
import { useLiveStore } from '@/stores/live';
import { useUiStore } from '@/stores/ui';
import { formatBps, formatBytes } from '@/utils/format';
import { argoLabel, argoQuiet, argoTone, formatDrift } from '@/utils/gitops';
import { drawerPath, targetFor } from '@/utils/targets';

const props = defineProps<{ container: ContainerInfo }>();

const { t } = useI18n();
const live = useLiveStore();
const icons = useIconStore();
const ui = useUiStore();
const control = useControlStore();
const router = useRouter();

// Control plane: every docker/k8s card has a drawer (details, logs, history);
// the action menu only shows when this browser may act on it — control plane
// on, and for docker the node's agent declaring docker.control.
const target = computed(() => targetFor(props.container));
const canAct = computed(() =>
  control.canAct(props.container, live.nodes.get(props.container.node_uuid) ?? null),
);
function openDrawer(): void {
  if (target.value) void router.push(drawerPath(target.value));
}

// GitOps (F10): the repo says one thing, the runtime another (drift); an
// Argo Application that is not Synced+Healthy; a host clone behind main.
// Quiet chips — the calm state shows nothing.
const drift = computed(() => (props.container.drift ? formatDrift(props.container.drift) : null));
const driftTip = computed(() =>
  props.container.drift
    ? t('service.driftTip', { git: props.container.drift.git, running: props.container.drift.running })
    : undefined,
);
const argo = computed(() => (argoQuiet(props.container.argo) ? null : props.container.argo!));
const behind = computed(() => {
  const clone = props.container.clone;
  return clone?.tracked && (clone.behind ?? 0) > 0 ? clone.behind! : 0;
});
// F13: hand edits on the host clone — a deploy refuses until reconciled.
const dirty = computed(() => {
  const clone = props.container.clone;
  return clone?.tracked && clone.dirty ? (clone.changes ?? 0) : 0;
});
// F15: the live object differs from Git in a way ArgoCD does not report.
const drifted = computed(() => !!props.container.drifted && argoQuiet(props.container.argo));

// Container state/health → the shared node-status visual language.
const status = computed(() => {
  // A cluster the hub cannot reach: whatever the card says is a snapshot.
  if (props.container.stale) return 'unknown';
  if (props.container.health === 'unhealthy') return 'degraded';
  switch (props.container.state) {
    case 'running':
      return 'online';
    case 'restarting':
    case 'starting':
      return 'pending';
    case 'paused':
      return 'disabled';
    case 'unknown':
      return 'unknown';
    default:
      return 'offline';
  }
});

const tone = computed(
  () =>
    ((
      {
        online: 'up',
        degraded: 'degraded',
        pending: 'warn',
        disabled: 'unknown',
        unknown: 'unknown',
        offline: 'down',
      } as const
    )[status.value] ?? 'unknown'),
);

const shortImage = computed(() => {
  const image = props.container.image ?? '';
  return image.split('/').pop()?.split('@')[0] ?? image;
});

const stateLabel = computed(() => {
  if (props.container.stale) {
    return props.container.stale_reason
      ? t('service.staleReason', { reason: props.container.stale_reason })
      : t('service.stale');
  }
  const state =
    props.container.health === 'unhealthy' ? 'unhealthy' : (props.container.state ?? 'unknown');
  return props.container.reason ? `${state} · ${props.container.reason}` : state;
});

// Live usage line: pct for docker, millicores for k8s, bytes for both.
const usage = computed(() => {
  const container = props.container;
  const parts: string[] = [];
  if (container.cpu_pct !== null && container.cpu_pct !== undefined) {
    parts.push(`${container.cpu_pct.toFixed(1)}%`);
  } else if (container.cpu_millis !== null && container.cpu_millis !== undefined) {
    parts.push(`${container.cpu_millis}m`);
  }
  if (container.mem_bytes !== null && container.mem_bytes !== undefined) {
    parts.push(formatBytes(container.mem_bytes, 0));
  }
  return parts.join(' · ');
});

// ── front panel (machine cards) ────────────────────────────────────────────
// Nodes with a UI and endpoints are both machines: front-panel chrome, and a
// home in the dashboard rail rather than the services grid. The rack lights
// and the chassis glow are wired to the node's real telemetry when an agent
// reports any (endpoints just idle): LED flicker follows CPU, neon follows
// network I/O.
const isMachine = computed(
  () => props.container.source === 'node' || props.container.source === 'endpoint',
);
const nodeSamples = computed<Record<string, number>>(() =>
  isMachine.value
    ? (live.nodeList.find((n) => n.uuid === props.container.node_uuid)?.live?.samples ?? {})
    : {},
);
const rackNetBps = computed(() =>
  Object.entries(nodeSamples.value)
    .filter(([name]) => name.startsWith('net.') && /\.(rx|tx)_bps$/.test(name))
    .reduce((sum, [, value]) => sum + value, 0),
);
const rackStyle = computed(() => {
  if (!isMachine.value) return undefined;
  const cpu = nodeSamples.value['cpu.pct'];
  // Idle ticks lazily (×1.6), a pegged CPU gets frantic (×0.35).
  const rate = cpu === undefined ? 1 : 1.6 - (Math.min(cpu, 100) / 100) * 1.25;
  // Log scale: ~10 kB/s of idle chatter is invisible, tens of MB/s max out.
  const bps = rackNetBps.value;
  const glow = bps > 0 ? Math.min(Math.max((Math.log10(bps) - 4) / 3.5, 0), 1) : 0;
  return {
    '--rack-rate': rate.toFixed(2),
    '--rack-glow': glow.toFixed(2),
    // Same trick as BfStatusDot: a per-node phase offset so panels never
    // blink in unison across cards.
    '--rack-desync': String(desyncMs(props.container.node_uuid)),
  };
});
const rackTip = computed(() => {
  const cpu = nodeSamples.value['cpu.pct'];
  const parts: string[] = [];
  if (cpu !== undefined) parts.push(`cpu ${cpu.toFixed(0)}%`);
  if (rackNetBps.value > 0) parts.push(`net ${formatBps(rackNetBps.value)}`);
  return parts.join(' · ');
});

const displayName = computed(() => props.container.meta.name || props.container.name);
// "5.4.0 · minor" — the class tells how big a step the registry proposes.
const updateTip = computed(() => {
  const c = props.container;
  if (!c.update) return '';
  return c.update_kind ? `${c.update} · ${t(`updates.kind.${c.update_kind}`)}` : c.update;
});
const iconIsImage = computed(() => /^(https?:\/\/|\/)/.test(props.container.meta.icon ?? ''));

// No explicit icon → resolve one from the service name (selfh.st via hub).
watchEffect(() => {
  if (!props.container.meta.icon && props.container.source !== 'node') {
    icons.ensure(props.container);
  }
});
const autoIcon = computed(() =>
  props.container.meta.icon ? null : icons.iconFor(props.container),
);
// Index miss and the service has a URL → its own favicon, via the hub.
const faviconUrl = computed(() =>
  !props.container.meta.icon && props.container.meta.url && icons.isMiss(props.container)
    ? `/api/v1/icons/service/${encodeURIComponent(props.container.id)}`
    : null,
);
const autoIconBroken = ref(false);
const faviconBroken = ref(false);
const metaIconBroken = ref(false);
watch(faviconUrl, () => (faviconBroken.value = false));
watch(
  () => props.container.meta.icon,
  () => (metaIconBroken.value = false),
);
watch(autoIcon, () => (autoIconBroken.value = false));

// ── customize (name/icon/url/group/hide overrides) ─────────────────────────
const editing = ref(false);
const busy = ref(false);
const form = reactive({ name: '', icon: '', url: '', group: '', hide: false });
// Values the bifrost.* labels/annotations set: an empty field inherits them,
// so the editor says so instead of silently reverting on save.
const inherited = computed(() => props.container.label_meta ?? {});
const inheritedKeys = computed(() =>
  (['name', 'icon', 'url', 'group', 'hide'] as const).filter(
    (key) => inherited.value[key] !== undefined && inherited.value[key] !== '',
  ),
);
const placeholderFor = (key: 'name' | 'icon' | 'url' | 'group'): string =>
  inherited.value[key]
    ? t('service.inherits', { value: inherited.value[key] })
    : t(`service.${key}`);

function openEdit(eventArg: Event): void {
  eventArg.preventDefault();
  eventArg.stopPropagation();
  form.name = props.container.meta.name ?? '';
  form.icon = props.container.meta.icon ?? '';
  form.url = props.container.meta.url ?? '';
  form.group = props.container.meta.group ?? '';
  form.hide = props.container.meta.hide ?? false;
  editing.value = true;
}

async function save(): Promise<void> {
  busy.value = true;
  try {
    // k8s overrides key on the card id's kind:namespace:name tail — the bare
    // workload name is ambiguous across namespaces.
    const key =
      props.container.source === 'k8s'
        ? props.container.id.split(':').slice(2).join(':')
        : props.container.name;
    await api.putServiceMeta(props.container.node_uuid, key, { ...form });
    await live.snapshot();
    editing.value = false;
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <component
    :is="container.meta.url && !editing ? 'a' : 'div'"
    :href="editing ? undefined : container.meta.url"
    target="_blank"
    rel="noreferrer"
    class="wrap"
  >
    <BfCard
      :interactive="!editing && !!container.meta.url"
      class="container-card"
      :class="{
        'is-down': status === 'offline' || status === 'disabled',
        'node-ui': isMachine,
        'has-tools': !!target && !ui.editing,
      }"
      :style="rackStyle"
    >
      <form v-if="editing" class="edit-form" @submit.prevent="save" @click.stop>
        <input v-model="form.name" class="field" :placeholder="placeholderFor('name')" />
        <input v-model="form.icon" class="field bf-metric" :placeholder="placeholderFor('icon')" />
        <input v-model="form.url" class="field bf-metric" :placeholder="placeholderFor('url')" />
        <input v-model="form.group" class="field" :placeholder="placeholderFor('group')" />
        <label class="hide-row">
          <input v-model="form.hide" type="checkbox" />
          {{ t('service.hide') }}
        </label>
        <p v-if="inheritedKeys.length > 0" class="inherit-hint">
          {{ t('service.inheritHint', { keys: inheritedKeys.join(', ') }) }}
        </p>
        <span class="edit-actions">
          <AuButton size="sm" variant="secondary" type="button" @click="editing = false">
            {{ t('service.cancel') }}
          </AuButton>
          <AuButton type="submit" size="sm" variant="primary" :disabled="busy">
            {{ t('service.save') }}
          </AuButton>
        </span>
      </form>

      <template v-else>
        <!-- The dot IS the state — top-right, details on hover. Everything
             else that deserves a glance without costing card height stacks
             under it as a quiet glyph: an update upstream, drift ArgoCD
             ignores. -->
        <span class="corner">
          <span class="dot-wrap bf-tip-bl" :data-bf-tip="stateLabel">
            <BfStatusDot :status="status" :desync-id="container.id" :size="9" />
          </span>
          <span
            v-if="container.update"
            class="glyph update-glyph bf-tip-bl"
            :data-bf-tip="updateTip"
          >
            <BfIcon :path="mdiPackageUp" :size="14" />
          </span>
          <span
            v-if="drifted"
            class="glyph drift-glyph bf-tip-bl"
            :data-bf-tip="t('service.driftedTip')"
          >
            <BfIcon :path="mdiVectorDifference" :size="13" />
          </span>
        </span>
        <!-- Every card customizes here — docker, machine and k8s (whose
             overrides layer on top of its annotations). Customization is an
             edit-mode affordance, not everyday chrome. -->
        <button
          v-if="ui.editing"
          class="edit"
          type="button"
          :aria-label="t('service.edit')"
          @click="openEdit"
        >
          <BfIcon :path="mdiPencil" :size="12" />
        </button>
        <!-- Control plane: a details link to the service drawer for every
             card that has a target, and the ⋯ action menu when this browser
             may act on it. Quiet chrome — the corner lights up on hover. -->
        <span v-if="target && !ui.editing" class="tools" @click.stop.prevent @pointerdown.stop>
          <button
            type="button"
            class="tool bf-tip-bl"
            :data-bf-tip="t('actions.details')"
            :aria-label="t('actions.details')"
            @click="openDrawer"
          >
            <BfIcon :path="mdiInformationOutline" :size="12" />
          </button>
          <ServiceMenu v-if="canAct" :card="container" />
        </span>
        <div class="head">
          <span v-if="container.meta.icon && !metaIconBroken" class="icon">
            <img
              v-if="iconIsImage"
              :src="container.meta.icon"
              alt=""
              loading="lazy"
              @error="metaIconBroken = true"
            />
            <template v-else>{{ container.meta.icon }}</template>
          </span>
          <span v-else-if="isMachine" class="icon node-glyph">
            <BfIcon :path="mdiServer" :size="20" />
          </span>
          <span v-else-if="autoIcon && !autoIconBroken" class="icon">
            <img :src="autoIcon" alt="" loading="lazy" @error="autoIconBroken = true" />
          </span>
          <span v-else-if="faviconUrl && !faviconBroken" class="icon">
            <img :src="faviconUrl" alt="" loading="lazy" @error="faviconBroken = true" />
          </span>
          <div class="id">
            <span class="name" :data-bf-tip="container.name">
              <span class="name-text">{{ displayName }}</span>
              <BfIcon v-if="container.meta.url" :path="mdiOpenInNew" :size="12" class="ext" />
            </span>
            <p class="image bf-metric" :data-bf-tip="container.image ?? undefined">
              <span class="image-text">{{ shortImage }}</span>
            </p>
          </div>
        </div>
        <footer class="foot">
          <span v-if="usage && status === 'online'" class="usage bf-metric">{{ usage }}</span>
          <BfChip v-if="container.meta.hide" tone="unknown">{{ t('service.hidden') }}</BfChip>
          <BfChip v-if="container.reason" tone="degraded" mono class="reason">
            {{ container.reason }}
          </BfChip>
          <BfChip v-if="drift" tone="warn" mono class="reason bf-tip-bl" :data-bf-tip="driftTip">
            {{ drift }}
          </BfChip>
          <BfChip
            v-if="argo"
            :tone="argoTone(argo)"
            mono
            class="reason bf-tip-bl"
            :data-bf-tip="t('service.argoTip', { app: argo.name, sync: argo.sync ?? '?', health: argo.health ?? '?' })"
          >
            argo · {{ argoLabel(argo) }}
          </BfChip>
          <BfChip
            v-if="behind"
            tone="unknown"
            mono
            class="reason bf-tip-bl"
            :data-bf-tip="t('service.behindTip', { n: behind })"
          >
            {{ t('service.behind', { n: behind }) }}
          </BfChip>
          <BfChip
            v-if="dirty"
            tone="degraded"
            mono
            class="reason bf-tip-bl"
            :data-bf-tip="t('service.dirtyTip', { n: dirty, node: container.node_name })"
          >
            {{ t('service.dirty') }}
          </BfChip>
          <span class="node">{{ container.node_name }}</span>
        </footer>
        <!-- Machines get a front panel: a strip of activity LEDs where the
             app footer would be, blinking to the node's real telemetry. -->
        <span
          v-if="isMachine"
          class="rack"
          :data-bf-tip="rackTip || undefined"
          aria-hidden="true"
        >
          <i /><i /><i /><i /><i />
        </span>
      </template>
    </BfCard>
  </component>
</template>

<style scoped>
.wrap {
  text-decoration: none;
  color: inherit;
  display: block;
  border-radius: var(--bf-radius-card);
}
.container-card {
  position: relative;
  display: flex;
  flex-direction: column;
  gap: 0.55rem;
  padding: 0.8rem 0.85rem;
}
/* Lift the hovered card above its siblings so the tooltip never hides. */
.container-card:hover {
  z-index: 5;
}
/* Down services fade back; the dot stays at full strength. */
.is-down > :not(.corner) {
  opacity: 0.55;
}
.usage {
  font-size: 0.68rem;
  color: var(--bf-ink-muted);
  white-space: nowrap;
}
/* The corner rail grows LEFTWARD along the name row (dot anchored in the
   corner): stacking downward collided with the footer and the tools on a
   three-icon card. */
.corner {
  position: absolute;
  top: 0.65rem;
  right: 0.7rem;
  display: flex;
  flex-direction: row-reverse;
  align-items: center;
  gap: 0.45rem;
}
/* With glyphs beside the dot, the name row yields them the room. */
.container-card:has(.corner .glyph) .head {
  padding-right: 3.8rem;
}
.dot-wrap {
  display: inline-flex;
}
.glyph {
  display: inline-flex;
}
.update-glyph {
  color: var(--bf-status-warn);
}
.drift-glyph {
  color: var(--bf-status-warn);
}
.head {
  display: flex;
  align-items: center;
  gap: 0.65rem;
  min-width: 0;
  /* keep clear of the corner dot */
  padding-right: 1.1rem;
}
/* The icon is the face of the card. */
.icon {
  flex: none;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 34px;
  height: 34px;
  font-size: 1.5rem;
  line-height: 1;
}
.icon img {
  width: 34px;
  height: 34px;
  max-width: 100%;
  object-fit: contain;
  border-radius: var(--bf-radius-ctl);
}
.id {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 0.1rem;
}
/* Truncation lives on the inner text spans: the outer elements carry the
   styled tooltip (::after), which overflow:hidden would clip. */
.name {
  display: inline-flex;
  align-items: center;
  gap: 0.3rem;
  font-weight: 600;
  font-size: 0.9rem;
  color: var(--bf-ink-strong);
  min-width: 0;
  max-width: 100%;
}
.name-text {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.ext {
  flex: none;
  color: var(--bf-ink-faint);
}
.image {
  margin: 0;
  font-size: 0.66rem;
  color: var(--bf-ink-muted);
}
.node-glyph {
  color: var(--bf-ink-muted);
}
.image-text {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
/* Node UIs are machines, not apps: chassis look — faint horizontal vents
   across the surface, no footer (the name IS the node), and a front panel
   of blinking activity LEDs, movie-server style. */
.container-card.node-ui {
  background: repeating-linear-gradient(
    180deg,
    transparent 0 5px,
    color-mix(in srgb, var(--bf-line) 45%, transparent) 5px 6px
  );
  /* Chassis neon: brand light bleeding through the edges, scaled by the
     node's real network throughput (--rack-glow 0→1 from agent samples).
     Slow transition — telemetry arrives every few seconds; the glow should
     warm up and cool down, not step. */
  border-color: color-mix(
    in srgb,
    var(--bf-brand) calc(18% + var(--rack-glow, 0) * 45%),
    var(--bf-line)
  );
  box-shadow:
    0 0 calc(8px + var(--rack-glow, 0) * 16px) -6px
      color-mix(in srgb, var(--bf-brand) calc(25% + var(--rack-glow, 0) * 55%), transparent),
    inset 0 0 18px -12px
      color-mix(in srgb, var(--bf-brand) calc(var(--rack-glow, 0) * 60%), transparent);
  transition:
    border-color 1.2s,
    box-shadow 1.2s,
    transform var(--bf-dur-150);
}
/* Hover keeps the neon and adds the usual lift. */
.container-card.node-ui:hover {
  border-color: color-mix(
    in srgb,
    var(--bf-brand) calc(30% + var(--rack-glow, 0) * 45%),
    var(--bf-line)
  );
  box-shadow:
    0 0 calc(10px + var(--rack-glow, 0) * 18px) -6px
      color-mix(in srgb, var(--bf-brand) calc(35% + var(--rack-glow, 0) * 55%), transparent),
    var(--bf-shadow-lift);
}
/* Powered-off chassis: no neon. */
.container-card.node-ui.is-down,
.container-card.node-ui.is-down:hover {
  border-color: var(--bf-line);
  box-shadow: none;
}
.container-card.node-ui .foot {
  display: none;
}
.container-card.node-ui .image {
  color: var(--bf-ink-muted);
}
.rack {
  display: flex;
  align-items: center;
  gap: 0.32rem;
  min-height: 1rem;
  width: fit-content;
}
/* All periods scale with --rack-rate (CPU-driven: idle ×1.6 → pegged ×0.35)
   and every card starts at its own --rack-desync phase, so two machines
   never blink in unison unless their load really matches. */
.rack i {
  width: 4px;
  height: 4px;
  border-radius: 50%;
  background: var(--bf-status-up);
  box-shadow: 0 0 6px 1px color-mix(in srgb, var(--bf-status-up) 70%, transparent);
  animation: bf-led-data calc(2.1s * var(--rack-rate, 1)) steps(1, end) infinite;
  animation-delay: calc(var(--rack-desync, 0) * -1ms);
}
.rack i:nth-child(2) {
  animation-duration: calc(1.4s * var(--rack-rate, 1));
  animation-delay: calc(var(--rack-desync, 0) * -1ms - 0.35s);
}
.rack i:nth-child(3) {
  animation-duration: calc(2.7s * var(--rack-rate, 1));
  animation-delay: calc(var(--rack-desync, 0) * -1ms - 0.9s);
}
.rack i:nth-child(4) {
  background: var(--bf-brand);
  box-shadow: 0 0 6px 1px color-mix(in srgb, var(--bf-brand) 70%, transparent);
  animation: bf-led-breathe 2.6s ease-in-out infinite;
  animation-delay: calc(var(--rack-desync, 0) * -1ms);
}
.rack i:nth-child(5) {
  background: var(--bf-status-warn);
  box-shadow: 0 0 6px 1px color-mix(in srgb, var(--bf-status-warn) 70%, transparent);
  animation-duration: calc(3.7s * var(--rack-rate, 1));
  animation-delay: calc(var(--rack-desync, 0) * -1ms - 1.6s);
}
/* Hard on/off flicker — disk-activity language, not a smooth pulse. */
@keyframes bf-led-data {
  0%,
  100% {
    opacity: 1;
  }
  11% {
    opacity: 0.2;
  }
  17% {
    opacity: 1;
  }
  43% {
    opacity: 0.2;
  }
  48% {
    opacity: 1;
  }
  72% {
    opacity: 0.25;
  }
  78% {
    opacity: 1;
  }
}
/* A dead machine has a dead panel — no blinking, no glow. */
.is-down .rack i {
  animation: none;
  opacity: 0.25;
  box-shadow: none;
}
/* The one soft light on the panel: a slow status breathe. */
@keyframes bf-led-breathe {
  0%,
  100% {
    opacity: 0.35;
  }
  50% {
    opacity: 1;
  }
}
.foot {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.3rem 0.5rem;
  min-height: 1rem;
}
/* Nothing in the footer squeezes: chips and the usage keep their width and
   wrap to the next row instead of truncating to two letters. */
.foot > * {
  flex: none;
  max-width: 100%;
}
.node {
  flex: 0 1 auto;
  margin-left: auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 0.68rem;
  color: var(--bf-ink-faint);
}
/* Customize affordance: only rendered in global edit mode. */
.edit {
  position: absolute;
  bottom: 0.5rem;
  right: 0.5rem;
  z-index: 2;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 22px;
  height: 22px;
  padding: 0;
  border: 1px solid var(--bf-line);
  border-radius: var(--bf-radius-ctl);
  background: var(--bf-surface-raised);
  color: var(--bf-ink-secondary);
  cursor: pointer;
  transition:
    color var(--bf-dur-150),
    border-color var(--bf-dur-150);
}
.edit:hover {
  color: var(--bf-ink);
  border-color: var(--bf-line-hover);
}
/* Control-plane corner: details + actions, faint until the card is hovered
   or focused (touch: always at rest opacity, still tappable). */
.tools {
  position: absolute;
  bottom: 0.45rem;
  right: 0.5rem;
  z-index: 2;
  display: inline-flex;
  align-items: center;
  gap: 0.25rem;
  opacity: 0.5;
  transition: opacity var(--bf-dur-150);
}
.container-card:hover .tools,
.container-card:focus-within .tools,
.tools:has([aria-expanded='true']) {
  opacity: 1;
}
.tool {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 22px;
  height: 22px;
  padding: 0;
  border: 1px solid var(--bf-line);
  border-radius: var(--bf-radius-ctl);
  background: var(--bf-surface-raised);
  color: var(--bf-ink-secondary);
  cursor: pointer;
  transition:
    color var(--bf-dur-150),
    border-color var(--bf-dur-150);
}
.tool:hover {
  color: var(--bf-ink);
  border-color: var(--bf-line-hover);
}
/* The footer keeps clear of the corner tools. */
.container-card.has-tools .foot {
  padding-right: 3.4rem;
}
/* An open action menu must float above sibling cards. */
.container-card:has(.popover) {
  z-index: 12;
}
.reason {
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.edit-form {
  display: flex;
  flex-direction: column;
  gap: 0.4rem;
}
.inherit-hint {
  margin: 0;
  font-size: 0.7rem;
  line-height: 1.35;
  color: var(--bf-ink-muted);
}
.field {
  font: inherit;
  font-size: 0.78rem;
  padding: 0.3rem 0.55rem;
  background: var(--bf-surface-sunken);
  border: 1px solid var(--bf-line);
  border-radius: var(--bf-radius-ctl);
  color: var(--bf-ink);
  transition: border-color var(--bf-dur-150);
}
.field:focus {
  border-color: var(--bf-brand);
  outline: none;
}
.field::placeholder {
  color: var(--bf-ink-faint);
}
.hide-row {
  display: flex;
  align-items: center;
  gap: 0.45rem;
  font-size: 0.75rem;
  color: var(--bf-ink-secondary);
  cursor: pointer;
}
.edit-actions {
  display: flex;
  justify-content: flex-end;
  gap: 0.4rem;
}
</style>
