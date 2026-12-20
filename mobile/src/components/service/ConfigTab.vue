<script setup lang="ts">
import { Eye, EyeOff, FileText, Pencil, RefreshCw } from '@lucide/vue';
import {
  AuAlert,
  AuButton,
  AuCard,
  AuChip,
  AuField,
  AuInput,
  AuListRow,
  AuSkeleton,
  AuTextarea,
} from 'audhumla';
import { computed, ref, watch } from 'vue';

import { ApiError } from '../../api/client';
import { hub } from '../../api/hub';
import type { ContainerInfo, GitopsHistoryEntry, GitopsService } from '../../api/types';
import { canAct as canActOn } from '../../domain/cards';
import { useRunAction } from '../../lib/runAction';
import { useWebT } from '../../lib/webI18n';
import { useSnapshot } from '../../stores/snapshot';
import { diffLines, diffStats, hunks } from '../../utils/diff';
import { formatBytes, formatDelta } from '../../utils/format';
import { shortSha } from '../../utils/gitops';
import CodeView from '../CodeView.vue';
import DiffView from '../DiffView.vue';
import K8sConfigEditor from './K8sConfigEditor.vue';

/**
 * The service's files in the GitOps repo: read, and edit in place. A commit is an action that
 * the owner's deploy follows; `base_sha` refuses it (409) if the file moved in between.
 */
const props = defineProps<{ target: string; card: ContainerInfo; file: string | null }>();
const emit = defineEmits<{ 'update:file': [path: string] }>();
const { tw } = useWebT();
const snapshot = useSnapshot();
const { run, busy } = useRunAction();

const canAct = computed(() => canActOn(props.card, snapshot.node(props.card.node_uuid)));
const isK8s = computed(() => props.card.source === 'k8s');
const gitops = ref<GitopsService | null>(null);
async function loadFiles() {
  try {
    gitops.value = await hub.gitopsService(props.target);
  } catch {
    gitops.value = null;
  }
}
watch(() => props.target, loadFiles, { immediate: true });

const current = computed(
  () => props.file ?? props.card.git?.file ?? gitops.value?.files[0]?.path ?? null,
);
const text = ref('');
const history = ref<GitopsHistoryEntry[]>([]);
const state = ref<'idle' | 'loading' | 'ok' | 'error'>('idle');
const error = ref('');

async function open(path: string) {
  state.value = 'loading';
  text.value = '';
  history.value = [];
  try {
    const [body, entries] = await Promise.all([hub.gitopsFile(path), hub.gitopsHistory(path, 20)]);
    if (current.value !== path) return;
    text.value = body;
    history.value = entries;
    state.value = 'ok';
  } catch (e) {
    error.value = (e as Error).message;
    state.value = 'error';
  }
}
watch(current, (path) => path && !editing.value && void open(path), { immediate: true });
watch(
  () => snapshot.versions.gitops,
  () => current.value && !editing.value && void open(current.value),
);

const highlight = computed(() =>
  props.card.git && current.value === props.card.git.file ? props.card.git.line : null,
);

// ── editing ──
const editing = ref(false);
const draft = ref('');
const message = ref('');
const showDiff = ref(false);
const stale = ref(false);
const editDiff = computed(() => diffLines(text.value, draft.value));
const editHunks = computed(() => hunks(editDiff.value));
const stats = computed(() => diffStats(editDiff.value));
const dirty = computed(() => editing.value && draft.value !== text.value);

function start() {
  draft.value = text.value;
  message.value = '';
  showDiff.value = false;
  stale.value = false;
  editing.value = true;
}
function cancel() {
  editing.value = false;
  showDiff.value = false;
}
async function reload() {
  if (!current.value) return;
  const keep = draft.value;
  await open(current.value);
  draft.value = keep;
  stale.value = false;
}
async function commit() {
  const path = current.value;
  if (!path || !dirty.value) return;
  const body = {
    path,
    content: draft.value,
    message: message.value.trim() || undefined,
    base_sha: history.value[0]?.sha,
  };
  const outcome = await run({
    kind: 'gitops.file.set',
    target: props.target,
    label: tw('drawer.config.editLabel', { path }),
    note: tw('drawer.config.followUp'),
    submit: async () => {
      try {
        return await hub.putGitopsFile(body);
      } catch (e) {
        if (e instanceof ApiError && e.status === 409) stale.value = true;
        throw e;
      }
    },
  });
  if (outcome?.action) {
    editing.value = false;
    void open(path);
  }
}
const ago = (ts: number) =>
  tw('drawer.version.ago', { t: formatDelta(Math.floor(Date.now() / 1000) - ts) });
const short = (path: string) => path.slice((props.card.git?.path.length ?? -1) + 1) || path;
</script>

<template>
  <div class="grid grid-cols-[minmax(0,1fr)] gap-4">
    <K8sConfigEditor v-if="isK8s" :target="target" :name="card.name" :can-act="canAct" />

    <AuCard>
      <h3 class="au-metric mb-3 text-xs break-all text-ink-muted">{{ card.git?.path }}</h3>
      <div class="grid grid-cols-[minmax(0,1fr)] gap-1.5">
        <AuListRow
          v-for="f in gitops?.files ?? []"
          :key="f.path"
          :label="short(f.path)"
          :sublabel="formatBytes(f.size, 0)"
          :class="f.path === current ? 'border-accent' : undefined"
          @click="emit('update:file', f.path)"
        >
          <template #leading
            ><FileText class="size-4 shrink-0 text-ink-muted" aria-hidden="true"
          /></template>
        </AuListRow>
      </div>
    </AuCard>

    <AuCard v-if="current">
      <div class="mb-3 flex flex-wrap items-center gap-2">
        <span class="au-metric min-w-0 flex-1 text-xs break-all">{{ current }}</span>
        <template v-if="editing">
          <AuChip size="sm" :tone="dirty ? 'warning' : 'neutral'">
            {{ dirty ? tw('drawer.config.changesStat', stats) : tw('drawer.config.noChanges') }}
          </AuChip>
        </template>
        <template v-else>
          <AuChip size="sm" tone="neutral">{{ tw('drawer.config.readOnly') }}</AuChip>
          <AuButton
            v-if="canAct && state === 'ok'"
            size="sm"
            variant="secondary"
            :icon="Pencil"
            @click="start"
          >
            {{ tw('drawer.config.edit') }}
          </AuButton>
        </template>
      </div>
      <AuSkeleton v-if="state === 'loading'" class="h-40" />
      <AuAlert v-else-if="state === 'error'" tone="danger">{{ error }}</AuAlert>
      <template v-else-if="state === 'ok' && editing">
        <AuTextarea
          v-model="draft"
          :aria-label="current"
          class="au-metric text-xs"
          :rows="18"
          wrap="off"
          spellcheck="false"
          autocapitalize="off"
          autocomplete="off"
        />
        <div class="mt-3 flex flex-wrap gap-2">
          <AuButton
            size="sm"
            variant="secondary"
            :icon="showDiff ? EyeOff : Eye"
            :disabled="!dirty"
            @click="showDiff = !showDiff"
          >
            {{ showDiff ? tw('drawer.config.hideDiff') : tw('drawer.config.previewDiff') }}
          </AuButton>
          <AuButton size="sm" variant="ghost" @click="cancel">{{
            tw('drawer.config.cancel')
          }}</AuButton>
        </div>
        <template v-if="showDiff">
          <p v-if="!editHunks.length" class="mt-3 text-sm text-ink-muted">
            {{ tw('drawer.config.diffEmpty') }}
          </p>
          <DiffView
            v-else
            :hunks="editHunks"
            :label="tw('drawer.config.previewDiff')"
            class="mt-3"
          />
        </template>
        <AuAlert v-if="stale" tone="warning" class="mt-3">
          {{ tw('drawer.config.stale') }}
          <template #actions>
            <AuButton size="sm" variant="secondary" :icon="RefreshCw" @click="reload">{{
              tw('drawer.config.reload')
            }}</AuButton>
          </template>
        </AuAlert>
        <AuField :label="tw('drawer.config.message')" class="mt-3">
          <AuInput
            v-model="message"
            :placeholder="tw('drawer.config.messagePlaceholder', { path: current })"
          />
        </AuField>
        <p class="mt-2 text-xs text-ink-muted">{{ tw('drawer.config.followUp') }}</p>
        <AuButton class="mt-3" :disabled="!dirty || busy(target)" @click="commit">{{
          tw('drawer.config.commitFile')
        }}</AuButton>
      </template>
      <CodeView v-else-if="state === 'ok'" :text="text" :highlight="highlight" :label="current" />
    </AuCard>

    <AuCard v-if="history.length">
      <h3 class="mb-2 font-display text-base">{{ tw('drawer.tabs.history') }}</h3>
      <ul class="grid grid-cols-[minmax(0,1fr)] divide-y divide-line">
        <li v-for="h in history" :key="h.sha" class="grid gap-0.5 py-2">
          <span class="au-metric text-xs text-ink-muted"
            >{{ shortSha(h.sha) }} · {{ h.author }} · {{ ago(h.ts) }}</span
          >
          <span class="text-sm break-words">{{ h.message }}</span>
        </li>
      </ul>
    </AuCard>
  </div>
</template>
