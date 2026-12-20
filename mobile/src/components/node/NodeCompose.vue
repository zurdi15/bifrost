<script setup lang="ts">
import { GitBranch, Plus } from '@lucide/vue';
import { AuButton, AuCard, AuChip, AuStatusDot, type AuChipTone } from 'audhumla';
import { computed } from 'vue';
import { RouterLink } from 'vue-router';

import type { ContainerInfo } from '../../api/types';
import { canAct } from '../../domain/cards';
import { useRunAction } from '../../lib/runAction';
import { useWebT } from '../../lib/webI18n';
import { useSnapshot } from '../../stores/snapshot';
import { formatDelta } from '../../utils/format';
import { cloneState, shortRemote, shortSha, type CloneState } from '../../utils/gitops';
import { drawerPath, targetFor } from '../../utils/targets';

/**
 * The compose projects a node runs, each with the clone it comes from: whether the host is on the
 * deploy branch, and one button that deploys as by hand (git pull, compose up) through its agent.
 */
const props = defineProps<{ uuid: string }>();
const { tw } = useWebT();
const snapshot = useSnapshot();
const { run, busy } = useRunAction();

interface Project {
  name: string;
  workingDir: string;
  clone: ContainerInfo['clone'];
  state: CloneState;
  services: ContainerInfo[];
  anchor: ContainerInfo;
}
const node = computed(() => snapshot.node(props.uuid));
const projects = computed<Project[]>(() => {
  const byProject = new Map<string, ContainerInfo[]>();
  for (const c of snapshot.snapshot?.containers[props.uuid] ?? []) {
    if (!c.compose) continue;
    byProject.set(c.compose.project, [...(byProject.get(c.compose.project) ?? []), c]);
  }
  return [...byProject.entries()]
    .flatMap(([name, services]) => {
      const sorted = [...services].sort((a, b) => a.name.localeCompare(b.name));
      const anchor = sorted[0];
      if (!anchor) return [];
      return [
        {
          name,
          workingDir: anchor.compose?.working_dir ?? '',
          clone: anchor.clone ?? null,
          state: cloneState(anchor.clone),
          services: sorted,
          anchor,
        },
      ];
    })
    .sort((a, b) => a.name.localeCompare(b.name));
});
const canDeploy = computed(() => {
  const first = projects.value[0];
  return !!first && canAct(first.anchor, node.value);
});

const DOT: Record<string, 'success' | 'warning' | 'danger' | 'neutral'> = {
  running: 'success',
  restarting: 'warning',
  paused: 'neutral',
};
const dot = (c: ContainerInfo) =>
  c.health === 'unhealthy' ? 'warning' : (DOT[c.state ?? ''] ?? 'danger');
const CLONE_TONE: Record<CloneState, AuChipTone> = {
  current: 'success',
  behind: 'warning',
  dirty: 'danger',
  none: 'neutral',
  foreign: 'neutral',
  unknown: 'neutral',
};
function cloneText(p: Project): string {
  switch (p.state) {
    case 'none':
      return tw('compose.notClone');
    case 'foreign':
      return tw('compose.foreign', { remote: shortRemote(p.clone?.remote) });
    case 'behind':
      return tw('compose.behind', { n: p.clone?.behind ?? 0 });
    case 'dirty':
      return tw('compose.dirty', { n: p.clone?.changes ?? 0 });
    case 'current':
      return tw('compose.current');
    default:
      return tw('compose.unknown');
  }
}
const checked = (p: Project) =>
  p.clone?.checked_at
    ? tw('compose.checked', { t: formatDelta(Math.floor(Date.now() / 1000) - p.clone.checked_at) })
    : null;
const deployable = (p: Project) => ['current', 'behind', 'unknown', 'dirty'].includes(p.state);
const projectBusy = (p: Project) =>
  p.services.some((c) => !!targetFor(c) && busy(targetFor(c) ?? ''));
function deploy(p: Project) {
  const target = targetFor(p.anchor);
  if (!target) return;
  void run({
    kind: 'compose.deploy',
    target,
    label: tw('compose.deployLabel', { project: p.name }),
    params: { service: false },
  });
}
</script>

<template>
  <section v-if="projects.length" class="grid grid-cols-[minmax(0,1fr)] gap-3">
    <div class="flex items-center gap-2">
      <h2 class="flex-1 font-display text-lg">{{ tw('compose.title') }}</h2>
      <AuChip size="sm" class="au-metric">{{ tw('compose.count', { n: projects.length }) }}</AuChip>
    </div>
    <AuCard v-for="p in projects" :key="p.name">
      <div class="flex flex-wrap items-center gap-2">
        <span class="min-w-0 flex-1 truncate font-medium">{{ p.name }}</span>
        <AuChip size="sm" :tone="CLONE_TONE[p.state]">{{ cloneText(p) }}</AuChip>
      </div>
      <p class="au-metric mt-1 text-xs break-all text-ink-muted">{{ p.workingDir }}</p>
      <p v-if="p.clone" class="au-metric mt-0.5 text-xs break-all text-ink-muted">
        {{ shortRemote(p.clone.remote)
        }}<template v-if="p.clone.branch"> · {{ p.clone.branch }}</template
        ><template v-if="p.clone.head"> · {{ shortSha(p.clone.head) }}</template>
        <template v-if="checked(p)"> · {{ checked(p) }}</template>
      </p>
      <p v-if="p.state === 'dirty'" class="mt-1 text-xs text-danger">
        {{ tw('compose.dirtyNote') }}
      </p>
      <ul class="mt-3 flex flex-wrap gap-1.5">
        <li v-for="c in p.services" :key="c.id">
          <RouterLink v-if="targetFor(c)" :to="drawerPath(targetFor(c) ?? '')">
            <AuChip size="sm" class="au-metric">
              <template #leading><AuStatusDot :tone="dot(c)" :label="c.state ?? ''" /></template>
              {{ c.compose?.service ?? c.name }}
            </AuChip>
          </RouterLink>
        </li>
      </ul>
      <AuButton
        v-if="deployable(p)"
        class="mt-3"
        size="sm"
        :variant="p.state === 'behind' ? 'primary' : 'secondary'"
        :icon="GitBranch"
        :loading="projectBusy(p)"
        :disabled="!canDeploy || p.state === 'dirty'"
        @click="deploy(p)"
      >
        {{ tw('compose.deploy') }}
      </AuButton>
    </AuCard>
    <RouterLink
      v-if="canDeploy && projects.some((p) => p.clone?.tracked)"
      :to="{ path: '/services/new', query: { kind: 'docker', node: uuid } }"
      class="flex items-center gap-1.5 justify-self-start text-sm text-accent"
    >
      <Plus class="size-4" aria-hidden="true" />{{ tw('compose.new') }}
    </RouterLink>
  </section>
</template>
