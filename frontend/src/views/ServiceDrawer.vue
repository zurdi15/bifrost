<script setup lang="ts">
import { WEB_TONE } from '@/tokens';
import { AuButton, AuCard, AuChip } from 'audhumla';
import { computed, onMounted, ref, watch, watchEffect } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRoute, useRouter } from 'vue-router';
import {
  ArrowLeft,
  ExternalLink,
  FileText,
  GitCommitHorizontal,
  GitPullRequestArrow,
  Lock,
  Minus,
  Pencil,
  Plus,
  RefreshCw,
  Undo2,
} from '@lucide/vue';

import { ApiError, api } from '@/api/client';
import type {
  ActionInfo,
  GitopsCommit,
  GitopsDiff,
  GitopsHistoryEntry,
  GitopsService,
  InspectDocker,
  InspectInfo,
  InspectK8s,
} from '@/api/types';
import { isK8sInspect } from '@/api/types';
import ConfigEditor from '@/components/ConfigEditor.vue';
import LogPanel from '@/components/LogPanel.vue';
import RemoveService from '@/components/RemoveService.vue';
import PolicySelect from '@/components/PolicySelect.vue';
import ServiceMenu from '@/components/ServiceMenu.vue';
import Terminal from '@/components/Terminal.vue';
import BfIcon from '@/lib/primitives/BfIcon.vue';
import StatusDot from '@/components/StatusDot.vue';
import { useControlStore } from '@/stores/control';
import { useIconStore } from '@/stores/icons';
import { useLiveStore } from '@/stores/live';
import { useUpdatesStore } from '@/stores/updates';
import { diffLines, diffStats, hunks, parseUnified, splitDiff } from '@/utils/diff';
import { formatBytes, formatClock, formatDelta } from '@/utils/format';
import {
  argoHealthTone,
  argoQuiet,
  argoSyncTone,
  formatDrift,
  imageRepo,
  imageTag,
  shortSha,
  withTag,
} from '@/utils/gitops';
import { parseTarget } from '@/utils/targets';

// One service, in depth: facts + live inspect, live logs, and the actions
// that touched it. Reachable from every card (read-only without an
// identity that operates — inspect and logs are the control plane's).
const route = useRoute();
const router = useRouter();
const { t, te } = useI18n();
const live = useLiveStore();
const control = useControlStore();
const icons = useIconStore();
const updates = useUpdatesStore();

const target = computed(() => decodeURIComponent(String(route.params.target ?? '')));
const parsed = computed(() => parseTarget(target.value));

const card = computed(() => {
  const p = parsed.value;
  if (!p) return null;
  if (p.family === 'docker') {
    return (live.containers.get(p.node) ?? []).find((c) => c.name === p.name) ?? null;
  }
  if (p.family === 'k8s') return live.serviceCards.find((c) => c.id === target.value) ?? null;
  return null;
});
const node = computed(() =>
  parsed.value?.family === 'docker' ? (live.nodes.get(parsed.value.node) ?? null) : null,
);
const canAct = computed(() => !!card.value && control.canAct(card.value, node.value));
const isK8s = computed(() => parsed.value?.family === 'k8s');

// ── tabs (in the hash, deep-linkable like the dashboard's) ──
// Version and Config only exist for services with a place in the GitOps
// repo (docs/control-plane.md, F10).
type Tab = 'overview' | 'logs' | 'terminal' | 'version' | 'config' | 'diff' | 'history';
const ALL_TABS: Tab[] = ['overview', 'logs', 'terminal', 'version', 'config', 'diff', 'history'];
const inGit = computed(() => !!card.value?.git);
// A shell needs the control plane and, for docker, the node's docker.control
// capability (docs/control-plane.md, F14).
const hasTerminal = computed(
  () => control.enabled && (isK8s.value || !!node.value?.caps?.includes('docker.control')),
);
const TABS = computed<Tab[]>(() =>
  ALL_TABS.filter((name) => {
    if (name === 'version' || name === 'config') return inGit.value;
    // Live vs Git (F15) only makes sense for a manifest ArgoCD applies.
    if (name === 'diff') return inGit.value && isK8s.value;
    if (name === 'terminal') return hasTerminal.value;
    return true;
  }),
);
const tab = computed<Tab>({
  get: () => {
    const hash = route.hash.replace(/^#/, '').split(':')[0];
    return (ALL_TABS as string[]).includes(hash) && hash !== 'overview' ? (hash as Tab) : 'overview';
  },
  set: (value) => void router.replace({ hash: value === 'overview' ? '' : `#${value}` }),
});

// ── identity ──
const displayName = computed(() => card.value?.meta.name || card.value?.name || '');
watchEffect(() => {
  if (card.value && !card.value.meta.icon) icons.ensure(card.value);
});
const iconSrc = computed(() => {
  const c = card.value;
  if (!c) return null;
  if (c.meta.icon) return /^(https?:\/\/|\/)/.test(c.meta.icon) ? c.meta.icon : null;
  return icons.iconFor(c);
});
const iconEmoji = computed(() =>
  card.value?.meta.icon && !/^(https?:\/\/|\/)/.test(card.value.meta.icon)
    ? card.value.meta.icon
    : null,
);

const status = computed(() => {
  const c = card.value;
  if (!c) return 'unknown';
  if (c.stale) return 'unknown';
  if (c.health === 'unhealthy') return 'degraded';
  switch (c.state) {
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
const stateLabel = computed(() => {
  const c = card.value;
  if (!c) return '';
  if (c.stale) return c.stale_reason ? t('service.staleReason', { reason: c.stale_reason }) : t('service.stale');
  return c.health === 'unhealthy' ? 'unhealthy' : (c.state ?? 'unknown');
});

function dateTime(ts: number): string {
  return new Date(ts * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });
}

interface Fact {
  key: string;
  value: string;
  mono?: boolean;
}
const facts = computed<Fact[]>(() => {
  const c = card.value;
  if (!c) return [];
  const out: Fact[] = [];
  if (c.image) out.push({ key: 'image', value: c.image, mono: true });
  out.push({ key: 'state', value: c.state ?? 'unknown' });
  if (c.health) out.push({ key: 'health', value: c.health });
  if (c.reason) out.push({ key: 'reason', value: c.reason, mono: true });
  if (c.ports.length > 0) out.push({ key: 'ports', value: c.ports.join('  '), mono: true });
  out.push({ key: isK8s.value ? 'cluster' : 'node', value: c.node_name });
  if (c.started_at) out.push({ key: 'started', value: dateTime(c.started_at), mono: true });
  const usage: string[] = [];
  if (c.cpu_pct !== null && c.cpu_pct !== undefined) usage.push(`cpu ${c.cpu_pct.toFixed(1)}%`);
  else if (c.cpu_millis !== null && c.cpu_millis !== undefined) usage.push(`cpu ${c.cpu_millis}m`);
  if (c.mem_bytes !== null && c.mem_bytes !== undefined) usage.push(`mem ${formatBytes(c.mem_bytes, 0)}`);
  if (usage.length > 0) out.push({ key: 'usage', value: usage.join(' · '), mono: true });
  if (c.update) out.push({ key: 'update', value: c.update, mono: true });
  if (!isK8s.value) out.push({ key: 'id', value: c.id.slice(0, 12), mono: true });
  return out;
});

// ── inspect (operator-gated) ──
type InspectState = 'idle' | 'off' | 'locked' | 'loading' | 'ok' | 'error';
const inspect = ref<InspectInfo | null>(null);
const inspectState = ref<InspectState>('idle');
const inspectError = ref('');
const dockerInspect = computed<InspectDocker | null>(() =>
  inspect.value && !isK8sInspect(inspect.value) ? inspect.value : null,
);
const k8sInspect = computed<InspectK8s | null>(() =>
  inspect.value && isK8sInspect(inspect.value) ? inspect.value : null,
);

async function loadInspect(interactive = false): Promise<void> {
  if (inspectState.value === 'loading') return;
  if (!control.enabled) {
    inspectState.value = 'off';
    return;
  }
  if (!control.unlocked) {
    if (!interactive || !(await control.ensureUnlocked())) {
      inspectState.value = 'locked';
      return;
    }
  }
  inspectState.value = 'loading';
  try {
    inspect.value = await api.inspect(target.value);
    inspectState.value = 'ok';
  } catch (error) {
    inspectError.value = error instanceof Error ? error.message : String(error);
    inspectState.value = 'error';
  }
}

watch(
  [target, () => control.loaded, () => control.unlocked, () => card.value !== null],
  () => {
    inspect.value = null;
    if (control.loaded && card.value) void loadInspect();
  },
  { immediate: true },
);

function containerTone(state: string, ready: boolean): 'up' | 'warn' | 'down' | 'unknown' {
  if (state === 'running') return ready ? 'up' : 'warn';
  if (state === 'waiting') return 'warn';
  if (state === 'terminated') return 'down';
  return 'unknown';
}

// ── history ──
const history = ref<ActionInfo[]>([]);
const historyLoaded = ref(false);
async function loadHistory(): Promise<void> {
  try {
    history.value = await api.listActions({ target: target.value, limit: 50 });
  } catch {
    history.value = [];
  }
  historyLoaded.value = true;
}
const merged = computed(() => {
  const byId = new Map<number, ActionInfo>();
  for (const a of history.value) byId.set(a.id, a);
  for (const a of control.actions.values()) if (a.target === target.value) byId.set(a.id, a);
  return [...byId.values()].sort((a, b) => b.created_at - a.created_at || b.id - a.id);
});
onMounted(loadHistory);
watch(target, loadHistory);
// A finished action has a duration and a log size only the REST row knows.
watch(
  () =>
    control.recent
      .filter((a) => a.target === target.value)
      .map((a) => `${a.id}:${a.status}`)
      .join(','),
  loadHistory,
);

function kindText(kind: string): string {
  const key = `actions.kind.${kind}`;
  return te(key) ? t(key) : kind;
}
function statusTone(s: ActionInfo['status']): 'up' | 'warn' | 'down' | 'unknown' | 'brand' {
  switch (s) {
    case 'succeeded':
      return 'up';
    case 'queued':
      return 'warn';
    case 'running':
      return 'brand';
    case 'failed':
      return 'down';
    default:
      return 'unknown';
  }
}
function duration(a: ActionInfo): string {
  if (!a.started_at || !a.finished_at) return '—';
  const s = Math.max(0, a.finished_at - a.started_at);
  return s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${s % 60}s`;
}

// ── GitOps: what the repo says, the version form, the commits (F10) ──
const gitops = ref<GitopsService | null>(null);
const gitopsError = ref('');
const commits = ref<GitopsCommit[]>([]);
const commitsLoaded = ref(false);

async function loadGitops(): Promise<void> {
  if (!inGit.value) {
    gitops.value = null;
    return;
  }
  try {
    gitops.value = await api.gitopsService(target.value);
    gitopsError.value = '';
  } catch (error) {
    gitopsError.value = error instanceof Error ? error.message : String(error);
  }
}
async function loadCommits(): Promise<void> {
  if (!inGit.value) return;
  try {
    commits.value = await api.gitopsCommits(target.value, 50);
  } catch {
    commits.value = [];
  }
  commitsLoaded.value = true;
}
watch([target, inGit], () => void Promise.all([loadGitops(), loadCommits()]), { immediate: true });
// A commit landed (this browser's or another's), or the repo was fetched:
// the file, the drift and the list may all have moved.
watch(() => live.gitopsVersion, () => void Promise.all([loadGitops(), loadCommits()]));
// A deploy on this target finished: refresh what it changed.
watch(
  () =>
    control.recent
      .filter((a) => a.target === target.value && a.status !== 'queued' && a.status !== 'running')
      .map((a) => a.id)
      .join(','),
  () => void Promise.all([loadGitops(), loadCommits()]),
);

// The version form: one row per image the repo declares (romm + mariadb…).
// Candidates come from the registry (F11), plus whatever the card knows.
const updateRow = computed(() => updates.rowFor(target.value));
onMounted(() => {
  if (!updates.loaded) void updates.load();
});
const drafts = ref<Record<string, string>>({});
function draftKey(file: string, line: number): string {
  return `${file}:${line}`;
}
function draftFor(file: string, line: number, image: string): string {
  const key = draftKey(file, line);
  return drafts.value[key] ?? imageTag(image);
}
function setDraft(file: string, line: number, value: string): void {
  drafts.value = { ...drafts.value, [draftKey(file, line)]: value };
}
watch(gitops, () => (drafts.value = {}));
function candidates(image: string): string[] {
  const current = imageTag(image);
  const out = new Set<string>();
  const row = updateRow.value;
  if (row && imageRepo(row.image) === imageRepo(image)) {
    for (const tag of [row.candidates.patch, row.candidates.minor, row.candidates.major]) {
      if (tag && tag !== current) out.add(tag);
    }
  }
  if (card.value?.update && card.value.update !== current) out.add(card.value.update);
  if (card.value?.drift?.running) {
    const running = imageTag(card.value.drift.running);
    if (running !== current) out.add(running);
  }
  return [...out];
}
const versionBusy = computed(() => control.isBusy(target.value));

async function setVersion(file: string, line: number, image: string, container: string | null): Promise<void> {
  const tag = draftFor(file, line, image).trim();
  if (!tag || tag === imageTag(image)) return;
  const next = withTag(image, tag);
  await control.run(
    'gitops.image.set',
    target.value,
    t('drawer.version.updateLabel', { name: displayName.value, tag }),
    { image: next, container: container ?? undefined },
  );
}
async function adopt(): Promise<void> {
  const running = card.value?.drift?.running ?? card.value?.image;
  if (!running) return;
  await control.run(
    'gitops.image.set',
    target.value,
    t('drawer.version.adoptLabel', { name: displayName.value }),
    { image: running, deploy: false },
  );
}
const reverting = ref<string | null>(null);
async function revert(commit: GitopsCommit): Promise<void> {
  if (reverting.value !== commit.sha) {
    reverting.value = commit.sha;
    return;
  }
  reverting.value = null;
  await control.run(
    'gitops.revert',
    target.value,
    t('drawer.version.revertLabel', { sha: shortSha(commit.sha) }),
    { commit: commit.sha },
  );
}
async function argoAction(kind: 'argo.refresh' | 'argo.sync', hard = false): Promise<void> {
  const name = card.value?.argo?.name ?? displayName.value;
  await control.run(kind, target.value, `${t(`actions.kind.${kind}`)} ${name}`, hard ? { hard } : {});
}
const argoSyncConfirm = ref(false);

// ── replicas (F12): a commit, then Argo — 0 pauses the service ──
const scalable = computed(
  () =>
    isK8s.value &&
    inGit.value &&
    (parsed.value?.family === 'k8s' && ['deployment', 'statefulset'].includes(parsed.value.kind)),
);
const currentReplicas = computed(() => card.value?.replicas ?? null);
const replicasDraft = ref<number | null>(null);
watch(currentReplicas, () => (replicasDraft.value = null));
const replicasValue = computed(() => replicasDraft.value ?? currentReplicas.value ?? 1);
const replicasChanged = computed(
  () => replicasDraft.value !== null && replicasDraft.value !== currentReplicas.value,
);
function bumpReplicas(delta: number): void {
  replicasDraft.value = Math.max(0, Math.min(20, replicasValue.value + delta));
}
const scaleConfirm = ref(false);
async function scale(): Promise<void> {
  if (!replicasChanged.value) return;
  scaleConfirm.value = false;
  const n = replicasValue.value;
  await control.run(
    'k8s.scale',
    target.value,
    t('drawer.replicas.label', { name: displayName.value, n }),
    { replicas: n },
  );
}

// ── Config: the files of the app in the repo, read-only, with history ──
const configFile = ref<string | null>(null);
const configText = ref('');
const configState = ref<'idle' | 'locked' | 'loading' | 'ok' | 'error'>('idle');
const configError = ref('');
const configHistory = ref<GitopsHistoryEntry[]>([]);
const configLines = computed(() => (configText.value ? configText.value.replace(/\n$/, '').split('\n') : []));
// The image line the version tab points at, highlighted in the viewer.
const highlightedLine = computed(() => {
  const g = card.value?.git;
  return g && configFile.value === g.file ? g.line : null;
});

async function openFile(path: string, interactive = false): Promise<void> {
  configFile.value = path;
  configText.value = '';
  configHistory.value = [];
  if (!control.unlocked) {
    if (!interactive || !(await control.ensureUnlocked())) {
      configState.value = 'locked';
      return;
    }
  }
  configState.value = 'loading';
  try {
    const [text, history] = await Promise.all([api.gitopsFile(path), api.gitopsHistory(path, 20)]);
    if (configFile.value !== path) return;
    configText.value = text;
    configHistory.value = history;
    configState.value = 'ok';
  } catch (error) {
    configError.value = error instanceof Error ? error.message : String(error);
    configState.value = 'error';
  }
}
// Deep link from the version tab: #config:<file>. Otherwise open the
// manifest the version tab points at.
watch(
  [tab, gitops],
  () => {
    if (tab.value !== 'config') return;
    const wanted = route.hash.includes(':')
      ? decodeURIComponent(route.hash.slice(route.hash.indexOf(':') + 1))
      : (configFile.value ?? card.value?.git?.file ?? gitops.value?.files[0]?.path ?? null);
    if (wanted && wanted !== configFile.value) void openFile(wanted);
    else if (wanted && configState.value === 'idle') void openFile(wanted);
  },
  { immediate: true },
);
function goConfig(file: string): void {
  void router.replace({ hash: `#config:${encodeURIComponent(file)}` });
}
function ago(ts: number): string {
  return t('drawer.version.ago', { t: formatDelta(Math.floor(Date.now() / 1000) - ts) });
}

// ── file editor (F14): edit in place, preview the diff, commit ──
// The commit is an action (gitops.file.set): the hub follows it with the
// owner's deploy. `base_sha` is the file's last commit when it was loaded, so
// a change that landed in between is refused (409) instead of overwritten.
const editing = ref(false);
const draft = ref('');
const commitMessage = ref('');
const showDiff = ref(false);
const stale = ref(false);
const gutter = ref<HTMLDivElement | null>(null);
const baseSha = computed(() => configHistory.value[0]?.sha);
const draftLines = computed(() => Math.max(1, draft.value.split('\n').length));
const editDiff = computed(() => diffLines(configText.value, draft.value));
const editHunks = computed(() => hunks(editDiff.value));
const editStats = computed(() => diffStats(editDiff.value));
const dirty = computed(() => editing.value && draft.value !== configText.value);
const editBusy = computed(() => control.isBusy(target.value));

class StaleFileError extends Error {}

function startEdit(): void {
  if (configState.value !== 'ok' || !configFile.value) return;
  draft.value = configText.value;
  commitMessage.value = '';
  showDiff.value = false;
  stale.value = false;
  editing.value = true;
}
function cancelEdit(): void {
  editing.value = false;
  showDiff.value = false;
  draft.value = '';
}
function syncGutter(event: Event): void {
  if (gutter.value) gutter.value.scrollTop = (event.target as HTMLTextAreaElement).scrollTop;
}
async function reloadFile(): Promise<void> {
  if (!configFile.value) return;
  const keep = draft.value;
  await openFile(configFile.value, true);
  draft.value = keep;
  stale.value = false;
}
async function commitFile(): Promise<void> {
  const path = configFile.value;
  if (!path || !dirty.value || editBusy.value) return;
  const body = {
    path,
    content: draft.value,
    message: commitMessage.value.trim() || undefined,
    base_sha: baseSha.value,
  };
  try {
    const action = await control.submit(async () => {
      try {
        return await api.putGitopsFile(body);
      } catch (error) {
        if (error instanceof ApiError && error.status === 409) throw new StaleFileError();
        throw error;
      }
    }, t('drawer.config.editLabel', { path }));
    if (action) cancelEdit();
  } catch (error) {
    if (error instanceof StaleFileError) stale.value = true;
    else throw error;
  }
}
// The commit landed: the viewer shows the new content once the action ends.
watch(
  () =>
    control.recent
      .filter((a) => a.target === target.value && a.status !== 'queued' && a.status !== 'running')
      .map((a) => a.id)
      .join(','),
  () => {
    if (configFile.value && tab.value === 'config' && !editing.value) void openFile(configFile.value);
  },
);
watch(configFile, cancelEdit);

// ── Live vs Git (F15): the object the API server holds, neat'ed, against
//    the manifest in the repo. Open endpoint; the raw live YAML is not. ──
const diffInfo = ref<GitopsDiff | null>(null);
const diffState = ref<'idle' | 'loading' | 'ok' | 'error'>('idle');
const diffError = ref('');
const diffMode = ref<'split' | 'unified'>('split');
const diffHunks = computed(() => (diffInfo.value ? parseUnified(diffInfo.value.diff) : []));
const splitHunks = computed(() => diffHunks.value.map((h) => ({ hunk: h, rows: splitDiff(h.lines) })));

async function loadDiff(): Promise<void> {
  if (tab.value !== 'diff' || !inGit.value || !isK8s.value) return;
  diffState.value = 'loading';
  try {
    diffInfo.value = await api.gitopsDiff(target.value);
    diffState.value = 'ok';
  } catch (error) {
    diffError.value = error instanceof Error ? error.message : String(error);
    diffState.value = 'error';
  }
}
watch([tab, target], () => void loadDiff(), { immediate: true });
// The hub's drift sweep moved, or the inventory synced: the live side may
// have changed.
watch(() => live.k8sVersion, () => void loadDiff());
watch(() => live.gitopsVersion, () => void loadDiff());

const liveYaml = ref<string | null>(null);
const liveState = ref<'idle' | 'off' | 'locked' | 'loading' | 'ok' | 'error'>('idle');
const liveError = ref('');
async function loadLiveYaml(): Promise<void> {
  if (!control.enabled) {
    liveState.value = 'off';
    return;
  }
  if (!control.unlocked && !(await control.ensureUnlocked())) {
    liveState.value = 'locked';
    return;
  }
  liveState.value = 'loading';
  try {
    liveYaml.value = (await api.k8sYaml(target.value)).yaml;
    liveState.value = 'ok';
  } catch (error) {
    liveError.value = error instanceof Error ? error.message : String(error);
    liveState.value = 'error';
  }
}
watch(target, () => {
  liveYaml.value = null;
  liveState.value = 'idle';
});
const liveLines = computed(() =>
  liveYaml.value ? liveYaml.value.replace(/\n$/, '').split('\n') : [],
);
</script>

<template>
  <section class="drawer">
    <RouterLink to="/" class="back">
      <BfIcon :icon="ArrowLeft" :size="15" />
      {{ t('drawer.back') }}
    </RouterLink>

    <template v-if="card">
      <header class="hero">
        <span class="icon">
          <img v-if="iconSrc" :src="iconSrc" alt="" loading="lazy" />
          <template v-else-if="iconEmoji">{{ iconEmoji }}</template>
          <StatusDot v-else :status="status" size="lg" />
        </span>
        <div class="id">
          <h1 class="name">
            {{ displayName }}
            <a
              v-if="card.meta.url"
              :href="card.meta.url"
              target="_blank"
              rel="noreferrer"
              class="ext"
              :aria-label="card.meta.url"
            >
              <BfIcon :icon="ExternalLink" :size="14" />
            </a>
          </h1>
          <p class="sub bf-metric">
            <span v-if="card.image">{{ card.image }} · </span>{{ card.node_name }}
          </p>
        </div>
        <span class="chips">
          <AuChip size="sm" :tone="WEB_TONE[tone]">
            <StatusDot :status="status" size="sm" />
            {{ stateLabel }}
          </AuChip>
          <AuChip size="sm" class="bf-metric" v-if="card.reason" tone="warning">{{ card.reason }}</AuChip>
          <AuChip size="sm" class="bf-metric" v-if="card.update" tone="warning">↑ {{ card.update }}</AuChip>
          <AuChip size="sm" class="bf-metric" v-if="card.drift" tone="warning">{{ formatDrift(card.drift) }}</AuChip>
          <AuChip size="sm"
            v-if="card.drifted && argoQuiet(card.argo)"
            tone="warning"
           
            class="bf-tip-bl bf-metric"
            :data-bf-tip="t('service.driftedTip')"
          >
            {{ t('service.drifted') }}
          </AuChip>
          <template v-if="card.argo">
            <AuChip size="sm" class="bf-metric" :tone="WEB_TONE[argoSyncTone(card.argo.sync)]">{{ card.argo.sync ?? '?' }}</AuChip>
            <AuChip size="sm" class="bf-metric" :tone="WEB_TONE[argoHealthTone(card.argo.health)]">{{ card.argo.health ?? '?' }}</AuChip>
          </template>
        </span>
        <ServiceMenu v-if="canAct" :card="card" placement="down" no-details class="menu" />
      </header>

      <nav class="tabs" :aria-label="t('drawer.tabs.overview')">
        <button
          v-for="name in TABS"
          :key="name"
          type="button"
          class="tab"
          :class="{ active: tab === name }"
          @click="tab = name"
        >
          {{ t(`drawer.tabs.${name}`) }}
        </button>
      </nav>

      <div :key="tab" class="panel bf-rise-in">
        <!-- ── overview ── -->
        <div v-if="tab === 'overview'" class="cols">
          <AuCard class="facts">
            <dl class="dl">
              <template v-for="fact in facts" :key="fact.key">
                <dt>{{ t(`drawer.facts.${fact.key}`) }}</dt>
                <dd :class="{ 'bf-metric': fact.mono }">{{ fact.value }}</dd>
              </template>
            </dl>
          </AuCard>

          <AuCard class="inspect">
            <h3 class="card-title">{{ t('drawer.inspect.title') }}</h3>
            <p v-if="inspectState === 'off'" class="muted">{{ t('control.offHint') }}</p>
            <p v-else-if="inspectState === 'locked'" class="muted locked">
              <BfIcon :icon="Lock" :size="14" />
              {{ t('control.locked') }}
              <AuButton size="sm" variant="primary" type="button" @click="loadInspect(true)">
                {{ t('drawer.inspect.load') }}
              </AuButton>
            </p>
            <p v-else-if="inspectState === 'loading'" class="muted">{{ t('drawer.inspect.loading') }}</p>
            <p v-else-if="inspectState === 'error'" class="error">
              {{ t('drawer.inspect.failed', { error: inspectError }) }}
            </p>

            <template v-else-if="dockerInspect">
              <dl class="dl">
                <dt>{{ t('drawer.inspect.imageId') }}</dt>
                <dd class="bf-metric">{{ dockerInspect.image_id.replace('sha256:', '').slice(0, 12) }}</dd>
                <dt>{{ t('drawer.inspect.created') }}</dt>
                <dd class="bf-metric">{{ dockerInspect.created ?? '—' }}</dd>
                <dt>{{ t('drawer.inspect.network') }}</dt>
                <dd class="bf-metric">{{ dockerInspect.network_mode || '—' }}</dd>
                <dt>{{ t('drawer.inspect.restartPolicy') }}</dt>
                <dd class="bf-metric">{{ dockerInspect.restart_policy || '—' }}</dd>
                <dt>{{ t('drawer.inspect.user') }}</dt>
                <dd class="bf-metric">{{ dockerInspect.user || '—' }}</dd>
                <dt>{{ t('drawer.inspect.entrypoint') }}</dt>
                <dd class="bf-metric">{{ dockerInspect.entrypoint.join(' ') || '—' }}</dd>
                <dt>{{ t('drawer.inspect.cmd') }}</dt>
                <dd class="bf-metric">{{ dockerInspect.cmd.join(' ') || '—' }}</dd>
              </dl>

              <h4 class="sub-title">{{ t('drawer.inspect.env') }}</h4>
              <ul class="kv bf-metric">
                <li v-for="e in dockerInspect.env" :key="e.name" class="kv-row">
                  <span class="k">{{ e.name }}</span>
                  <span
                    class="v"
                    :class="{ masked: e.masked }"
                    :data-bf-tip="e.masked ? t('drawer.inspect.masked') : undefined"
                  >
                    <BfIcon v-if="e.masked" :icon="Lock" :size="11" />
                    {{ e.value }}
                  </span>
                </li>
              </ul>

              <h4 class="sub-title">{{ t('drawer.inspect.mounts') }}</h4>
              <ul class="kv bf-metric">
                <li v-for="m in dockerInspect.mounts" :key="m.destination" class="kv-row">
                  <span class="k">{{ m.source }}</span>
                  <span class="v">→ {{ m.destination }} <span class="mode">{{ m.mode }}</span></span>
                </li>
              </ul>

              <details class="labels">
                <summary class="sub-title">{{ t('drawer.inspect.labels') }}</summary>
                <ul class="kv bf-metric">
                  <li v-for="(value, key) in dockerInspect.labels" :key="key" class="kv-row">
                    <span class="k">{{ key }}</span>
                    <span class="v">{{ value }}</span>
                  </li>
                </ul>
              </details>
            </template>

            <template v-else-if="k8sInspect">
              <h4 class="sub-title">{{ t('drawer.inspect.pods') }}</h4>
              <p v-if="k8sInspect.pods.length === 0" class="muted">{{ t('drawer.inspect.noPods') }}</p>
              <ul class="pods">
                <li v-for="pod in k8sInspect.pods" :key="pod.name" class="pod">
                  <div class="pod-row">
                    <span class="pod-name bf-metric">{{ pod.name }}</span>
                    <AuChip size="sm" class="bf-metric" :tone="WEB_TONE[pod.ready ? 'up' : 'warn']">{{ pod.phase }}</AuChip>
                    <span class="pod-meta bf-metric">
                      <template v-if="pod.node_name">{{ pod.node_name }} · </template>
                      {{ t('drawer.inspect.restarts', { n: pod.restarts }) }}
                    </span>
                  </div>
                  <ul class="containers">
                    <li v-for="c in pod.containers" :key="c.name" class="ctr">
                      <AuChip size="sm" class="bf-metric" :tone="WEB_TONE[containerTone(c.state, c.ready)]">{{ c.state }}</AuChip>
                      <span class="ctr-name bf-metric">{{ c.name }}</span>
                      <span v-if="c.reason" class="ctr-reason bf-metric">{{ c.reason }}</span>
                      <span v-if="c.exit_code !== null && c.exit_code !== undefined" class="ctr-meta bf-metric">
                        {{ t('drawer.inspect.exit', { code: c.exit_code }) }}
                      </span>
                      <span class="ctr-meta bf-metric">{{ t('drawer.inspect.restarts', { n: c.restarts }) }}</span>
                      <span v-if="c.message" class="ctr-msg">{{ c.message }}</span>
                    </li>
                  </ul>
                </li>
              </ul>

              <h4 class="sub-title">{{ t('drawer.inspect.events') }}</h4>
              <p v-if="k8sInspect.events.length === 0" class="muted">{{ t('drawer.inspect.noEvents') }}</p>
              <ul v-else class="events">
                <li v-for="(e, i) in k8sInspect.events" :key="i" class="event">
                  <span class="ev-time bf-metric">{{ formatClock(e.ts) }}</span>
                  <AuChip size="sm" class="bf-metric" :tone="WEB_TONE[e.type === 'Warning' ? 'warn' : 'neutral']">{{ e.reason }}</AuChip>
                  <span class="ev-msg">{{ e.message }}</span>
                  <span class="ev-obj bf-metric">{{ e.object }}</span>
                </li>
              </ul>
            </template>
          </AuCard>

          <RemoveService
            v-if="inGit && canAct && (card.source === 'docker' || card.source === 'k8s')"
            class="remove-zone"
            :target="target"
            :name="card.name"
            :source="card.source"
          />
        </div>

        <!-- ── logs ── -->
        <LogPanel v-else-if="tab === 'logs'" :target="target" :pods="k8sInspect?.pods" />

        <!-- ── terminal ── -->
        <Terminal v-else-if="tab === 'terminal'" :target="target" :pods="k8sInspect?.pods" />

        <!-- ── version (GitOps) ── -->
        <div v-else-if="tab === 'version'" class="cols">
          <div class="stack">
            <AuCard class="version">
              <h3 class="card-title">{{ t('drawer.version.title') }}</h3>
              <p v-if="gitopsError" class="error">{{ gitopsError }}</p>
              <p v-else-if="!gitops" class="muted">{{ t('drawer.inspect.loading') }}</p>
              <template v-else>
                <p v-if="gitops.images.length === 0" class="muted">{{ t('drawer.version.noImages') }}</p>
                <form
                  v-for="img in gitops.images"
                  :key="draftKey(img.file, img.line)"
                  class="img-row"
                  @submit.prevent="setVersion(img.file, img.line, img.image, img.container)"
                >
                  <div class="img-head">
                    <span v-if="img.container" class="img-ctr">{{ img.container }}</span>
                    <span class="img-ref bf-metric">{{ img.image }}</span>
                  </div>
                  <button type="button" class="img-file bf-metric" @click="goConfig(img.file)">
                    <BfIcon :icon="FileText" :size="12" />
                    {{ img.file }}:{{ img.line }}
                  </button>
                  <div class="img-form">
                    <input
                      class="field bf-metric"
                      :value="draftFor(img.file, img.line, img.image)"
                      :list="`tags-${draftKey(img.file, img.line)}`"
                      :placeholder="imageTag(img.image)"
                      spellcheck="false"
                      @input="setDraft(img.file, img.line, ($event.target as HTMLInputElement).value)"
                    />
                    <datalist :id="`tags-${draftKey(img.file, img.line)}`">
                      <option v-for="tag in candidates(img.image)" :key="tag" :value="tag" />
                    </datalist>
                    <AuButton
                      type="submit"
                      size="sm"
                      variant="primary"
                      :disabled="versionBusy || !canAct || draftFor(img.file, img.line, img.image).trim() === imageTag(img.image)"
                    >
                      <BfIcon :icon="GitCommitHorizontal" :size="13" />
                      {{ t('drawer.version.update') }}
                    </AuButton>
                  </div>
                </form>
                <p class="hint">{{ t('drawer.version.pinHint') }}</p>
                <div v-if="updateRow" class="policy-row">
                  <span class="policy-k">{{ t('updates.policy') }}</span>
                  <PolicySelect :subject="target" :policy="updateRow.policy" :disabled="!control.enabled" />
                  <span v-if="updateRow.update" class="policy-hint bf-metric">
                    {{ t('updates.proposes', { tag: updateRow.update, kind: t(`updates.kind.${updateRow.update_kind ?? 'patch'}`) }) }}
                  </span>
                  <RouterLink to="/updates" class="policy-link">{{ t('updates.title') }}</RouterLink>
                </div>
                <div v-if="card.drift" class="drift">
                  <span class="drift-text">
                    {{ t('drawer.version.drift', { git: imageTag(card.drift.git), running: imageTag(card.drift.running) }) }}
                  </span>
                  <AuButton variant="secondary" size="sm" type="button" :disabled="versionBusy || !canAct" @click="adopt">
                    {{ t('actions.kind.gitops.adopt') }}
                  </AuButton>
                </div>
              </template>
            </AuCard>

            <AuCard v-if="scalable" class="replicas">
              <h3 class="card-title">{{ t('drawer.replicas.title') }}</h3>
              <div class="stepper">
                <button
                  type="button"
                  class="step-btn"
                  :disabled="!canAct || versionBusy || replicasValue <= 0"
                  :aria-label="t('drawer.replicas.less')"
                  @click="bumpReplicas(-1)"
                >
                  <BfIcon :icon="Minus" :size="14" />
                </button>
                <span class="step-value bf-metric" :class="{ changed: replicasChanged }">{{ replicasValue }}</span>
                <button
                  type="button"
                  class="step-btn"
                  :disabled="!canAct || versionBusy || replicasValue >= 20"
                  :aria-label="t('drawer.replicas.more')"
                  @click="bumpReplicas(1)"
                >
                  <BfIcon :icon="Plus" :size="14" />
                </button>
                <span class="step-hint">
                  <template v-if="currentReplicas !== null">
                    {{ t('drawer.replicas.current', { n: currentReplicas }) }}
                  </template>
                  <AuChip size="sm" class="bf-metric" v-if="replicasValue === 0" tone="neutral">{{ t('drawer.replicas.paused') }}</AuChip>
                </span>
                <span class="spacer" />
                <template v-if="replicasChanged && !scaleConfirm">
                  <AuButton size="sm" variant="primary" type="button" :disabled="versionBusy" @click="scaleConfirm = true">
                    <BfIcon :icon="GitCommitHorizontal" :size="13" />
                    {{ t('drawer.replicas.apply') }}
                  </AuButton>
                </template>
                <span v-else-if="scaleConfirm" class="confirm-row">
                  <span class="confirm-text">{{ t('drawer.replicas.confirm', { n: replicasValue }) }}</span>
                  <AuButton size="sm" variant="primary" type="button" @click="scale">{{ t('actions.yes') }}</AuButton>
                  <AuButton variant="secondary" size="sm" type="button" @click="scaleConfirm = false; replicasDraft = null">
                    {{ t('actions.no') }}
                  </AuButton>
                </span>
              </div>
              <p class="hint">{{ t('drawer.replicas.hint') }}</p>
            </AuCard>

            <AuCard v-if="card.argo" class="argo">
              <h3 class="card-title">ArgoCD</h3>
              <dl class="dl">
                <dt>{{ t('drawer.argo.app') }}</dt>
                <dd class="bf-metric">{{ card.argo.name }}</dd>
                <dt>{{ t('drawer.argo.sync') }}</dt>
                <dd><AuChip size="sm" class="bf-metric" :tone="WEB_TONE[argoSyncTone(card.argo.sync)]">{{ card.argo.sync ?? '?' }}</AuChip></dd>
                <dt>{{ t('drawer.argo.health') }}</dt>
                <dd><AuChip size="sm" class="bf-metric" :tone="WEB_TONE[argoHealthTone(card.argo.health)]">{{ card.argo.health ?? '?' }}</AuChip></dd>
                <dt>{{ t('drawer.argo.revision') }}</dt>
                <dd class="bf-metric">{{ shortSha(card.argo.revision) }}</dd>
              </dl>
              <div class="argo-actions">
                <AuButton variant="secondary" size="sm" type="button" :disabled="versionBusy || !canAct" @click="argoAction('argo.refresh')">
                  <BfIcon :icon="RefreshCw" :size="13" />
                  {{ t('drawer.argo.refresh') }}
                </AuButton>
                <AuButton variant="secondary" size="sm" type="button" :disabled="versionBusy || !canAct" @click="argoAction('argo.refresh', true)">
                  {{ t('drawer.argo.hardRefresh') }}
                </AuButton>
                <template v-if="!argoSyncConfirm">
                  <AuButton size="sm" variant="primary" type="button" :disabled="versionBusy || !canAct" @click="argoSyncConfirm = true">
                    <BfIcon :icon="GitPullRequestArrow" :size="13" />
                    {{ t('drawer.argo.syncNow') }}
                  </AuButton>
                </template>
                <span v-else class="confirm-row">
                  <span class="confirm-text">{{ t('drawer.argo.syncConfirm') }}</span>
                  <AuButton size="sm" variant="primary" type="button" @click="argoSyncConfirm = false; argoAction('argo.sync')">
                    {{ t('actions.yes') }}
                  </AuButton>
                  <AuButton variant="secondary" size="sm" type="button" @click="argoSyncConfirm = false">{{ t('actions.no') }}</AuButton>
                </span>
              </div>
            </AuCard>
          </div>

          <AuCard class="commits">
            <h3 class="card-title">{{ t('drawer.version.commits') }}</h3>
            <p v-if="commitsLoaded && commits.length === 0" class="muted">{{ t('drawer.version.noCommits') }}</p>
            <ul class="commit-list">
              <li v-for="c in commits" :key="c.sha" class="commit" :class="{ reverted: !!c.reverted_by }">
                <span class="sha bf-metric">{{ shortSha(c.sha) }}</span>
                <span class="msg">{{ c.message }}</span>
                <AuChip size="sm" class="bf-metric" v-if="c.reverted_by" tone="neutral">
                  {{ t('drawer.version.revertedBy', { sha: shortSha(c.reverted_by) }) }}
                </AuChip>
                <span class="when bf-metric">{{ ago(c.created_at) }}</span>
                <span class="spacer" />
                <template v-if="canAct && !c.reverted_by && c.kind !== 'gitops.revert'">
                  <span v-if="reverting === c.sha" class="confirm-row">
                    <span class="confirm-text">{{ t('drawer.version.revertConfirm') }}</span>
                    <AuButton size="sm" variant="primary" type="button" :disabled="versionBusy" @click="revert(c)">
                      {{ t('actions.yes') }}
                    </AuButton>
                    <AuButton variant="secondary" size="sm" type="button" @click="reverting = null">{{ t('actions.no') }}</AuButton>
                  </span>
                  <AuButton variant="secondary" v-else size="sm" type="button" :disabled="versionBusy" @click="revert(c)">
                    <BfIcon :icon="Undo2" :size="13" />
                    {{ t('drawer.version.revert') }}
                  </AuButton>
                </template>
              </li>
            </ul>
          </AuCard>
        </div>

        <!-- ── live vs Git (F15) ── -->
        <div v-else-if="tab === 'diff'" class="diffpanel">
          <AuCard class="diffcard" padding="none">
            <header class="viewer-head">
              <span class="viewer-path bf-metric">{{ diffInfo?.file ?? card.git?.file ?? '—' }}</span>
              <template v-if="diffState === 'ok' && diffInfo">
                <AuChip size="sm" class="bf-metric" v-if="diffInfo.drifted" tone="warning">{{ t('drawer.diff.drifted') }}</AuChip>
                <AuChip size="sm" class="bf-metric" v-else tone="success">{{ t('drawer.diff.identical') }}</AuChip>
                <AuChip size="sm" class="bf-metric" v-if="card.argo" :tone="WEB_TONE[argoSyncTone(card.argo.sync)]">
                  argo · {{ card.argo.sync ?? '?' }}
                </AuChip>
              </template>
              <span class="mode" role="group" :aria-label="t('drawer.diff.view')">
                <button
                  type="button"
                  class="mode-btn"
                  :class="{ on: diffMode === 'split' }"
                  :aria-pressed="diffMode === 'split'"
                  @click="diffMode = 'split'"
                >
                  {{ t('drawer.diff.split') }}
                </button>
                <button
                  type="button"
                  class="mode-btn"
                  :class="{ on: diffMode === 'unified' }"
                  :aria-pressed="diffMode === 'unified'"
                  @click="diffMode = 'unified'"
                >
                  {{ t('drawer.diff.unified') }}
                </button>
              </span>
              <AuButton variant="secondary" size="sm" type="button" :disabled="liveState === 'loading'" @click="loadLiveYaml">
                {{ t('drawer.diff.liveYaml') }}
              </AuButton>
            </header>
            <p v-if="diffState === 'loading'" class="muted pad">{{ t('drawer.inspect.loading') }}</p>
            <p v-else-if="diffState === 'error'" class="error pad">{{ diffError }}</p>
            <template v-else-if="diffState === 'ok' && diffInfo">
              <p class="hint pad">{{ t('drawer.diff.hint') }}</p>
              <p v-if="diffHunks.length === 0" class="muted pad">{{ t('drawer.diff.same') }}</p>
              <pre v-else-if="diffMode === 'unified'" class="code bf-metric"><code>{{ diffInfo.diff }}</code></pre>
              <div v-else class="split bf-metric">
                <div class="split-head">
                  <span>{{ t('drawer.diff.gitSide') }}</span>
                  <span>{{ t('drawer.diff.liveSide') }}</span>
                </div>
                <template v-for="({ hunk, rows }, hi) in splitHunks" :key="hi">
                  <div class="hunk-head split-hunk">@@ -{{ hunk.oldStart }},{{ hunk.oldLines }} +{{ hunk.newStart }},{{ hunk.newLines }} @@</div>
                  <div v-for="(row, ri) in rows" :key="`${hi}-${ri}`" class="split-row">
                    <span class="cell" :class="row.left?.kind ?? 'blank'"><span class="dno">{{ row.left?.oldNo ?? '' }}</span>{{ row.left?.text ?? '' }}</span>
                    <span class="cell" :class="row.right?.kind ?? 'blank'"><span class="dno">{{ row.right?.newNo ?? '' }}</span>{{ row.right?.text ?? '' }}</span>
                  </div>
                </template>
              </div>
            </template>
          </AuCard>
          <AuCard v-if="liveState !== 'idle'" class="diffcard" padding="none">
            <header class="viewer-head">
              <span class="viewer-path bf-metric">{{ t('drawer.diff.liveTitle') }}</span>
              <AuChip size="sm" class="bf-metric" tone="neutral">{{ t('drawer.diff.masked') }}</AuChip>
            </header>
            <p v-if="liveState === 'off'" class="muted pad">{{ t('control.off') }}</p>
            <p v-else-if="liveState === 'locked'" class="muted locked pad">
              <BfIcon :icon="Lock" :size="14" />
              {{ t('control.locked') }}
            </p>
            <p v-else-if="liveState === 'loading'" class="muted pad">{{ t('drawer.inspect.loading') }}</p>
            <p v-else-if="liveState === 'error'" class="error pad">{{ liveError }}</p>
            <pre v-else class="code bf-metric"><code><span
              v-for="(line, i) in liveLines"
              :key="i"
              class="ln"
            ><span class="n">{{ i + 1 }}</span>{{ line }}
</span></code></pre>
          </AuCard>
        </div>

        <!-- ── config (ConfigMap/Secret editors, then the files read-only) ── -->
        <div v-else-if="tab === 'config'">
        <ConfigEditor v-if="isK8s" :target="target" :name="card.name" />
        <div class="config">
          <AuCard class="files" padding="none">
            <h3 class="card-title files-title">
              {{ card.git?.path }}
            </h3>
            <ul class="file-list">
              <li v-for="f in gitops?.files ?? []" :key="f.path">
                <button
                  type="button"
                  class="file"
                  :class="{ active: configFile === f.path }"
                  @click="openFile(f.path, true)"
                >
                  <BfIcon :icon="FileText" :size="13" />
                  <span class="file-name bf-metric">{{ f.path.slice((card.git?.path.length ?? -1) + 1) }}</span>
                  <span class="file-size bf-metric">{{ formatBytes(f.size, 0) }}</span>
                </button>
              </li>
            </ul>
          </AuCard>
          <AuCard class="viewer" padding="none">
            <header class="viewer-head">
              <span class="viewer-path bf-metric">{{ configFile ?? '—' }}</span>
              <template v-if="editing">
                <AuChip size="sm" class="bf-metric" :tone="WEB_TONE[dirty ? 'warn' : 'unknown']">
                  {{ dirty ? t('drawer.config.changesStat', editStats) : t('drawer.config.noChanges') }}
                </AuChip>
                <AuButton variant="secondary" size="sm" type="button" :disabled="!dirty" @click="showDiff = !showDiff">
                  {{ showDiff ? t('drawer.config.hideDiff') : t('drawer.config.previewDiff') }}
                </AuButton>
                <AuButton variant="secondary" size="sm" type="button" @click="cancelEdit">{{ t('drawer.config.cancel') }}</AuButton>
              </template>
              <template v-else>
                <AuChip size="sm" class="bf-metric" tone="neutral">{{ t('drawer.config.readOnly') }}</AuChip>
                <AuButton
                  variant="secondary"
                  v-if="canAct && configState === 'ok'"
                  size="sm"
                  type="button"
                  @click="startEdit"
                >
                  <BfIcon :icon="Pencil" :size="13" />
                  {{ t('drawer.config.edit') }}
                </AuButton>
              </template>
            </header>
            <p v-if="configState === 'locked'" class="muted locked pad">
              <BfIcon :icon="Lock" :size="14" />
              {{ t('control.locked') }}
              <AuButton size="sm" variant="primary" type="button" @click="configFile && openFile(configFile, true)">
                {{ t('drawer.inspect.load') }}
              </AuButton>
            </p>
            <p v-else-if="configState === 'loading'" class="muted pad">{{ t('drawer.inspect.loading') }}</p>
            <p v-else-if="configState === 'error'" class="error pad">{{ configError }}</p>
            <template v-else-if="configState === 'ok' && editing">
              <div class="editor">
                <div ref="gutter" class="gutter bf-metric" aria-hidden="true">
                  <span
                    v-for="i in draftLines"
                    :key="i"
                    class="gn"
                    :class="{ hl: highlightedLine === i }"
                  >{{ i }}</span>
                </div>
                <textarea
                  v-model="draft"
                  class="area bf-metric"
                  spellcheck="false"
                  autocapitalize="off"
                  autocomplete="off"
                  wrap="off"
                  :rows="Math.min(40, Math.max(12, draftLines))"
                  @scroll="syncGutter"
                />
              </div>
              <div v-if="showDiff" class="diff bf-metric">
                <p v-if="editHunks.length === 0" class="muted pad">{{ t('drawer.config.diffEmpty') }}</p>
                <template v-for="(h, hi) in editHunks" :key="hi">
                  <div class="hunk-head">@@ -{{ h.oldStart }},{{ h.oldLines }} +{{ h.newStart }},{{ h.newLines }} @@</div>
                  <div
                    v-for="(l, li) in h.lines"
                    :key="`${hi}-${li}`"
                    class="dl-line"
                    :class="l.kind"
                  ><span class="dno">{{ l.oldNo ?? '' }}</span><span class="dno">{{ l.newNo ?? '' }}</span><span class="dmark">{{ l.kind === 'add' ? '+' : l.kind === 'del' ? '−' : ' ' }}</span>{{ l.text }}</div>
                </template>
              </div>
              <p v-if="stale" class="stale">
                {{ t('drawer.config.stale') }}
                <AuButton variant="secondary" size="sm" type="button" @click="reloadFile">
                  <BfIcon :icon="RefreshCw" :size="13" />
                  {{ t('drawer.config.reload') }}
                </AuButton>
              </p>
              <form class="commit-bar" @submit.prevent="commitFile">
                <input
                  v-model="commitMessage"
                  class="field msg-field"
                  :placeholder="t('drawer.config.messagePlaceholder', { path: configFile })"
                  :aria-label="t('drawer.config.message')"
                />
                <AuButton type="submit" size="sm" variant="primary" :disabled="!dirty || editBusy || stale">
                  <BfIcon :icon="GitCommitHorizontal" :size="13" />
                  {{ t('drawer.config.commitFile') }}
                </AuButton>
                <span class="follow-up">{{ t('drawer.config.followUp') }}</span>
              </form>
            </template>
            <pre v-else-if="configState === 'ok'" class="code bf-metric"><code><span
              v-for="(line, i) in configLines"
              :key="i"
              class="ln"
              :class="{ hl: highlightedLine === i + 1 }"
            ><span class="n">{{ i + 1 }}</span>{{ line }}
</span></code></pre>
            <ul v-if="configHistory.length > 0" class="file-history">
              <li v-for="h in configHistory" :key="h.sha" class="fh-row">
                <span class="sha bf-metric">{{ shortSha(h.sha) }}</span>
                <span class="msg">{{ h.message }}</span>
                <span class="when bf-metric">{{ h.author }} · {{ ago(h.ts) }}</span>
              </li>
            </ul>
          </AuCard>
        </div>
        </div>

        <!-- ── history ── -->
        <div v-else class="history">
          <p v-if="historyLoaded && merged.length === 0" class="empty">{{ t('actions.empty') }}</p>
          <AuCard v-for="a in merged" :key="a.id" class="h-row" padding="none">
            <div class="h-line">
              <span class="h-time bf-metric">{{ dateTime(a.created_at) }}</span>
              <span class="h-label">{{ a.label || kindText(a.kind) }}</span>
              <AuChip size="sm" class="bf-metric" :tone="WEB_TONE[statusTone(a.status)]">{{ t(`actions.status.${a.status}`) }}</AuChip>
              <span class="h-meta bf-metric">
                {{ duration(a) }}
                <template v-if="a.requested_ip"> · {{ t('actions.by', { ip: a.requested_ip }) }}</template>
              </span>
              <span class="spacer" />
              <AuButton
                variant="secondary"
                v-if="a.log_bytes > 0 || a.status === 'running' || a.status === 'queued'"
                size="sm"
                type="button"
                @click="control.openLog(a.id, a)"
              >
                {{ t('actions.viewLog') }}
              </AuButton>
            </div>
            <p v-if="a.error" class="h-error bf-metric">{{ a.error }}</p>
          </AuCard>
        </div>
      </div>
    </template>

    <p v-else class="empty">{{ t('drawer.notFound') }}</p>
  </section>
</template>

<style scoped>
.drawer {
  display: flex;
  flex-direction: column;
  gap: 1rem;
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
  align-items: center;
  gap: 0.9rem;
  flex-wrap: wrap;
}
.icon {
  flex: none;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 44px;
  height: 44px;
  font-size: 1.9rem;
  line-height: 1;
}
.icon img {
  width: 44px;
  height: 44px;
  object-fit: contain;
  border-radius: var(--bf-radius-ctl);
}
.id {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 0.15rem;
}
.name {
  display: flex;
  align-items: center;
  gap: 0.45rem;
  margin: 0;
  font-size: 1.5rem;
  font-weight: 700;
  letter-spacing: -0.01em;
  color: var(--bf-ink-strong);
}
.ext {
  display: inline-flex;
  color: var(--bf-ink-faint);
  transition: color var(--bf-dur-150);
}
.ext:hover {
  color: var(--bf-brand);
}
.sub {
  margin: 0;
  font-size: 0.72rem;
  color: var(--bf-ink-muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.chips {
  display: inline-flex;
  gap: 0.4rem;
  flex-wrap: wrap;
}
.menu {
  margin-left: auto;
}
/* Tabs: the same underline language as the dashboard, at drawer scale. */
.tabs {
  display: flex;
  gap: 0.25rem;
  border-bottom: 1px solid var(--bf-line);
}
.tab {
  padding: 0.5rem 0.8rem;
  border: 0;
  border-bottom: 2px solid transparent;
  margin-bottom: -1px;
  background: transparent;
  color: var(--bf-ink-muted);
  font: inherit;
  font-size: 0.82rem;
  font-weight: 600;
  cursor: pointer;
  transition:
    color var(--bf-dur-150),
    border-color var(--bf-dur-150);
}
.tab:hover {
  color: var(--bf-ink);
}
.tab.active {
  color: var(--bf-brand);
  border-bottom-color: var(--bf-brand);
}
.panel {
  min-height: 12rem;
}
.cols {
  display: grid;
  grid-template-columns: minmax(16rem, 1fr) minmax(0, 2fr);
  gap: 1rem;
  align-items: start;
}
@media (max-width: 860px) {
  .cols {
    grid-template-columns: 1fr;
  }
}
.card-title {
  margin: 0 0 0.6rem;
  font-size: 0.72rem;
  font-weight: 650;
  text-transform: uppercase;
  letter-spacing: 0.14em;
  color: var(--bf-ink-secondary);
}
.sub-title {
  margin: 1rem 0 0.4rem;
  font-size: 0.68rem;
  font-weight: 650;
  text-transform: uppercase;
  letter-spacing: 0.12em;
  color: var(--bf-ink-muted);
}
.dl {
  display: grid;
  grid-template-columns: max-content minmax(0, 1fr);
  gap: 0.35rem 1rem;
  margin: 0;
}
.dl dt {
  font-size: 0.68rem;
  text-transform: uppercase;
  letter-spacing: 0.1em;
  color: var(--bf-ink-muted);
  padding-top: 0.15rem;
}
.dl dd {
  margin: 0;
  font-size: 0.82rem;
  color: var(--bf-ink);
  overflow-wrap: anywhere;
}
.muted {
  margin: 0;
  font-size: 0.8rem;
  color: var(--bf-ink-muted);
}
.locked {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  flex-wrap: wrap;
}
.error {
  margin: 0;
  font-size: 0.8rem;
  color: var(--bf-status-down);
}
.kv {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 0.2rem;
  font-size: 0.72rem;
}
.kv-row {
  display: grid;
  grid-template-columns: minmax(6rem, 0.6fr) minmax(0, 1fr);
  gap: 0.6rem;
  padding: 0.25rem 0;
  border-bottom: 1px solid var(--bf-line);
}
.kv-row:last-child {
  border-bottom: 0;
}
.k {
  color: var(--bf-ink-secondary);
  overflow-wrap: anywhere;
}
.v {
  color: var(--bf-ink);
  overflow-wrap: anywhere;
}
.v.masked {
  display: inline-flex;
  align-items: center;
  gap: 0.3rem;
  color: var(--bf-ink-faint);
  width: fit-content;
}
.mode {
  color: var(--bf-ink-faint);
}
.labels summary {
  cursor: pointer;
  list-style: none;
}
.labels summary::-webkit-details-marker {
  display: none;
}
.labels summary::before {
  content: '▸ ';
}
.labels[open] summary::before {
  content: '▾ ';
}
.pods {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 0.6rem;
}
.pod {
  padding: 0.55rem 0.7rem;
  border: 1px solid var(--bf-line);
  border-radius: var(--bf-radius-ctl);
  background: var(--bf-surface-sunken);
}
.pod-row {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  flex-wrap: wrap;
}
.pod-name {
  font-size: 0.78rem;
  color: var(--bf-ink-strong);
}
.pod-meta,
.ctr-meta {
  font-size: 0.66rem;
  color: var(--bf-ink-faint);
}
.containers {
  list-style: none;
  margin: 0.45rem 0 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 0.3rem;
}
.ctr {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  flex-wrap: wrap;
  font-size: 0.72rem;
}
.ctr-name {
  color: var(--bf-ink);
}
.ctr-reason {
  color: var(--bf-status-degraded);
}
.ctr-msg {
  flex-basis: 100%;
  color: var(--bf-ink-muted);
  font-size: 0.7rem;
}
.events {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 0.35rem;
}
.event {
  display: flex;
  align-items: baseline;
  gap: 0.5rem;
  flex-wrap: wrap;
  font-size: 0.74rem;
}
.ev-time {
  color: var(--bf-ink-faint);
  font-size: 0.68rem;
}
.ev-msg {
  color: var(--bf-ink);
}
.ev-obj {
  color: var(--bf-ink-faint);
  font-size: 0.66rem;
}
.history {
  display: flex;
  flex-direction: column;
  gap: 0.5rem;
}
.h-row {
  padding: 0.55rem 0.85rem;
}
.h-line {
  display: flex;
  align-items: center;
  gap: 0.6rem;
  flex-wrap: wrap;
}
.h-time {
  font-size: 0.7rem;
  color: var(--bf-ink-muted);
}
.h-label {
  font-size: 0.85rem;
  font-weight: 600;
  color: var(--bf-ink-strong);
}
.h-meta {
  font-size: 0.68rem;
  color: var(--bf-ink-faint);
}
.h-error {
  margin: 0.3rem 0 0;
  font-size: 0.7rem;
  color: var(--bf-status-down);
  white-space: pre-wrap;
}
.spacer {
  flex: 1;
}
.empty {
  color: var(--bf-ink-muted);
  padding: 2.5rem 0;
  text-align: center;
}

/* ── version tab ── */
.stack {
  display: flex;
  flex-direction: column;
  gap: 1rem;
  min-width: 0;
}
.img-row {
  display: flex;
  flex-direction: column;
  gap: 0.35rem;
  padding: 0.6rem 0;
  border-bottom: 1px solid var(--bf-line);
}
.img-row:last-of-type {
  border-bottom: 0;
}
.img-head {
  display: flex;
  align-items: baseline;
  gap: 0.5rem;
  flex-wrap: wrap;
}
.img-ctr {
  font-size: 0.78rem;
  font-weight: 600;
  color: var(--bf-ink-strong);
}
.img-ref {
  font-size: 0.74rem;
  color: var(--bf-ink-secondary);
  overflow-wrap: anywhere;
}
.img-file {
  display: inline-flex;
  align-items: center;
  gap: 0.3rem;
  width: fit-content;
  padding: 0;
  border: 0;
  background: transparent;
  font-size: 0.68rem;
  color: var(--bf-ink-faint);
  cursor: pointer;
  transition: color var(--bf-dur-150);
}
.img-file:hover {
  color: var(--bf-brand);
}
.img-form {
  display: flex;
  align-items: center;
  gap: 0.4rem;
  flex-wrap: wrap;
}
.field {
  font: inherit;
  font-size: 0.8rem;
  min-width: 12rem;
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
.policy-row {
  display: flex;
  align-items: center;
  gap: 0.6rem;
  flex-wrap: wrap;
  margin-top: 0.6rem;
  font-size: 0.74rem;
}
.policy-k {
  color: var(--bf-ink-muted);
}
.policy-hint {
  color: var(--bf-ink-secondary);
  font-size: 0.7rem;
}
.policy-link {
  margin-left: auto;
  color: var(--bf-brand);
  text-decoration: none;
  font-size: 0.72rem;
}
.policy-link:hover {
  text-decoration: underline;
}
.hint {
  margin: 0.6rem 0 0;
  font-size: 0.7rem;
  line-height: 1.4;
  color: var(--bf-ink-faint);
}
.drift {
  display: flex;
  align-items: center;
  gap: 0.6rem;
  flex-wrap: wrap;
  margin-top: 0.7rem;
  padding: 0.5rem 0.7rem;
  border-radius: var(--bf-radius-ctl);
  background: var(--bf-status-warn-tint);
}
.drift-text {
  flex: 1;
  min-width: 10rem;
  font-size: 0.76rem;
  color: var(--bf-status-warn);
}
.remove-zone {
  grid-column: 1 / -1;
}
.stepper {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  flex-wrap: wrap;
}
.step-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  height: 28px;
  border: 1px solid var(--bf-line-strong);
  border-radius: var(--bf-radius-ctl);
  background: transparent;
  color: var(--bf-ink);
  cursor: pointer;
  transition: border-color var(--bf-dur-150);
}
.step-btn:hover:not(:disabled) {
  border-color: var(--bf-line-hover);
}
.step-btn:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}
.step-value {
  min-width: 2rem;
  text-align: center;
  font-size: 1.1rem;
  font-weight: 650;
  color: var(--bf-ink-strong);
}
.step-value.changed {
  color: var(--bf-brand);
}
.step-hint {
  display: inline-flex;
  align-items: center;
  gap: 0.4rem;
  font-size: 0.72rem;
  color: var(--bf-ink-muted);
}
.argo-actions {
  display: flex;
  align-items: center;
  gap: 0.4rem;
  flex-wrap: wrap;
  margin-top: 0.8rem;
}
.confirm-row {
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  flex-wrap: wrap;
}
.confirm-text {
  font-size: 0.74rem;
  font-weight: 600;
  color: var(--bf-ink-strong);
}
.commit-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
}
.commit {
  display: flex;
  align-items: center;
  gap: 0.55rem;
  flex-wrap: wrap;
  padding: 0.45rem 0;
  border-bottom: 1px solid var(--bf-line);
  font-size: 0.8rem;
}
.commit:last-child {
  border-bottom: 0;
}
.commit.reverted .msg {
  color: var(--bf-ink-faint);
  text-decoration: line-through;
}
.sha {
  font-size: 0.72rem;
  color: var(--bf-brand);
}
.msg {
  color: var(--bf-ink);
  overflow-wrap: anywhere;
}
.when {
  font-size: 0.68rem;
  color: var(--bf-ink-faint);
}

/* ── config tab ── */
.config {
  display: grid;
  grid-template-columns: minmax(12rem, 16rem) minmax(0, 1fr);
  gap: 1rem;
  align-items: start;
}
@media (max-width: 860px) {
  .config {
    grid-template-columns: 1fr;
  }
}
.files-title {
  padding: 0.8rem 0.9rem 0.4rem;
  margin: 0;
  overflow-wrap: anywhere;
}
.file-list {
  list-style: none;
  margin: 0;
  padding: 0 0.4rem 0.4rem;
  display: flex;
  flex-direction: column;
}
.file {
  display: flex;
  align-items: center;
  gap: 0.45rem;
  width: 100%;
  padding: 0.38rem 0.5rem;
  border: 0;
  border-radius: var(--bf-radius-ctl);
  background: transparent;
  color: var(--bf-ink-secondary);
  font: inherit;
  text-align: left;
  cursor: pointer;
  transition: background-color var(--bf-dur-150), color var(--bf-dur-150);
}
.file:hover {
  background: var(--bf-surface-raised);
  color: var(--bf-ink);
}
.file.active {
  background: var(--bf-brand-tint);
  color: var(--bf-brand);
}
.file-name {
  flex: 1;
  min-width: 0;
  font-size: 0.74rem;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.file-size {
  font-size: 0.64rem;
  color: var(--bf-ink-faint);
}
.viewer {
  min-width: 0;
  overflow: hidden;
}
.viewer-head {
  display: flex;
  align-items: center;
  gap: 0.6rem;
  padding: 0.6rem 0.9rem;
  border-bottom: 1px solid var(--bf-line);
}
.viewer-path {
  flex: 1;
  min-width: 0;
  font-size: 0.72rem;
  color: var(--bf-ink-secondary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.pad {
  padding: 0.9rem;
}
.code {
  margin: 0;
  padding: 0.6rem 0;
  max-height: 60vh;
  overflow: auto;
  font-size: 0.72rem;
  line-height: 1.5;
  color: var(--bf-ink);
  background: var(--bf-surface-sunken);
}
.code code {
  display: block;
  min-width: max-content;
}
.ln {
  display: block;
  padding: 0 0.9rem 0 0;
  white-space: pre;
}
.ln.hl {
  background: var(--bf-brand-tint);
}
.n {
  display: inline-block;
  width: 3.2rem;
  padding-right: 0.8rem;
  text-align: right;
  color: var(--bf-ink-faint);
  user-select: none;
}
.file-history {
  list-style: none;
  margin: 0;
  padding: 0.4rem 0.9rem;
  border-top: 1px solid var(--bf-line);
  display: flex;
  flex-direction: column;
}

/* ── file editor (F14): the same gutter as the viewer, a textarea beside it ── */
.editor {
  display: grid;
  grid-template-columns: 3.2rem minmax(0, 1fr);
  background: var(--bf-surface-sunken);
}
.gutter {
  padding: 0.6rem 0;
  overflow: hidden;
  text-align: right;
  font-size: 0.72rem;
  line-height: 1.5;
  color: var(--bf-ink-faint);
  user-select: none;
  border-right: 1px solid var(--bf-line);
}
.gn {
  display: block;
  padding-right: 0.8rem;
}
.gn.hl {
  background: var(--bf-brand-tint);
  color: var(--bf-brand);
}
.area {
  display: block;
  width: 100%;
  margin: 0;
  padding: 0.6rem 0.9rem;
  border: 0;
  border-radius: 0;
  background: transparent;
  color: var(--bf-ink);
  font-size: 0.72rem;
  line-height: 1.5;
  resize: vertical;
  outline: none;
  tab-size: 2;
}
.area:focus {
  box-shadow: inset 2px 0 0 var(--bf-brand);
}
.diff {
  border-top: 1px solid var(--bf-line);
  padding: 0.4rem 0;
  max-height: 40vh;
  overflow: auto;
  font-size: 0.72rem;
  line-height: 1.5;
}
.hunk-head {
  padding: 0.2rem 0.9rem;
  color: var(--bf-aurora-2);
  background: var(--bf-surface-raised);
}
.dl-line {
  display: block;
  padding-right: 0.9rem;
  white-space: pre;
  color: var(--bf-ink-secondary);
}
.dl-line.add {
  color: var(--bf-status-up);
  background: var(--bf-status-up-tint);
}
.dl-line.del {
  color: var(--bf-status-down);
  background: var(--bf-status-down-tint);
}
.dno {
  display: inline-block;
  width: 2.6rem;
  padding-right: 0.5rem;
  text-align: right;
  color: var(--bf-ink-faint);
  user-select: none;
}
.dmark {
  display: inline-block;
  width: 1.2rem;
  text-align: center;
  user-select: none;
}
.stale {
  display: flex;
  align-items: center;
  gap: 0.6rem;
  flex-wrap: wrap;
  margin: 0;
  padding: 0.6rem 0.9rem;
  font-size: 0.78rem;
  color: var(--bf-status-warn);
  background: var(--bf-status-warn-tint);
}
.commit-bar {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  flex-wrap: wrap;
  padding: 0.6rem 0.9rem;
  border-top: 1px solid var(--bf-line);
}
.msg-field {
  flex: 1;
  min-width: 14rem;
}
.follow-up {
  flex-basis: 100%;
  font-size: 0.68rem;
  color: var(--bf-ink-faint);
}
.fh-row {
  display: flex;
  align-items: baseline;
  gap: 0.55rem;
  flex-wrap: wrap;
  padding: 0.3rem 0;
  font-size: 0.76rem;
}

/* ── diff tab (F15) ── */
.diffpanel {
  display: flex;
  flex-direction: column;
  gap: 1rem;
}
.diffcard {
  min-width: 0;
  overflow: hidden;
}
.mode {
  display: inline-flex;
  border: 1px solid var(--bf-line);
  border-radius: var(--bf-radius-pill);
  overflow: hidden;
}
.mode-btn {
  padding: 0.2rem 0.6rem;
  border: 0;
  background: transparent;
  color: var(--bf-ink-muted);
  font: inherit;
  font-size: 0.7rem;
  font-weight: 600;
  cursor: pointer;
  transition:
    color var(--bf-dur-150),
    background-color var(--bf-dur-150);
}
.mode-btn.on {
  color: var(--bf-brand);
  background: var(--bf-brand-tint);
}
.hint {
  margin: 0;
  font-size: 0.74rem;
  color: var(--bf-ink-muted);
}
.split {
  font-size: 0.72rem;
  line-height: 1.5;
  overflow-x: auto;
}
.split-head {
  display: grid;
  grid-template-columns: 1fr 1fr;
  padding: 0.35rem 0.9rem;
  border-top: 1px solid var(--bf-line);
  border-bottom: 1px solid var(--bf-line);
  font-size: 0.62rem;
  text-transform: uppercase;
  letter-spacing: 0.1em;
  color: var(--bf-ink-faint);
}
.split-hunk {
  padding: 0.25rem 0.9rem;
  color: var(--bf-ink-faint);
  background: var(--bf-surface-raised);
}
.split-row {
  display: grid;
  grid-template-columns: 1fr 1fr;
  min-width: max-content;
}
.cell {
  display: block;
  padding: 0 0.9rem 0 0.4rem;
  white-space: pre;
  color: var(--bf-ink);
  border-right: 1px solid var(--bf-line);
}
.cell.blank {
  background: var(--bf-surface-sunken);
}
.cell.add {
  background: var(--bf-status-up-tint);
}
.cell.del {
  background: var(--bf-status-down-tint);
}
.cell .dno {
  display: inline-block;
  width: 3ch;
  margin-right: 0.6rem;
  text-align: right;
  color: var(--bf-ink-faint);
}
</style>
