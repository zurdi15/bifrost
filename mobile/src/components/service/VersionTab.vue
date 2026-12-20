<script setup lang="ts">
import { FileText, GitCommitHorizontal, GitPullRequestArrow, RefreshCw, Undo2 } from '@lucide/vue';
import { AuAlert, AuButton, AuCard, AuChip, AuInput, AuNumberInput, AuSkeleton } from 'audhumla';
import { computed, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { RouterLink } from 'vue-router';

import { hub } from '../../api/hub';
import type { ContainerInfo, GitopsCommit, GitopsImage, GitopsService } from '../../api/types';
import { canAct as canActOn } from '../../domain/cards';
import { useRunAction } from '../../lib/runAction';
import { WEB_TONE } from '../../lib/tones';
import { useWebT } from '../../lib/webI18n';
import { useSnapshot } from '../../stores/snapshot';
import { useUpdates } from '../../stores/updates';
import { formatDelta } from '../../utils/format';
import {
  argoHealthTone,
  argoSyncTone,
  imageRepo,
  imageTag,
  shortSha,
  withTag,
} from '../../utils/gitops';
import { parseTarget } from '../../utils/targets';
import PolicySelect from '../PolicySelect.vue';

/** What Git says this service runs, and every way to move it: a tag, replicas, Argo, a revert. */
const props = defineProps<{ target: string; card: ContainerInfo }>();
const emit = defineEmits<{ openFile: [path: string] }>();
const { t } = useI18n();
const { tw } = useWebT();
const snapshot = useSnapshot();
const updates = useUpdates();
const { run, busy } = useRunAction();

const name = computed(() => props.card.meta.name || props.card.name);
const canAct = computed(() => canActOn(props.card, snapshot.node(props.card.node_uuid)));
const gitops = ref<GitopsService | null>(null);
const gitopsError = ref('');
const commits = ref<GitopsCommit[]>([]);
const commitsLoaded = ref(false);

async function load() {
  try {
    gitops.value = await hub.gitopsService(props.target);
    gitopsError.value = '';
  } catch (e) {
    gitopsError.value = (e as Error).message;
  }
  try {
    commits.value = await hub.gitopsCommits(props.target, 50);
  } catch {
    commits.value = [];
  }
  commitsLoaded.value = true;
}
watch(() => props.target, load, { immediate: true });
watch(() => snapshot.versions.gitops, load);
onMounted(() => {
  if (!updates.loaded) void updates.load();
});

const updateRow = computed(() => updates.rowFor(props.target));
const drafts = ref<Record<string, string>>({});
const key = (img: GitopsImage) => `${img.file}:${img.line}`;
const draftFor = (img: GitopsImage) => drafts.value[key(img)] ?? imageTag(img.image);
const setDraft = (img: GitopsImage, value: string) =>
  (drafts.value = { ...drafts.value, [key(img)]: value });
watch(gitops, () => (drafts.value = {}));

function candidates(image: string): string[] {
  const current = imageTag(image);
  const out = new Set<string>();
  const row = updateRow.value;
  if (row && imageRepo(row.image) === imageRepo(image))
    for (const tag of [row.candidates.patch, row.candidates.minor, row.candidates.major])
      if (tag && tag !== current) out.add(tag);
  if (props.card.update && props.card.update !== current) out.add(props.card.update);
  if (props.card.drift?.running) {
    const running = imageTag(props.card.drift.running);
    if (running !== current) out.add(running);
  }
  return [...out];
}

function setVersion(img: GitopsImage) {
  const tag = draftFor(img).trim();
  if (!tag || tag === imageTag(img.image)) return;
  void run({
    kind: 'gitops.image.set',
    target: props.target,
    label: tw('drawer.version.updateLabel', { name: name.value, tag }),
    params: { image: withTag(img.image, tag), container: img.container ?? undefined },
  });
}
function adopt() {
  const running = props.card.drift?.running ?? props.card.image;
  if (!running) return;
  void run({
    kind: 'gitops.image.set',
    target: props.target,
    label: tw('drawer.version.adoptLabel', { name: name.value }),
    params: { image: running, deploy: false },
    note: tw('actions.note.adopt'),
  });
}
function revert(commit: GitopsCommit) {
  void run({
    kind: 'gitops.revert',
    target: props.target,
    label: tw('drawer.version.revertLabel', { sha: shortSha(commit.sha) }),
    params: { commit: commit.sha },
    note: tw('drawer.version.revertConfirm'),
    destructive: true,
  });
}
function argo(kind: 'argo.refresh' | 'argo.sync', hard = false) {
  const app = props.card.argo?.name ?? name.value;
  void run({
    kind,
    target: props.target,
    label: `${tw(`actions.kind.${kind}`)} ${app}${hard ? ` (${tw('drawer.argo.hardRefresh')})` : ''}`,
    params: hard ? { hard } : {},
    confirm: kind === 'argo.sync',
  });
}

// ── replicas: a commit, then Argo; 0 pauses the service ──
const parsed = computed(() => parseTarget(props.target));
const scalable = computed(
  () =>
    !!props.card.git &&
    parsed.value?.family === 'k8s' &&
    ['deployment', 'statefulset'].includes(parsed.value.kind),
);
const replicas = ref<number>(props.card.replicas ?? 1);
watch(
  () => props.card.replicas,
  (n) => (replicas.value = n ?? 1),
);
const replicasChanged = computed(() => replicas.value !== (props.card.replicas ?? 1));
function scale() {
  const n = replicas.value;
  void run({
    kind: 'k8s.scale',
    target: props.target,
    label: tw('drawer.replicas.label', { name: name.value, n }),
    params: { replicas: n },
    note: tw('drawer.replicas.hint'),
  });
}
const ago = (ts: number) =>
  tw('drawer.version.ago', { t: formatDelta(Math.floor(Date.now() / 1000) - ts) });
</script>

<template>
  <div class="grid grid-cols-[minmax(0,1fr)] gap-4">
    <AuCard>
      <h3 class="mb-3 font-display text-base">{{ tw('drawer.version.title') }}</h3>
      <AuAlert v-if="gitopsError" tone="danger">{{ gitopsError }}</AuAlert>
      <AuSkeleton v-else-if="!gitops" class="h-24" />
      <div v-else class="grid grid-cols-[minmax(0,1fr)] gap-4">
        <p v-if="!gitops.images.length" class="text-sm text-ink-muted">
          {{ tw('drawer.version.noImages') }}
        </p>
        <form
          v-for="img in gitops.images"
          :key="key(img)"
          class="grid grid-cols-[minmax(0,1fr)] gap-2"
          @submit.prevent="setVersion(img)"
        >
          <div class="grid gap-0.5">
            <span v-if="img.container" class="text-sm font-medium">{{ img.container }}</span>
            <span class="au-metric text-xs break-all text-ink-muted">{{ img.image }}</span>
          </div>
          <button
            type="button"
            class="au-metric flex items-center gap-1 text-start text-xs text-accent"
            @click="emit('openFile', img.file)"
          >
            <FileText class="size-3.5 shrink-0" aria-hidden="true" />
            <span class="break-all">{{ img.file }}:{{ img.line }}</span>
          </button>
          <div class="flex gap-2">
            <AuInput
              :model-value="draftFor(img)"
              :aria-label="t('service.version.tag')"
              :placeholder="imageTag(img.image)"
              class="au-metric min-w-0 flex-1"
              autocapitalize="off"
              spellcheck="false"
              @update:model-value="(v) => setDraft(img, String(v ?? ''))"
            />
            <AuButton
              type="submit"
              :icon="GitCommitHorizontal"
              :disabled="busy(target) || !canAct || draftFor(img).trim() === imageTag(img.image)"
            >
              {{ tw('drawer.version.update') }}
            </AuButton>
          </div>
          <div v-if="candidates(img.image).length" class="flex flex-wrap gap-1.5">
            <AuChip
              v-for="tag in candidates(img.image)"
              :key="tag"
              as="button"
              size="sm"
              :pressed="draftFor(img) === tag"
              class="au-metric"
              @click="setDraft(img, tag)"
            >
              {{ tag }}
            </AuChip>
          </div>
        </form>
        <p class="text-xs text-ink-muted">{{ tw('drawer.version.pinHint') }}</p>
        <div v-if="updateRow" class="grid grid-cols-[minmax(0,1fr)] gap-2">
          <PolicySelect :subject="target" :policy="updateRow.policy" />
          <p v-if="updateRow.update" class="au-metric text-xs text-ink-muted">
            {{
              tw('updates.proposes', {
                tag: updateRow.update,
                kind: tw(`updates.kind.${updateRow.update_kind ?? 'patch'}`),
              })
            }}
          </p>
          <RouterLink to="/updates" class="text-sm text-accent">{{
            tw('updates.title')
          }}</RouterLink>
        </div>
        <AuAlert v-if="card.drift" tone="warning">
          {{
            tw('drawer.version.drift', {
              git: imageTag(card.drift.git),
              running: imageTag(card.drift.running),
            })
          }}
          <template #actions>
            <AuButton
              size="sm"
              variant="secondary"
              :disabled="busy(target) || !canAct"
              @click="adopt"
            >
              {{ tw('actions.kind.gitops.adopt') }}
            </AuButton>
          </template>
        </AuAlert>
      </div>
    </AuCard>

    <AuCard v-if="scalable">
      <h3 class="mb-3 font-display text-base">{{ tw('drawer.replicas.title') }}</h3>
      <div class="flex flex-wrap items-center gap-3">
        <AuNumberInput
          v-model="replicas"
          :min="0"
          :max="20"
          :aria-label="tw('drawer.replicas.title')"
        />
        <span class="au-metric text-sm text-ink-muted">
          <template v-if="card.replicas !== null && card.replicas !== undefined">
            {{ tw('drawer.replicas.current', { n: card.replicas }) }}
          </template>
        </span>
        <AuChip v-if="replicas === 0" size="sm" tone="neutral">{{
          tw('drawer.replicas.paused')
        }}</AuChip>
      </div>
      <p class="mt-2 text-xs text-ink-muted">{{ tw('drawer.replicas.hint') }}</p>
      <AuButton
        class="mt-3"
        :icon="GitCommitHorizontal"
        :disabled="!replicasChanged || busy(target) || !canAct"
        @click="scale"
      >
        {{ tw('drawer.replicas.apply') }}
      </AuButton>
    </AuCard>

    <AuCard v-if="card.argo">
      <h3 class="mb-3 font-display text-base">ArgoCD</h3>
      <dl class="grid grid-cols-2 gap-3 text-sm">
        <div class="grid gap-0.5">
          <dt class="au-caption">{{ tw('drawer.argo.app') }}</dt>
          <dd class="au-metric">{{ card.argo.name }}</dd>
        </div>
        <div class="grid gap-0.5">
          <dt class="au-caption">{{ tw('drawer.argo.revision') }}</dt>
          <dd class="au-metric">{{ shortSha(card.argo.revision) }}</dd>
        </div>
        <div class="grid justify-items-start gap-1">
          <dt class="au-caption">{{ tw('drawer.argo.sync') }}</dt>
          <dd>
            <AuChip size="sm" :tone="WEB_TONE[argoSyncTone(card.argo.sync)]">{{
              card.argo.sync ?? '?'
            }}</AuChip>
          </dd>
        </div>
        <div class="grid justify-items-start gap-1">
          <dt class="au-caption">{{ tw('drawer.argo.health') }}</dt>
          <dd>
            <AuChip size="sm" :tone="WEB_TONE[argoHealthTone(card.argo.health)]">{{
              card.argo.health ?? '?'
            }}</AuChip>
          </dd>
        </div>
      </dl>
      <div class="mt-3 flex flex-wrap gap-2">
        <AuButton
          size="sm"
          variant="secondary"
          :icon="RefreshCw"
          :disabled="busy(target) || !canAct"
          @click="argo('argo.refresh')"
        >
          {{ tw('drawer.argo.refresh') }}
        </AuButton>
        <AuButton
          size="sm"
          variant="secondary"
          :disabled="busy(target) || !canAct"
          @click="argo('argo.refresh', true)"
        >
          {{ tw('drawer.argo.hardRefresh') }}
        </AuButton>
        <AuButton
          size="sm"
          :icon="GitPullRequestArrow"
          :disabled="busy(target) || !canAct"
          @click="argo('argo.sync')"
        >
          {{ tw('drawer.argo.syncNow') }}
        </AuButton>
      </div>
    </AuCard>

    <AuCard>
      <h3 class="mb-3 font-display text-base">{{ tw('drawer.version.commits') }}</h3>
      <p v-if="commitsLoaded && !commits.length" class="text-sm text-ink-muted">
        {{ tw('drawer.version.noCommits') }}
      </p>
      <ul class="grid grid-cols-[minmax(0,1fr)] divide-y divide-line">
        <li
          v-for="c in commits"
          :key="c.sha"
          class="grid gap-1 py-2.5"
          :class="c.reverted_by ? 'opacity-60' : undefined"
        >
          <div class="flex items-center gap-2">
            <span class="au-metric text-xs text-accent">{{ shortSha(c.sha) }}</span>
            <span class="au-metric text-xs text-ink-muted">{{ ago(c.created_at) }}</span>
            <span class="flex-1" />
            <AuButton
              v-if="canAct && !c.reverted_by && c.kind !== 'gitops.revert'"
              size="sm"
              variant="ghost"
              :icon="Undo2"
              :disabled="busy(target)"
              @click="revert(c)"
            >
              {{ tw('drawer.version.revert') }}
            </AuButton>
          </div>
          <p class="text-sm break-words">{{ c.message }}</p>
          <AuChip v-if="c.reverted_by" size="sm" tone="neutral" class="justify-self-start">
            {{ tw('drawer.version.revertedBy', { sha: shortSha(c.reverted_by) }) }}
          </AuChip>
        </li>
      </ul>
    </AuCard>
  </div>
</template>
