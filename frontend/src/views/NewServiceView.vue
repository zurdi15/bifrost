<script setup lang="ts">
import { AuButton } from 'audhumla';
import { computed, onMounted, reactive, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRoute, useRouter } from 'vue-router';
import { mdiArrowLeft, mdiClose, mdiPlus, mdiSourceCommit } from '@mdi/js';

import { ApiError, api } from '@/api/client';
import type { K8sClusterInfo, K8sWorkloadInfo, ScaffoldPreview } from '@/api/types';
import BfChip from '@/lib/primitives/BfChip.vue';
import BfIcon from '@/lib/primitives/BfIcon.vue';
import BfCard from '@/lib/structural/BfCard.vue';
import { useControlStore } from '@/stores/control';
import { useLiveStore } from '@/stores/live';
import { useUpdatesStore } from '@/stores/updates';
import { imageRepo } from '@/utils/gitops';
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
} from '@/utils/scaffold';
import { drawerPath } from '@/utils/targets';

// The "new service" wizard (docs/control-plane.md, F12): it writes exactly
// the files you would write by hand, shows them, and commits. Four steps
// because the questions really come in that order — where, what, with what
// storage and config, and a look at the result before it lands in Git.
const { t, te } = useI18n();
const route = useRoute();
const router = useRouter();
const live = useLiveStore();
const control = useControlStore();
const updates = useUpdatesStore();

const STEPS = ['destination', 'service', 'storage', 'review'] as const;
type Step = (typeof STEPS)[number];
const step = ref<Step>('destination');
const stepIndex = computed(() => STEPS.indexOf(step.value));

const form = reactive(emptyForm());

// ── destinations ──
const clusters = ref<K8sClusterInfo[]>([]);
const workloads = ref<K8sWorkloadInfo[]>([]);
const domain = ref('');
const gitopsOn = ref<boolean | null>(null);

onMounted(async () => {
  const [clusterList, workloadList, gateway, gitops] = await Promise.allSettled([
    api.k8sClusters(),
    api.k8sWorkloads(),
    api.gatewayDomain(),
    api.gitops(),
  ]);
  if (clusterList.status === 'fulfilled') clusters.value = clusterList.value.filter((c) => c.enabled);
  if (workloadList.status === 'fulfilled') workloads.value = workloadList.value;
  if (gateway.status === 'fulfilled') domain.value = gateway.value;
  gitopsOn.value = gitops.status === 'fulfilled' ? gitops.value.configured : false;
  if (!updates.loaded) void updates.load();

  // Entry points pre-pick the destination: ?kind=docker&node=<uuid> from a
  // node page, ?kind=k8s&cluster=<id> from a cluster.
  const kind = String(route.query.kind ?? '');
  if (kind === 'docker') form.kind = 'docker';
  if (typeof route.query.node === 'string') {
    form.kind = 'docker';
    form.nodeUuid = route.query.node;
  }
  if (typeof route.query.cluster === 'string') form.clusterId = Number(route.query.cluster);
  if (form.kind === 'k8s' && form.clusterId === null && clusters.value.length === 1) {
    form.clusterId = clusters.value[0].id;
  }
});

// Docker destinations: nodes whose agent allows control and that already run
// at least one compose project tracked in the GitOps repo — that clone is
// where the new project folder goes.
const dockerNodes = computed(() =>
  live.nodeList.filter(
    (n) =>
      n.caps?.includes('docker.control') &&
      (live.containers.get(n.uuid) ?? []).some((c) => c.compose && c.clone?.tracked),
  ),
);
const projectDirs = computed(() => {
  const set = new Set<string>();
  for (const c of live.containers.get(form.nodeUuid ?? '') ?? []) {
    const file = c.compose?.file;
    if (file && file.includes('/')) set.add(file.slice(0, file.lastIndexOf('/')));
  }
  return [...set].sort();
});
const namespaces = computed(() => {
  const set = new Set<string>();
  for (const w of workloads.value) if (w.cluster_id === form.clusterId) set.add(w.namespace);
  return [...set].sort();
});
const groups = computed(() => {
  const set = new Set<string>();
  for (const c of [...live.containerList, ...live.hiddenContainers]) {
    if (c.meta.group) set.add(c.meta.group);
  }
  return [...set].sort();
});
// Tags the registry already knows for the typed repo, for the datalist.
const tagSuggestions = computed(() => {
  const repo = imageRepo(form.image.trim());
  if (!repo) return [];
  const out = new Set<string>();
  for (const row of updates.rows) {
    if (imageRepo(row.image) !== repo) continue;
    out.add(row.current);
    for (const tag of [row.candidates.patch, row.candidates.minor, row.candidates.major]) {
      if (tag) out.add(tag);
    }
  }
  return [...out].map((tag) => `${repo}:${tag}`);
});

// The host follows the name until someone edits it by hand.
const hostTouched = ref(false);
watch(
  () => [form.name, domain.value],
  () => {
    if (!hostTouched.value) form.host = defaultHost(form.name, domain.value);
  },
);
const projectTouched = ref(false);
watch(
  () => form.name,
  () => {
    if (!projectTouched.value) form.projectDir = defaultProjectDir(form.name);
  },
);

const nameError = computed(() => (form.name ? validateName(form.name) : null));
const errors = computed(() => formErrors(form));
const stepErrors = computed<string[]>(() => {
  const all = errors.value;
  switch (step.value) {
    case 'destination':
      return all.filter((e) => ['cluster', 'namespace', 'node', 'projectDir', 'composeFile'].includes(e));
    case 'service':
      return all.filter((e) => e.startsWith('name') || ['image', 'port', 'host', 'replicas'].includes(e));
    case 'storage':
      return all.filter((e) => ['volumes', 'secretValue'].includes(e));
    default:
      return all;
  }
});
function errorText(code: string): string {
  const key = `scaffold.err.${code}`;
  return te(key) ? t(key) : code;
}

function addRow(list: { key: string; value: string }[]): void {
  list.push({ key: '', value: '' });
}
function addVolume(): void {
  form.volumes.push({ name: '', mount: '', path: '' });
}
function volumePlaceholder(index: number): string {
  const name = form.volumes[index]?.name.trim() || `vol${index + 1}`;
  return form.kind === 'k8s'
    ? t('scaffold.volumePathDefault', { ns: form.namespace || 'ns', app: form.name || 'app', vol: name })
    : './data';
}

// ── review ──
const preview = ref<ScaffoldPreview | null>(null);
const previewState = ref<'idle' | 'loading' | 'ok' | 'error' | 'off'>('idle');
const previewError = ref('');
const activeFile = ref('');
const files = computed(() => Object.keys(preview.value?.files ?? {}).sort());

async function loadPreview(): Promise<void> {
  preview.value = null;
  previewState.value = 'loading';
  if (!(await control.ensureUnlocked())) {
    previewState.value = 'off';
    return;
  }
  try {
    preview.value = await api.scaffoldPreview(buildSpec(form));
    activeFile.value = files.value[0] ?? '';
    previewState.value = 'ok';
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) {
      previewState.value = 'off';
      return;
    }
    previewError.value =
      error instanceof ApiError ? (error.detail ?? error.message) : String(error);
    previewState.value = 'error';
  }
}

function next(): void {
  if (stepErrors.value.length > 0) return;
  const i = stepIndex.value;
  if (i < STEPS.length - 1) {
    step.value = STEPS[i + 1];
    if (step.value === 'review') void loadPreview();
  }
}
function back(): void {
  const i = stepIndex.value;
  if (i > 0) step.value = STEPS[i - 1];
}
function goTo(target: Step): void {
  if (STEPS.indexOf(target) < stepIndex.value) step.value = target;
}

const creating = ref(false);
async function create(): Promise<void> {
  if (previewState.value !== 'ok' || errors.value.length > 0) return;
  creating.value = true;
  try {
    const spec = buildSpec(form);
    const target = specTarget(spec);
    const action = await control.run(
      'gitops.app.create',
      target,
      t('scaffold.createLabel', { name: spec.name }),
      spec as unknown as Record<string, unknown>,
    );
    if (action) void router.push(drawerPath(target));
  } finally {
    creating.value = false;
  }
}

function lineCount(text: string): number {
  return text.replace(/\n$/, '').split('\n').length;
}
</script>

<template>
  <section class="wizard">
    <RouterLink to="/" class="back">
      <BfIcon :path="mdiArrowLeft" :size="15" />
      {{ t('drawer.back') }}
    </RouterLink>

    <header class="hero">
      <h1 class="title">{{ t('scaffold.title') }}</h1>
      <p class="lede">{{ t('scaffold.lede') }}</p>
    </header>

    <p v-if="!control.enabled" class="notice">{{ t('control.offHint') }}</p>
    <p v-else-if="gitopsOn === false" class="notice">{{ t('gitops.offHint') }}</p>

    <!-- The steps are a real sequence: where → what → storage/config → review. -->
    <ol class="steps" aria-label="steps">
      <li
        v-for="(name, i) in STEPS"
        :key="name"
        class="step"
        :class="{ active: step === name, done: i < stepIndex }"
      >
        <button type="button" class="step-btn" :disabled="i >= stepIndex" @click="goTo(name)">
          <span class="step-n bf-metric">{{ i + 1 }}</span>
          {{ t(`scaffold.steps.${name}`) }}
        </button>
      </li>
    </ol>

    <BfCard :key="step" class="pane bf-rise-in">
      <!-- ── 1 · destination ── -->
      <template v-if="step === 'destination'">
        <div class="kind-row" role="radiogroup">
          <button
            type="button"
            class="kind"
            :class="{ active: form.kind === 'k8s' }"
            role="radio"
            :aria-checked="form.kind === 'k8s'"
            @click="form.kind = 'k8s'"
          >
            <span class="kind-name">Kubernetes</span>
            <span class="kind-hint">{{ t('scaffold.kind.k8s') }}</span>
          </button>
          <button
            type="button"
            class="kind"
            :class="{ active: form.kind === 'docker' }"
            role="radio"
            :aria-checked="form.kind === 'docker'"
            @click="form.kind = 'docker'"
          >
            <span class="kind-name">Docker</span>
            <span class="kind-hint">{{ t('scaffold.kind.docker') }}</span>
          </button>
        </div>

        <div v-if="form.kind === 'k8s'" class="grid">
          <label class="lbl">
            <span>{{ t('scaffold.cluster') }}</span>
            <select v-model="form.clusterId" class="field">
              <option :value="null" disabled>—</option>
              <option v-for="c in clusters" :key="c.id" :value="c.id">{{ c.name }}</option>
            </select>
          </label>
          <label class="lbl">
            <span>{{ t('scaffold.namespace') }}</span>
            <input v-model="form.namespace" class="field bf-metric" list="ns-list" spellcheck="false" />
            <datalist id="ns-list">
              <option v-for="ns in namespaces" :key="ns" :value="ns" />
            </datalist>
          </label>
        </div>
        <div v-else class="grid">
          <label class="lbl">
            <span>{{ t('scaffold.node') }}</span>
            <select v-model="form.nodeUuid" class="field">
              <option :value="null" disabled>—</option>
              <option v-for="n in dockerNodes" :key="n.uuid" :value="n.uuid">{{ n.name }}</option>
            </select>
            <span v-if="dockerNodes.length === 0" class="help">{{ t('scaffold.noDockerNodes') }}</span>
          </label>
          <label class="lbl">
            <span>{{ t('scaffold.projectDir') }}</span>
            <input
              v-model="form.projectDir"
              class="field bf-metric"
              list="dir-list"
              placeholder="docker/name"
              spellcheck="false"
              @input="projectTouched = true"
            />
            <datalist id="dir-list">
              <option v-for="dir in projectDirs" :key="dir" :value="dir" />
            </datalist>
            <span class="help">{{ t('scaffold.projectDirHint') }}</span>
          </label>
          <label class="lbl">
            <span>{{ t('scaffold.composeFile') }}</span>
            <input v-model="form.composeFile" class="field bf-metric" spellcheck="false" />
          </label>
        </div>
      </template>

      <!-- ── 2 · service ── -->
      <template v-else-if="step === 'service'">
        <div class="grid">
          <label class="lbl">
            <span>{{ t('scaffold.name') }}</span>
            <input
              v-model="form.name"
              class="field bf-metric"
              :class="{ bad: nameError }"
              placeholder="paperless"
              spellcheck="false"
              autofocus
            />
            <span v-if="nameError" class="err">{{ t(`scaffold.err.name.${nameError}`) }}</span>
          </label>
          <label class="lbl wide">
            <span>{{ t('scaffold.image') }}</span>
            <input
              v-model="form.image"
              class="field bf-metric"
              list="tag-list"
              placeholder="ghcr.io/owner/app:1.2.3"
              spellcheck="false"
            />
            <datalist id="tag-list">
              <option v-for="ref in tagSuggestions" :key="ref" :value="ref" />
            </datalist>
            <span v-if="form.image && !form.image.includes(':')" class="help warn">
              {{ t('scaffold.noTag') }}
            </span>
          </label>
          <label class="lbl">
            <span>{{ t('scaffold.port') }}</span>
            <input v-model="form.port" class="field bf-metric" inputmode="numeric" placeholder="8080" />
          </label>
          <template v-if="form.kind === 'k8s'">
            <label class="lbl">
              <span>{{ t('scaffold.replicas') }}</span>
              <input v-model.number="form.replicas" class="field bf-metric" type="number" min="0" max="20" />
            </label>
            <label class="lbl check">
              <input v-model="form.ingress" type="checkbox" />
              <span>{{ t('scaffold.ingress') }}</span>
            </label>
            <label v-if="form.ingress" class="lbl wide">
              <span>{{ t('scaffold.host') }}</span>
              <input
                v-model="form.host"
                class="field bf-metric"
                :placeholder="domain ? `${form.name || 'name'}.${domain}` : 'app.example.net'"
                spellcheck="false"
                @input="hostTouched = true"
              />
              <span v-if="!domain" class="help">{{ t('scaffold.noDomain') }}</span>
            </label>
            <div class="lbl wide">
              <span>{{ t('scaffold.resources') }}</span>
              <div class="sizes" role="radiogroup">
                <button
                  v-for="size in RESOURCE_SIZES"
                  :key="size"
                  type="button"
                  class="size"
                  :class="{ active: form.resources === size }"
                  role="radio"
                  :aria-checked="form.resources === size"
                  @click="form.resources = size"
                >
                  <span class="size-k">{{ size }}</span>
                  <span class="size-v bf-metric">{{ RESOURCE_TEXT[size] }}</span>
                </button>
              </div>
            </div>
          </template>
          <label v-else class="lbl">
            <span>{{ t('scaffold.restart') }}</span>
            <select v-model="form.restart" class="field">
              <option value="unless-stopped">unless-stopped</option>
              <option value="always">always</option>
              <option value="on-failure">on-failure</option>
              <option value="no">no</option>
            </select>
          </label>
        </div>

        <h3 class="sub">{{ t('scaffold.metaTitle') }}</h3>
        <div class="grid">
          <label class="lbl">
            <span>{{ t('service.group') }}</span>
            <input v-model="form.group" class="field" list="group-list" />
            <datalist id="group-list">
              <option v-for="g in groups" :key="g" :value="g" />
            </datalist>
          </label>
          <label class="lbl">
            <span>{{ t('service.icon') }}</span>
            <input v-model="form.icon" class="field bf-metric" spellcheck="false" />
          </label>
          <label class="lbl check">
            <input v-model="form.hide" type="checkbox" />
            <span>{{ t('service.hide') }}</span>
          </label>
        </div>
      </template>

      <!-- ── 3 · storage & config ── -->
      <template v-else-if="step === 'storage'">
        <h3 class="sub first">{{ t('scaffold.volumes') }}</h3>
        <div v-for="(v, i) in form.volumes" :key="i" class="row">
          <input
            v-if="form.kind === 'k8s'"
            v-model="v.name"
            class="field bf-metric narrow"
            :placeholder="t('scaffold.volumeName')"
            spellcheck="false"
          />
          <input
            v-model="v.mount"
            class="field bf-metric"
            :placeholder="t('scaffold.volumeMount')"
            spellcheck="false"
          />
          <input
            v-model="v.path"
            class="field bf-metric"
            :placeholder="volumePlaceholder(i)"
            spellcheck="false"
          />
          <button type="button" class="x" :aria-label="t('scaffold.remove')" @click="form.volumes.splice(i, 1)">
            <BfIcon :path="mdiClose" :size="13" />
          </button>
        </div>
        <AuButton variant="secondary" size="sm" type="button" @click="addVolume">
          <BfIcon :path="mdiPlus" :size="13" />
          {{ t('scaffold.addVolume') }}
        </AuButton>

        <h3 class="sub">{{ t('scaffold.env') }}</h3>
        <div v-for="(row, i) in form.env" :key="i" class="row">
          <input v-model="row.key" class="field bf-metric" :placeholder="t('scaffold.key')" spellcheck="false" />
          <input v-model="row.value" class="field bf-metric" :placeholder="t('scaffold.value')" spellcheck="false" />
          <button type="button" class="x" :aria-label="t('scaffold.remove')" @click="form.env.splice(i, 1)">
            <BfIcon :path="mdiClose" :size="13" />
          </button>
        </div>
        <AuButton variant="secondary" size="sm" type="button" @click="addRow(form.env)">
          <BfIcon :path="mdiPlus" :size="13" />
          {{ t('scaffold.addRow') }}
        </AuButton>

        <template v-if="form.kind === 'k8s'">
          <h3 class="sub">{{ t('scaffold.secrets') }}</h3>
          <p class="help">{{ t('scaffold.secretsHint') }}</p>
          <div v-for="(row, i) in form.secrets" :key="i" class="row">
            <input v-model="row.key" class="field bf-metric" :placeholder="t('scaffold.key')" spellcheck="false" />
            <input
              v-model="row.value"
              class="field bf-metric"
              type="password"
              autocomplete="new-password"
              :placeholder="t('scaffold.value')"
            />
            <button type="button" class="x" :aria-label="t('scaffold.remove')" @click="form.secrets.splice(i, 1)">
              <BfIcon :path="mdiClose" :size="13" />
            </button>
          </div>
          <AuButton variant="secondary" size="sm" type="button" @click="addRow(form.secrets)">
            <BfIcon :path="mdiPlus" :size="13" />
            {{ t('scaffold.addRow') }}
          </AuButton>
        </template>
      </template>

      <!-- ── 4 · review ── -->
      <template v-else>
        <p v-if="previewState === 'loading'" class="muted">{{ t('scaffold.previewing') }}</p>
        <p v-else-if="previewState === 'off'" class="muted">{{ t('scaffold.previewOff') }}</p>
        <p v-else-if="previewState === 'error'" class="err">{{ previewError }}</p>
        <template v-else-if="preview">
          <p v-for="w in preview.warnings" :key="w" class="warning">{{ w }}</p>
          <div class="file-tabs" role="tablist">
            <button
              v-for="path in files"
              :key="path"
              type="button"
              class="file-tab bf-metric"
              :class="{ active: activeFile === path }"
              role="tab"
              :aria-selected="activeFile === path"
              @click="activeFile = path"
            >
              {{ path.split('/').pop() }}
            </button>
          </div>
          <header class="file-head">
            <span class="file-path bf-metric">{{ activeFile }}</span>
            <BfChip mono>{{ t('scaffold.lines', { n: lineCount(preview.files[activeFile] ?? '') }) }}</BfChip>
          </header>
          <pre class="code bf-metric"><code>{{ preview.files[activeFile] }}</code></pre>
        </template>
      </template>

      <ul v-if="stepErrors.length > 0 && step !== 'review'" class="errors">
        <li v-for="code in stepErrors" :key="code">{{ errorText(code) }}</li>
      </ul>

      <footer class="nav">
        <AuButton variant="secondary" v-if="stepIndex > 0" size="sm" type="button" @click="back">{{ t('scaffold.back') }}</AuButton>
        <span class="spacer" />
        <AuButton
          v-if="step !== 'review'"
          size="sm"
          variant="primary"
          type="button"
          :disabled="stepErrors.length > 0"
          @click="next"
        >
          {{ step === 'storage' ? t('scaffold.preview') : t('scaffold.next') }}
        </AuButton>
        <template v-else>
          <AuButton variant="secondary" v-if="previewState === 'error'" size="sm" type="button" @click="loadPreview">
            {{ t('scaffold.retry') }}
          </AuButton>
          <AuButton
            size="sm"
            variant="primary"
            type="button"
            :disabled="previewState !== 'ok' || creating || errors.length > 0"
            @click="create"
          >
            <BfIcon :path="mdiSourceCommit" :size="13" />
            {{ t('scaffold.create') }}
          </AuButton>
        </template>
      </footer>
    </BfCard>
  </section>
</template>

<style scoped>
.wizard {
  display: flex;
  flex-direction: column;
  gap: 1rem;
  max-width: 64rem;
}
.back {
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  width: fit-content;
  margin-top: 0.5rem;
  font-size: 0.8rem;
  color: var(--bf-ink-muted);
  text-decoration: none;
  transition: color var(--bf-dur-150);
}
.back:hover {
  color: var(--bf-ink);
}
.hero {
  display: flex;
  flex-direction: column;
  gap: 0.25rem;
}
.title {
  margin: 0;
  font-size: 1.5rem;
  font-weight: 700;
  letter-spacing: -0.01em;
  color: var(--bf-ink-strong);
}
.lede {
  margin: 0;
  font-size: 0.85rem;
  color: var(--bf-ink-muted);
  max-width: 60ch;
}
.notice {
  margin: 0;
  padding: 0.5rem 0.75rem;
  font-size: 0.8rem;
  color: var(--bf-ink);
  background: var(--bf-status-warn-tint);
  border: 1px solid var(--bf-status-warn);
  border-radius: var(--bf-radius-ctl);
}
/* Step rail: numbers carry information here — the wizard is a sequence. */
.steps {
  display: flex;
  gap: 0.25rem;
  margin: 0;
  padding: 0;
  list-style: none;
  flex-wrap: wrap;
}
.step-btn {
  display: inline-flex;
  align-items: center;
  gap: 0.45rem;
  padding: 0.35rem 0.75rem;
  border: 1px solid transparent;
  border-radius: var(--bf-radius-pill);
  background: transparent;
  color: var(--bf-ink-faint);
  font: inherit;
  font-size: 0.78rem;
  font-weight: 600;
  cursor: default;
}
.step.done .step-btn {
  color: var(--bf-ink-secondary);
  cursor: pointer;
}
.step.done .step-btn:hover {
  border-color: var(--bf-line-hover);
}
.step.active .step-btn {
  color: var(--bf-brand);
  background: var(--bf-brand-tint);
}
.step-n {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 1.3rem;
  height: 1.3rem;
  border-radius: 50%;
  border: 1px solid currentColor;
  font-size: 0.68rem;
}
.pane {
  display: flex;
  flex-direction: column;
  gap: 0.9rem;
}
.kind-row {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 0.6rem;
}
.kind {
  display: flex;
  flex-direction: column;
  gap: 0.2rem;
  padding: 0.7rem 0.9rem;
  border: 1px solid var(--bf-line);
  border-radius: var(--bf-radius-card);
  background: var(--bf-surface-sunken);
  color: var(--bf-ink);
  font: inherit;
  text-align: left;
  cursor: pointer;
  transition:
    border-color var(--bf-dur-150),
    background-color var(--bf-dur-150);
}
.kind:hover {
  border-color: var(--bf-line-hover);
}
.kind.active {
  border-color: var(--bf-brand);
  background: var(--bf-brand-tint);
}
.kind-name {
  font-weight: 650;
  color: var(--bf-ink-strong);
}
.kind-hint {
  font-size: 0.74rem;
  color: var(--bf-ink-muted);
}
.grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(14rem, 1fr));
  gap: 0.7rem 1rem;
  align-items: start;
}
.lbl {
  display: flex;
  flex-direction: column;
  gap: 0.3rem;
  font-size: 0.7rem;
  text-transform: uppercase;
  letter-spacing: 0.1em;
  color: var(--bf-ink-muted);
  min-width: 0;
}
.lbl.wide {
  grid-column: 1 / -1;
}
.lbl.check {
  flex-direction: row;
  align-items: center;
  gap: 0.5rem;
  text-transform: none;
  letter-spacing: 0;
  font-size: 0.82rem;
  color: var(--bf-ink);
  align-self: end;
  padding-bottom: 0.35rem;
}
.field {
  font: inherit;
  font-size: 0.82rem;
  padding: 0.38rem 0.6rem;
  background: var(--bf-surface-sunken);
  border: 1px solid var(--bf-line);
  border-radius: var(--bf-radius-ctl);
  color: var(--bf-ink);
  text-transform: none;
  letter-spacing: 0;
  min-width: 0;
  transition: border-color var(--bf-dur-150);
}
.field:focus {
  border-color: var(--bf-brand);
  outline: none;
}
.field.bad {
  border-color: var(--bf-status-down);
}
.field.narrow {
  max-width: 9rem;
}
.help {
  font-size: 0.72rem;
  text-transform: none;
  letter-spacing: 0;
  color: var(--bf-ink-faint);
}
.help.warn {
  color: var(--bf-status-warn);
}
.err {
  font-size: 0.72rem;
  text-transform: none;
  letter-spacing: 0;
  color: var(--bf-status-down);
}
.sub {
  margin: 0.4rem 0 0;
  font-size: 0.68rem;
  font-weight: 650;
  text-transform: uppercase;
  letter-spacing: 0.12em;
  color: var(--bf-ink-secondary);
}
.sub.first {
  margin-top: 0;
}
.sizes {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 0.5rem;
}
.size {
  display: flex;
  flex-direction: column;
  gap: 0.15rem;
  padding: 0.5rem 0.7rem;
  border: 1px solid var(--bf-line);
  border-radius: var(--bf-radius-ctl);
  background: var(--bf-surface-sunken);
  color: var(--bf-ink);
  font: inherit;
  text-align: left;
  cursor: pointer;
  text-transform: none;
  letter-spacing: 0;
  transition: border-color var(--bf-dur-150);
}
.size.active {
  border-color: var(--bf-brand);
  background: var(--bf-brand-tint);
}
.size-k {
  font-weight: 700;
  color: var(--bf-ink-strong);
}
.size-v {
  font-size: 0.68rem;
  color: var(--bf-ink-muted);
}
.row {
  display: flex;
  gap: 0.4rem;
  align-items: center;
}
.row .field {
  flex: 1;
}
.x {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 26px;
  height: 26px;
  border: 1px solid var(--bf-line);
  border-radius: var(--bf-radius-ctl);
  background: transparent;
  color: var(--bf-ink-muted);
  cursor: pointer;
  transition: color var(--bf-dur-150);
}
.x:hover {
  color: var(--bf-status-down);
}
.muted {
  margin: 0;
  font-size: 0.8rem;
  color: var(--bf-ink-muted);
}
.warning {
  margin: 0;
  padding: 0.4rem 0.6rem;
  font-size: 0.78rem;
  color: var(--bf-status-warn);
  background: var(--bf-status-warn-tint);
  border-radius: var(--bf-radius-ctl);
}
.file-tabs {
  display: flex;
  gap: 0.25rem;
  flex-wrap: wrap;
}
.file-tab {
  padding: 0.3rem 0.6rem;
  border: 1px solid var(--bf-line);
  border-radius: var(--bf-radius-pill);
  background: transparent;
  color: var(--bf-ink-muted);
  font-size: 0.72rem;
  cursor: pointer;
  transition:
    color var(--bf-dur-150),
    border-color var(--bf-dur-150);
}
.file-tab.active {
  color: var(--bf-brand);
  border-color: var(--bf-brand);
  background: var(--bf-brand-tint);
}
.file-head {
  display: flex;
  align-items: center;
  gap: 0.6rem;
}
.file-path {
  font-size: 0.72rem;
  color: var(--bf-ink-secondary);
}
.code {
  margin: 0;
  padding: 0.75rem 0.9rem;
  max-height: 32rem;
  overflow: auto;
  font-size: 0.72rem;
  line-height: 1.5;
  background: var(--bf-surface-sunken);
  border: 1px solid var(--bf-line);
  border-radius: var(--bf-radius-ctl);
  color: var(--bf-ink);
}
.errors {
  margin: 0;
  padding: 0 0 0 1.1rem;
  font-size: 0.74rem;
  color: var(--bf-status-down);
}
.nav {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  padding-top: 0.4rem;
  border-top: 1px solid var(--bf-line);
}
.spacer {
  flex: 1;
}
@media (max-width: 640px) {
  .kind-row,
  .sizes {
    grid-template-columns: 1fr;
  }
}
</style>
