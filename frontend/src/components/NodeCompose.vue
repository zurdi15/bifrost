<script setup lang="ts">
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';
import { mdiPlus, mdiSourceBranchSync } from '@mdi/js';

import type { ContainerInfo } from '@/api/types';
import BfButton from '@/lib/primitives/BfButton.vue';
import BfChip from '@/lib/primitives/BfChip.vue';
import BfIcon from '@/lib/primitives/BfIcon.vue';
import BfCard from '@/lib/structural/BfCard.vue';
import BfStatusDot from '@/lib/data/BfStatusDot.vue';
import { useControlStore } from '@/stores/control';
import { useLiveStore } from '@/stores/live';
import { formatDelta } from '@/utils/format';
import { cloneState, shortRemote, shortSha, type CloneState } from '@/utils/gitops';
import { drawerPath, targetFor } from '@/utils/targets';

// The compose projects a node runs, each with the Git clone it comes from
// (docs/control-plane.md, F10): one glance says whether the host is on the
// deploy branch, and one button runs the deploy the way you would by hand —
// git pull, compose up — through the node's own agent.
const props = defineProps<{ uuid: string }>();

const { t } = useI18n();
const live = useLiveStore();
const control = useControlStore();

interface Project {
  name: string;
  workingDir: string;
  clone: ContainerInfo['clone'];
  state: CloneState;
  services: ContainerInfo[];
  /** Any container of the project: the deploy target (whole project). */
  anchor: ContainerInfo;
}

const node = computed(() => live.nodes.get(props.uuid) ?? null);
const projects = computed<Project[]>(() => {
  const byProject = new Map<string, ContainerInfo[]>();
  for (const c of live.containers.get(props.uuid) ?? []) {
    if (!c.compose) continue;
    const list = byProject.get(c.compose.project) ?? [];
    list.push(c);
    byProject.set(c.compose.project, list);
  }
  return [...byProject.entries()]
    .map(([name, services]) => {
      const sorted = [...services].sort((a, b) => a.name.localeCompare(b.name));
      const anchor = sorted[0];
      return {
        name,
        workingDir: anchor.compose?.working_dir ?? '',
        clone: anchor.clone ?? null,
        state: cloneState(anchor.clone),
        services: sorted,
        anchor,
      };
    })
    .sort((a, b) => a.name.localeCompare(b.name));
});

const canDeploy = computed(() => !!node.value && control.canAct(projects.value[0]?.anchor ?? ({} as ContainerInfo), node.value));

function dotStatus(c: ContainerInfo): string {
  if (c.health === 'unhealthy') return 'degraded';
  switch (c.state) {
    case 'running':
      return 'online';
    case 'paused':
      return 'disabled';
    case 'restarting':
      return 'pending';
    default:
      return 'offline';
  }
}

function cloneTone(state: CloneState): 'up' | 'warn' | 'degraded' | 'unknown' | 'neutral' {
  switch (state) {
    case 'current':
      return 'up';
    case 'behind':
      return 'warn';
    case 'dirty':
      return 'degraded';
    default:
      return 'unknown';
  }
}
function checkedAgo(p: Project): string | null {
  const ts = p.clone?.checked_at;
  if (!ts) return null;
  return t('compose.checked', { t: formatDelta(Math.floor(Date.now() / 1000) - ts) });
}

function cloneText(p: Project): string {
  switch (p.state) {
    case 'none':
      return t('compose.notClone');
    case 'foreign':
      return t('compose.foreign', { remote: shortRemote(p.clone?.remote) });
    case 'behind':
      return t('compose.behind', { n: p.clone?.behind ?? 0 });
    case 'dirty':
      return t('compose.dirty', { n: p.clone?.changes ?? 0 });
    case 'current':
      return t('compose.current');
    default:
      return t('compose.unknown');
  }
}

async function deploy(p: Project): Promise<void> {
  const target = targetFor(p.anchor);
  if (!target) return;
  await control.run('compose.deploy', target, t('compose.deployLabel', { project: p.name }), {
    service: false,
  });
}
function busy(p: Project): boolean {
  return p.services.some((c) => {
    const target = targetFor(c);
    return !!target && control.isBusy(target);
  });
}
</script>

<template>
  <section v-if="projects.length > 0" class="compose">
    <header class="head">
      <h3 class="title">{{ t('compose.title') }}</h3>
      <BfChip mono>{{ t('compose.count', { n: projects.length }) }}</BfChip>
      <span class="head-spacer" />
      <RouterLink
        v-if="canDeploy && projects.some((p) => p.clone?.tracked)"
        :to="{ path: '/services/new', query: { kind: 'docker', node: uuid } }"
        class="new-link"
      >
        <BfIcon :path="mdiPlus" :size="13" />
        {{ t('compose.new') }}
      </RouterLink>
    </header>
    <div class="grid bf-stagger">
      <BfCard v-for="(p, i) in projects" :key="p.name" class="project" :style="{ '--i': i }">
        <div class="row">
          <span class="name">{{ p.name }}</span>
          <BfChip :tone="cloneTone(p.state)" mono>{{ cloneText(p) }}</BfChip>
          <span class="spacer" />
          <BfButton
            v-if="p.state === 'current' || p.state === 'behind' || p.state === 'unknown' || p.state === 'dirty'"
            size="sm"
            :variant="p.state === 'behind' ? 'primary' : 'ghost'"
            :disabled="!canDeploy || busy(p) || p.state === 'dirty'"
            :data-bf-tip="
              p.state === 'dirty'
                ? t('compose.dirtyNote')
                : !canDeploy
                  ? t('control.notice.noCapability')
                  : undefined
            "
            class="bf-tip-bl"
            @click="deploy(p)"
          >
            <BfIcon :path="mdiSourceBranchSync" :size="13" />
            {{ busy(p) ? t('actions.status.running') : t('compose.deploy') }}
          </BfButton>
        </div>
        <p class="dir bf-metric">{{ p.workingDir }}</p>
        <p v-if="p.clone" class="clone bf-metric">
          {{ shortRemote(p.clone.remote) }}
          <template v-if="p.clone.branch"> · {{ p.clone.branch }}</template>
          <template v-if="p.clone.head"> · {{ shortSha(p.clone.head) }}</template>
          <template v-if="checkedAgo(p)"> · {{ checkedAgo(p) }}</template>
        </p>
        <p v-if="p.state === 'dirty'" class="dirty-note">{{ t('compose.dirtyNote') }}</p>
        <ul class="services">
          <li v-for="c in p.services" :key="c.id">
            <RouterLink :to="drawerPath(targetFor(c) ?? '')" class="svc">
              <BfStatusDot :status="dotStatus(c)" :desync-id="c.id" :size="7" />
              <span class="svc-name">{{ c.compose?.service ?? c.name }}</span>
              <span class="svc-image bf-metric">{{ c.image }}</span>
              <BfChip v-if="c.drift" tone="warn" mono>{{ t('compose.drift') }}</BfChip>
            </RouterLink>
          </li>
        </ul>
      </BfCard>
    </div>
  </section>
</template>

<style scoped>
.compose {
  margin-top: 1.2rem;
}
.head {
  display: flex;
  align-items: center;
  gap: 0.6rem;
  margin-bottom: 0.7rem;
}
.head-spacer {
  flex: 1;
}
.new-link {
  display: inline-flex;
  align-items: center;
  gap: 0.3rem;
  padding: 0.25rem 0.65rem;
  border: 1px solid color-mix(in srgb, var(--bf-brand) 35%, transparent);
  border-radius: var(--bf-radius-pill);
  font-size: 0.74rem;
  font-weight: 600;
  color: var(--bf-brand);
  text-decoration: none;
  transition:
    border-color var(--bf-dur-150),
    background-color var(--bf-dur-150);
}
.new-link:hover {
  border-color: var(--bf-brand);
  background: var(--bf-brand-tint);
}
.title {
  margin: 0;
  font-size: 0.7rem;
  font-weight: 650;
  text-transform: uppercase;
  letter-spacing: 0.12em;
  color: var(--bf-ink-muted);
}
.grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(320px, 1fr));
  gap: 1rem;
}
.project {
  display: flex;
  flex-direction: column;
  gap: 0.3rem;
  min-width: 0;
}
.row {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  flex-wrap: wrap;
}
.name {
  font-size: 0.95rem;
  font-weight: 650;
  color: var(--bf-ink-strong);
}
.spacer {
  flex: 1;
}
.dir,
.clone {
  margin: 0;
  font-size: 0.68rem;
  color: var(--bf-ink-faint);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.clone {
  color: var(--bf-ink-muted);
}
.dirty-note {
  margin: 0.15rem 0 0;
  font-size: 0.72rem;
  color: var(--bf-status-degraded);
}
.services {
  list-style: none;
  margin: 0.5rem 0 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 0.15rem;
}
.svc {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  padding: 0.3rem 0.4rem;
  border-radius: var(--bf-radius-ctl);
  color: var(--bf-ink);
  text-decoration: none;
  font-size: 0.78rem;
  transition: background-color var(--bf-dur-150);
}
.svc:hover {
  background: var(--bf-surface-raised);
}
.svc-name {
  font-weight: 600;
}
.svc-image {
  flex: 1;
  min-width: 0;
  font-size: 0.68rem;
  color: var(--bf-ink-faint);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
</style>
