<script setup lang="ts">
import { GitCommitHorizontal, Plus, X } from '@lucide/vue';
import {
  AuAlert,
  AuButton,
  AuCard,
  AuCheckbox,
  AuChip,
  AuField,
  AuIconButton,
  AuInput,
  AuNumberInput,
  AuPasswordInput,
  AuSegmented,
  AuSelect,
  AuSkeleton,
  AuSteps,
} from 'audhumla';
import { computed, onMounted, reactive, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRoute, useRouter } from 'vue-router';

import { ApiError } from '../api/client';
import { hub } from '../api/hub';
import type { K8sClusterInfo, K8sWorkloadInfo, ScaffoldPreview } from '../api/types';
import CodeView from '../components/CodeView.vue';
import SuggestInput from '../components/SuggestInput.vue';
import { useRunAction } from '../lib/runAction';
import { useWebT } from '../lib/webI18n';
import { useSnapshot } from '../stores/snapshot';
import { useUpdates } from '../stores/updates';
import { imageRepo } from '../utils/gitops';
import {
  RESOURCE_SIZES,
  RESOURCE_TEXT,
  buildSpec,
  defaultHost,
  defaultProjectDir,
  emptyForm,
  formErrors,
  specTarget,
  validateName,
} from '../utils/scaffold';
import { drawerPath } from '../utils/targets';

/**
 * The web's "new service" wizard: it writes exactly the files you would write by hand, shows
 * them, and commits. Where → what → storage and config → the result, before it lands in Git.
 */
const { t } = useI18n();
const { tw, has } = useWebT();
const route = useRoute();
const router = useRouter();
const snapshot = useSnapshot();
const updates = useUpdates();
const { run } = useRunAction();

const STEPS = ['destination', 'service', 'storage', 'review'] as const;
type Step = (typeof STEPS)[number];
const step = ref<Step>('destination');
const stepIndex = computed(() => STEPS.indexOf(step.value));
const steps = computed(() =>
  STEPS.map((value) => ({ value, label: tw(`scaffold.steps.${value}`) })),
);
const form = reactive(emptyForm());

const clusters = ref<K8sClusterInfo[]>([]);
const workloads = ref<K8sWorkloadInfo[]>([]);
const domain = ref('');
const gitopsOn = ref<boolean | null>(null);
onMounted(async () => {
  const [clusterList, workloadList, gateway, gitops] = await Promise.allSettled([
    hub.k8sClusters(),
    hub.k8sWorkloads(),
    hub.gateway(),
    hub.gitops(),
  ]);
  if (clusterList.status === 'fulfilled')
    clusters.value = clusterList.value.filter((c) => c.enabled);
  if (workloadList.status === 'fulfilled') workloads.value = workloadList.value;
  if (gateway.status === 'fulfilled') domain.value = gateway.value.domain ?? '';
  gitopsOn.value = gitops.status === 'fulfilled' ? gitops.value.configured : false;
  if (!updates.loaded) void updates.load();
  // A node page pre-picks Docker and the node; a cluster link the cluster.
  if (route.query.kind === 'docker') form.kind = 'docker';
  if (typeof route.query.node === 'string') {
    form.kind = 'docker';
    form.nodeUuid = route.query.node;
  }
  if (typeof route.query.cluster === 'string') form.clusterId = Number(route.query.cluster);
  if (form.kind === 'k8s' && form.clusterId === null && clusters.value.length === 1)
    form.clusterId = clusters.value[0]?.id ?? null;
});

const containersOf = (uuid: string | null) =>
  uuid ? (snapshot.snapshot?.containers[uuid] ?? []) : [];
// Docker destinations: nodes whose agent allows control and that already run a compose project
// tracked in the GitOps repo — that clone is where the new project folder goes.
const dockerNodes = computed(() =>
  snapshot.nodes.filter(
    (n) =>
      n.caps?.includes('docker.control') &&
      containersOf(n.uuid).some((c) => c.compose && c.clone?.tracked),
  ),
);
const projectDirs = computed(() => {
  const set = new Set<string>();
  for (const c of containersOf(form.nodeUuid)) {
    const file = c.compose?.file;
    if (file?.includes('/')) set.add(file.slice(0, file.lastIndexOf('/')));
  }
  return [...set].sort();
});
const namespaces = computed(() =>
  [
    ...new Set(
      workloads.value.filter((w) => w.cluster_id === form.clusterId).map((w) => w.namespace),
    ),
  ].sort(),
);
const groups = computed(() =>
  [
    ...new Set(
      [...snapshot.cards, ...snapshot.hiddenCards]
        .map((c) => c.meta.group)
        .filter((g): g is string => !!g),
    ),
  ].sort(),
);
const tagSuggestions = computed(() => {
  const repo = imageRepo(form.image.trim());
  if (!repo) return [];
  const out = new Set<string>();
  for (const row of updates.rows) {
    if (imageRepo(row.image) !== repo) continue;
    out.add(row.current);
    for (const tag of [row.candidates.patch, row.candidates.minor, row.candidates.major])
      if (tag) out.add(tag);
  }
  return [...out].map((tag) => `${repo}:${tag}`);
});

// The host and the project folder follow the name until edited by hand.
const hostTouched = ref(false);
watch(
  () => [form.name, domain.value],
  () => !hostTouched.value && (form.host = defaultHost(form.name, domain.value)),
);
const projectTouched = ref(false);
watch(
  () => form.name,
  () => !projectTouched.value && (form.projectDir = defaultProjectDir(form.name)),
);
const host = computed({
  get: () => form.host,
  set: (v: string) => {
    hostTouched.value = true;
    form.host = v;
  },
});
const projectDir = computed({
  get: () => form.projectDir,
  set: (v: string) => {
    projectTouched.value = true;
    form.projectDir = v;
  },
});

const nameError = computed(() => (form.name ? validateName(form.name) : null));
const errors = computed(() => formErrors(form));
const stepErrors = computed<string[]>(() => {
  const all = errors.value;
  switch (step.value) {
    case 'destination':
      return all.filter((e) =>
        ['cluster', 'namespace', 'node', 'projectDir', 'composeFile'].includes(e),
      );
    case 'service':
      return all.filter(
        (e) => e.startsWith('name') || ['image', 'port', 'host', 'replicas'].includes(e),
      );
    case 'storage':
      return all.filter((e) => ['volumes', 'secretValue'].includes(e));
    default:
      return all;
  }
});
const errorText = (code: string) =>
  has(`scaffold.err.${code}`) ? tw(`scaffold.err.${code}`) : code;
const volumePlaceholder = (i: number) => {
  const name = form.volumes[i]?.name.trim() || `vol${i + 1}`;
  return form.kind === 'k8s'
    ? tw('scaffold.volumePathDefault', {
        ns: form.namespace || 'ns',
        app: form.name || 'app',
        vol: name,
      })
    : './data';
};

const clusterId = computed({
  get: () => (form.clusterId === null ? '' : String(form.clusterId)),
  set: (v: string) => (form.clusterId = v ? Number(v) : null),
});
const nodeUuid = computed({
  get: () => form.nodeUuid ?? '',
  set: (v: string) => (form.nodeUuid = v || null),
});

// ── review ──
const preview = ref<ScaffoldPreview | null>(null);
const previewState = ref<'idle' | 'loading' | 'ok' | 'error' | 'off'>('idle');
const previewError = ref('');
const activeFile = ref('');
const files = computed(() => Object.keys(preview.value?.files ?? {}).sort());
async function loadPreview() {
  preview.value = null;
  previewState.value = 'loading';
  try {
    preview.value = await hub.scaffoldPreview(buildSpec(form));
    activeFile.value = files.value[0] ?? '';
    previewState.value = 'ok';
  } catch (e) {
    if (e instanceof ApiError && e.status === 404) {
      previewState.value = 'off';
      return;
    }
    previewError.value = e instanceof ApiError ? e.detail : String(e);
    previewState.value = 'error';
  }
}
function next() {
  if (stepErrors.value.length) return;
  const following = STEPS[stepIndex.value + 1];
  if (!following) return;
  step.value = following;
  if (following === 'review') void loadPreview();
}
function back() {
  const previous = STEPS[stepIndex.value - 1];
  if (previous) step.value = previous;
}
function goTo(target: Step) {
  if (STEPS.indexOf(target) < stepIndex.value) step.value = target;
}
const creating = ref(false);
async function create() {
  if (previewState.value !== 'ok' || errors.value.length) return;
  creating.value = true;
  try {
    const spec = buildSpec(form);
    const target = specTarget(spec);
    const outcome = await run({
      kind: 'gitops.app.create',
      target,
      label: tw('scaffold.createLabel', { name: spec.name }),
      params: spec as unknown as Record<string, unknown>,
    });
    if (outcome?.action) void router.push(drawerPath(target));
  } finally {
    creating.value = false;
  }
}
const lines = (text: string) => text.replace(/\n$/, '').split('\n').length;
const RESTART = ['unless-stopped', 'always', 'on-failure', 'no'].map((value) => ({
  value,
  label: value,
}));
</script>

<template>
  <div class="grid grid-cols-[minmax(0,1fr)] gap-4 p-4 pb-8">
    <p class="text-sm text-ink-muted">{{ tw('scaffold.lede') }}</p>
    <AuAlert v-if="gitopsOn === false" tone="warning">{{ tw('gitops.offHint') }}</AuAlert>
    <AuSteps
      :steps="steps"
      :current="step"
      navigable
      :label="tw('scaffold.title')"
      @select="goTo"
    />

    <AuCard>
      <!-- 1 · destination -->
      <div v-if="step === 'destination'" class="grid grid-cols-[minmax(0,1fr)] gap-3">
        <AuSegmented
          v-model="form.kind"
          block
          :label="t('newService.kind')"
          :items="[
            { value: 'k8s', label: 'Kubernetes' },
            { value: 'docker', label: 'Docker' },
          ]"
        />
        <p class="text-xs text-ink-muted">{{ tw(`scaffold.kind.${form.kind}`) }}</p>
        <template v-if="form.kind === 'k8s'">
          <AuField :label="tw('scaffold.cluster')">
            <AuSelect
              v-model="clusterId"
              :label="tw('scaffold.cluster')"
              :items="clusters.map((c) => ({ value: String(c.id), label: c.name }))"
            />
          </AuField>
          <AuField :label="tw('scaffold.namespace')">
            <SuggestInput v-model="form.namespace" :options="namespaces" class="au-metric" />
          </AuField>
        </template>
        <template v-else>
          <AuField :label="tw('scaffold.node')">
            <AuSelect
              v-model="nodeUuid"
              :label="tw('scaffold.node')"
              :items="dockerNodes.map((n) => ({ value: n.uuid, label: n.name }))"
            />
          </AuField>
          <p v-if="!dockerNodes.length" class="text-xs text-ink-muted">
            {{ tw('scaffold.noDockerNodes') }}
          </p>
          <AuField :label="tw('scaffold.projectDir')" :hint="tw('scaffold.projectDirHint')">
            <SuggestInput
              v-model="projectDir"
              :options="projectDirs"
              placeholder="docker/name"
              class="au-metric"
            />
          </AuField>
          <AuField :label="tw('scaffold.composeFile')">
            <AuInput
              v-model="form.composeFile"
              class="au-metric"
              autocapitalize="off"
              spellcheck="false"
            />
          </AuField>
        </template>
      </div>

      <!-- 2 · service -->
      <div v-else-if="step === 'service'" class="grid grid-cols-[minmax(0,1fr)] gap-3">
        <AuField
          :label="tw('scaffold.name')"
          :error="nameError ? tw(`scaffold.err.name.${nameError}`) : undefined"
        >
          <AuInput
            v-model="form.name"
            placeholder="paperless"
            class="au-metric"
            autocapitalize="off"
            spellcheck="false"
          />
        </AuField>
        <AuField
          :label="tw('scaffold.image')"
          :hint="form.image && !form.image.includes(':') ? tw('scaffold.noTag') : undefined"
        >
          <SuggestInput
            v-model="form.image"
            :options="tagSuggestions"
            placeholder="ghcr.io/owner/app:1.2.3"
            class="au-metric"
          />
        </AuField>
        <AuField :label="tw('scaffold.port')">
          <AuInput v-model="form.port" inputmode="numeric" placeholder="8080" class="au-metric" />
        </AuField>
        <template v-if="form.kind === 'k8s'">
          <AuField :label="tw('scaffold.replicas')">
            <AuNumberInput v-model="form.replicas" :min="0" :max="20" />
          </AuField>
          <AuCheckbox v-model="form.ingress">{{ tw('scaffold.ingress') }}</AuCheckbox>
          <AuField
            v-if="form.ingress"
            :label="tw('scaffold.host')"
            :hint="domain ? undefined : tw('scaffold.noDomain')"
          >
            <AuInput
              v-model="host"
              :placeholder="domain ? `${form.name || 'name'}.${domain}` : 'app.example.net'"
              class="au-metric"
              autocapitalize="off"
              spellcheck="false"
            />
          </AuField>
          <AuField :label="tw('scaffold.resources')">
            <AuSegmented
              v-model="form.resources"
              block
              :label="tw('scaffold.resources')"
              :items="RESOURCE_SIZES.map((s) => ({ value: s, label: s }))"
            />
          </AuField>
          <p class="au-metric text-xs text-ink-muted">{{ RESOURCE_TEXT[form.resources] }}</p>
        </template>
        <AuField v-else :label="tw('scaffold.restart')">
          <AuSelect v-model="form.restart" :label="tw('scaffold.restart')" :items="RESTART" />
        </AuField>
        <h3 class="au-caption mt-2">{{ tw('scaffold.metaTitle') }}</h3>
        <AuField :label="tw('service.group')">
          <SuggestInput v-model="form.group" :options="groups" />
        </AuField>
        <AuField :label="tw('service.icon')">
          <AuInput v-model="form.icon" class="au-metric" autocapitalize="off" spellcheck="false" />
        </AuField>
        <AuCheckbox v-model="form.hide">{{ tw('service.hide') }}</AuCheckbox>
      </div>

      <!-- 3 · storage and config -->
      <div v-else-if="step === 'storage'" class="grid grid-cols-[minmax(0,1fr)] gap-3">
        <h3 class="au-caption">{{ tw('scaffold.volumes') }}</h3>
        <div
          v-for="(v, i) in form.volumes"
          :key="`v${i}`"
          class="grid grid-cols-[minmax(0,1fr)_auto] gap-1.5 rounded-ctl border border-line p-2"
        >
          <div class="grid grid-cols-[minmax(0,1fr)] gap-1.5">
            <AuInput
              v-if="form.kind === 'k8s'"
              v-model="v.name"
              :aria-label="tw('scaffold.volumeName')"
              :placeholder="tw('scaffold.volumeName')"
              class="au-metric"
              autocapitalize="off"
              spellcheck="false"
            />
            <AuInput
              v-model="v.mount"
              :aria-label="tw('scaffold.volumeMount')"
              :placeholder="tw('scaffold.volumeMount')"
              class="au-metric"
              autocapitalize="off"
              spellcheck="false"
            />
            <AuInput
              v-model="v.path"
              :aria-label="volumePlaceholder(i)"
              :placeholder="volumePlaceholder(i)"
              class="au-metric"
              autocapitalize="off"
              spellcheck="false"
            />
          </div>
          <AuIconButton
            :icon="X"
            variant="ghost"
            :label="tw('scaffold.remove')"
            @click="form.volumes.splice(i, 1)"
          />
        </div>
        <AuButton
          size="sm"
          variant="secondary"
          :icon="Plus"
          class="justify-self-start"
          @click="form.volumes.push({ name: '', mount: '', path: '' })"
        >
          {{ tw('scaffold.addVolume') }}
        </AuButton>

        <h3 class="au-caption mt-2">{{ tw('scaffold.env') }}</h3>
        <div
          v-for="(row, i) in form.env"
          :key="`e${i}`"
          class="grid grid-cols-[minmax(0,1fr)_auto] gap-1.5"
        >
          <div class="grid grid-cols-2 gap-1.5">
            <AuInput
              v-model="row.key"
              :aria-label="tw('scaffold.key')"
              :placeholder="tw('scaffold.key')"
              class="au-metric"
              autocapitalize="off"
              spellcheck="false"
            />
            <AuInput
              v-model="row.value"
              :aria-label="tw('scaffold.value')"
              :placeholder="tw('scaffold.value')"
              class="au-metric"
              autocapitalize="off"
              spellcheck="false"
            />
          </div>
          <AuIconButton
            :icon="X"
            variant="ghost"
            :label="tw('scaffold.remove')"
            @click="form.env.splice(i, 1)"
          />
        </div>
        <AuButton
          size="sm"
          variant="secondary"
          :icon="Plus"
          class="justify-self-start"
          @click="form.env.push({ key: '', value: '' })"
        >
          {{ tw('scaffold.addRow') }}
        </AuButton>

        <template v-if="form.kind === 'k8s'">
          <h3 class="au-caption mt-2">{{ tw('scaffold.secrets') }}</h3>
          <p class="text-xs text-ink-muted">{{ tw('scaffold.secretsHint') }}</p>
          <div
            v-for="(row, i) in form.secrets"
            :key="`s${i}`"
            class="grid grid-cols-[minmax(0,1fr)_auto] gap-1.5"
          >
            <div class="grid grid-cols-2 gap-1.5">
              <AuInput
                v-model="row.key"
                :aria-label="tw('scaffold.key')"
                :placeholder="tw('scaffold.key')"
                class="au-metric"
                autocapitalize="off"
                spellcheck="false"
              />
              <AuPasswordInput
                v-model="row.value"
                :aria-label="tw('scaffold.value')"
                :placeholder="tw('scaffold.value')"
                autocomplete="new-password"
              />
            </div>
            <AuIconButton
              :icon="X"
              variant="ghost"
              :label="tw('scaffold.remove')"
              @click="form.secrets.splice(i, 1)"
            />
          </div>
          <AuButton
            size="sm"
            variant="secondary"
            :icon="Plus"
            class="justify-self-start"
            @click="form.secrets.push({ key: '', value: '' })"
          >
            {{ tw('scaffold.addRow') }}
          </AuButton>
        </template>
      </div>

      <!-- 4 · review -->
      <div v-else class="grid grid-cols-[minmax(0,1fr)] gap-3">
        <AuSkeleton v-if="previewState === 'loading'" class="h-48" />
        <AuAlert v-else-if="previewState === 'off'" tone="info">{{
          tw('scaffold.previewOff')
        }}</AuAlert>
        <AuAlert v-else-if="previewState === 'error'" tone="danger">{{ previewError }}</AuAlert>
        <template v-else-if="preview">
          <AuAlert v-for="w in preview.warnings" :key="w" tone="warning">{{ w }}</AuAlert>
          <div class="flex flex-wrap gap-1.5">
            <AuChip
              v-for="path in files"
              :key="path"
              as="button"
              size="sm"
              :pressed="activeFile === path"
              class="au-metric"
              @click="activeFile = path"
            >
              {{ path.split('/').pop() }}
            </AuChip>
          </div>
          <div class="flex items-center gap-2">
            <span class="au-metric min-w-0 flex-1 text-xs break-all text-ink-muted">{{
              activeFile
            }}</span>
            <AuChip size="sm" class="au-metric">{{
              tw('scaffold.lines', { n: lines(preview.files[activeFile] ?? '') })
            }}</AuChip>
          </div>
          <CodeView :text="preview.files[activeFile] ?? ''" :label="activeFile" />
        </template>
      </div>

      <ul v-if="stepErrors.length && step !== 'review'" class="mt-3 grid gap-1 text-sm text-danger">
        <li v-for="code in stepErrors" :key="code">{{ errorText(code) }}</li>
      </ul>
      <footer class="mt-4 flex items-center gap-2">
        <AuButton v-if="stepIndex > 0" variant="ghost" @click="back">{{
          tw('scaffold.back')
        }}</AuButton>
        <span class="flex-1" />
        <AuButton v-if="step !== 'review'" :disabled="stepErrors.length > 0" @click="next">
          {{ step === 'storage' ? tw('scaffold.preview') : tw('scaffold.next') }}
        </AuButton>
        <template v-else>
          <AuButton v-if="previewState === 'error'" variant="secondary" @click="loadPreview">{{
            tw('scaffold.retry')
          }}</AuButton>
          <AuButton
            :icon="GitCommitHorizontal"
            :loading="creating"
            :disabled="previewState !== 'ok' || errors.length > 0"
            @click="create"
          >
            {{ tw('scaffold.create') }}
          </AuButton>
        </template>
      </footer>
    </AuCard>
  </div>
</template>
