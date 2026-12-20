<script setup lang="ts">
import { computed, onScopeDispose, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import { mdiChevronDown, mdiChevronUp, mdiClose } from '@mdi/js';

import type { ActionInfo } from '@/api/types';
import ActionLog from '@/components/ActionLog.vue';
import BfIcon from '@/lib/primitives/BfIcon.vue';
import { TRAY_LINGER_S, useControlStore } from '@/stores/control';
import { targetName } from '@/utils/targets';

// Bottom-right stack of what is happening: running actions with their live
// log, recent results that linger a while, and refusals from the hub. Fed
// by the bus, so actions started elsewhere (the app, a script) show up too.
const { t, te } = useI18n();
const control = useControlStore();

const now = ref(Math.floor(Date.now() / 1000));
const timer = setInterval(() => (now.value = Math.floor(Date.now() / 1000)), 1000);
onScopeDispose(() => clearInterval(timer));

const visible = computed(() =>
  control.recent.filter((a) => {
    if (control.dismissed.has(a.id)) return false;
    if (a.status === 'queued' || a.status === 'running') return true;
    if (control.expanded === a.id) return true;
    return (a.finished_at ?? a.created_at) > now.value - TRAY_LINGER_S;
  }),
);

const isLive = (a: ActionInfo): boolean => a.status === 'queued' || a.status === 'running';

function kindText(kind: string): string {
  const key = `actions.kind.${kind}`;
  return te(key) ? t(key) : kind;
}

function elapsed(a: ActionInfo): string {
  const from = a.started_at ?? a.created_at;
  const to = isLive(a) ? now.value : (a.finished_at ?? now.value);
  const s = Math.max(0, to - from);
  if (s < 60) return `${s}s`;
  return `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, '0')}s`;
}

function toggleLog(a: ActionInfo): void {
  control.expanded = control.expanded === a.id ? null : a.id;
}

// A deploy that failed after its commit offers the way back (F13 canary):
// the hub names the commit, the button reverts it. Nothing reverts alone.
interface Rollback {
  commit: string;
  revert_kind?: string;
}
function rollbackOf(a: ActionInfo): Rollback | null {
  const rb = a.result?.rollback;
  if (!rb || typeof rb !== 'object') return null;
  const commit = (rb as Record<string, unknown>).commit;
  if (typeof commit !== 'string' || !commit) return null;
  const kind = (rb as Record<string, unknown>).revert_kind;
  return { commit, revert_kind: typeof kind === 'string' ? kind : undefined };
}
async function rollback(a: ActionInfo): Promise<void> {
  const rb = rollbackOf(a);
  if (!rb) return;
  await control.run(
    rb.revert_kind ?? 'gitops.revert',
    a.target,
    t('actions.rollbackLabel', { sha: rb.commit.slice(0, 7) }),
    { commit: rb.commit },
  );
}
</script>

<template>
  <aside
    v-if="visible.length > 0 || control.notices.length > 0"
    class="tray"
    :aria-label="t('actions.tray')"
  >
    <div v-for="notice in control.notices" :key="`n${notice.id}`" class="entry notice bf-rise-in">
      <div class="row">
        <span class="dot failed" aria-hidden="true" />
        <span class="text">
          <span class="label">{{ t(notice.key) }}</span>
          <span v-if="notice.detail" class="sub bf-metric">{{ notice.detail }}</span>
        </span>
        <button
          type="button"
          class="icon-btn"
          :aria-label="t('actions.dismiss')"
          @click="control.dismissNotice(notice.id)"
        >
          <BfIcon :path="mdiClose" :size="12" />
        </button>
      </div>
    </div>

    <div
      v-for="a in visible"
      :key="a.id"
      class="entry bf-rise-in"
      :class="[a.status, { expanded: control.expanded === a.id }]"
    >
      <div class="row">
        <span class="dot" :class="a.status" aria-hidden="true" />
        <span class="text">
          <span class="label">{{ a.label || kindText(a.kind) }}</span>
          <span class="sub bf-metric">
            {{ targetName(a.target) }} · {{ t(`actions.status.${a.status}`) }} · {{ elapsed(a) }}
            <template v-if="a.requested_by"> · {{ t('actions.via', { who: a.requested_by }) }}</template>
          </span>
        </span>
        <button
          v-if="isLive(a)"
          type="button"
          class="text-btn"
          @click="control.cancel(a.id)"
        >
          {{ t('actions.cancel') }}
        </button>
        <button
          type="button"
          class="icon-btn"
          :aria-label="control.expanded === a.id ? t('actions.hideLog') : t('actions.log')"
          :aria-expanded="control.expanded === a.id"
          @click="toggleLog(a)"
        >
          <BfIcon :path="control.expanded === a.id ? mdiChevronDown : mdiChevronUp" :size="14" />
        </button>
        <button
          v-if="!isLive(a)"
          type="button"
          class="icon-btn"
          :aria-label="t('actions.dismiss')"
          @click="control.dismiss(a.id)"
        >
          <BfIcon :path="mdiClose" :size="12" />
        </button>
      </div>
      <p v-if="a.error" class="error bf-metric">{{ a.error }}</p>
      <div v-if="!isLive(a) && rollbackOf(a)" class="rollback">
        <span class="sub bf-metric">{{ rollbackOf(a)!.commit.slice(0, 7) }}</span>
        <button type="button" class="text-btn strong" @click="rollback(a)">
          {{ t('actions.rollback') }}
        </button>
      </div>
      <ActionLog v-if="control.expanded === a.id" :id="a.id" />
    </div>
  </aside>
</template>

<style scoped>
.tray {
  position: fixed;
  right: 1rem;
  bottom: 1rem;
  z-index: 35;
  display: flex;
  flex-direction: column;
  gap: 0.45rem;
  width: min(26rem, calc(100vw - 2rem));
  max-height: min(60vh, 34rem);
  overflow-y: auto;
  pointer-events: none;
}
.entry {
  pointer-events: auto;
  display: flex;
  flex-direction: column;
  gap: 0.4rem;
  padding: 0.55rem 0.65rem;
  border: 1px solid var(--bf-line-strong);
  border-radius: var(--bf-radius-card);
  background: color-mix(in srgb, var(--bf-surface-raised) 90%, transparent);
  -webkit-backdrop-filter: blur(16px) saturate(1.3);
  backdrop-filter: blur(16px) saturate(1.3);
  box-shadow: var(--bf-shadow-lift);
}
.entry.failed,
.entry.notice {
  border-color: color-mix(in srgb, var(--bf-status-down) 45%, var(--bf-line-strong));
}
.entry.succeeded {
  border-color: color-mix(in srgb, var(--bf-status-up) 35%, var(--bf-line-strong));
}
.row {
  display: flex;
  align-items: center;
  gap: 0.55rem;
  min-width: 0;
}
/* Same heartbeat language as BfStatusDot: a running action pulses. */
.dot {
  --dot-color: var(--bf-status-unknown);
  position: relative;
  flex: none;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--dot-color);
}
.dot.queued {
  --dot-color: var(--bf-status-warn);
}
.dot.running,
.dot.succeeded {
  --dot-color: var(--bf-status-up);
}
.dot.failed {
  --dot-color: var(--bf-status-down);
}
.dot.running::after {
  content: '';
  position: absolute;
  inset: 0;
  border-radius: 50%;
  background: var(--dot-color);
  animation: bf-pulse 1.6s ease-out infinite;
}
.text {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 0.05rem;
}
.label {
  font-size: 0.82rem;
  font-weight: 600;
  color: var(--bf-ink-strong);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.sub {
  font-size: 0.66rem;
  color: var(--bf-ink-muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.icon-btn,
.text-btn {
  flex: none;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  height: 22px;
  padding: 0 0.3rem;
  border: 1px solid transparent;
  border-radius: var(--bf-radius-ctl);
  background: transparent;
  color: var(--bf-ink-muted);
  font: inherit;
  font-size: 0.7rem;
  cursor: pointer;
  transition:
    color var(--bf-dur-150),
    border-color var(--bf-dur-150);
}
.icon-btn {
  width: 22px;
  padding: 0;
}
.icon-btn:hover,
.text-btn:hover {
  color: var(--bf-ink);
  border-color: var(--bf-line-hover);
}
.rollback {
  display: flex;
  align-items: center;
  gap: 0.5rem;
}
.text-btn.strong {
  color: var(--bf-brand);
  border-color: color-mix(in srgb, var(--bf-brand) 45%, transparent);
}
.text-btn.strong:hover {
  color: var(--bf-brand-hover);
  border-color: var(--bf-brand);
}
.error {
  margin: 0;
  font-size: 0.68rem;
  color: var(--bf-status-down);
  white-space: pre-wrap;
  word-break: break-word;
}
@media (max-width: 720px) {
  .tray {
    right: 0.75rem;
    bottom: calc(4.9rem + env(safe-area-inset-bottom));
    width: calc(100vw - 1.5rem);
  }
}
</style>
