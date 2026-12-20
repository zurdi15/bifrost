<script setup lang="ts">
import { FileCode } from '@lucide/vue';
import { AuAlert, AuButton, AuCard, AuChip, AuSkeleton } from 'audhumla';
import { computed, ref, watch } from 'vue';

import { hub } from '../../api/hub';
import type { ContainerInfo, GitopsDiff } from '../../api/types';
import { WEB_TONE } from '../../lib/tones';
import { useWebT } from '../../lib/webI18n';
import { useSnapshot } from '../../stores/snapshot';
import { parseUnified } from '../../utils/diff';
import { argoSyncTone } from '../../utils/gitops';
import CodeView from '../CodeView.vue';
import DiffView from '../DiffView.vue';

/** The live object against its manifest in Git: what ArgoCD does not report. */
const props = defineProps<{ target: string; card: ContainerInfo }>();
const { tw } = useWebT();
const snapshot = useSnapshot();

const info = ref<GitopsDiff | null>(null);
const state = ref<'loading' | 'ok' | 'error'>('loading');
const error = ref('');
async function load() {
  state.value = info.value ? state.value : 'loading';
  try {
    info.value = await hub.gitopsDiff(props.target);
    state.value = 'ok';
  } catch (e) {
    error.value = (e as Error).message;
    state.value = 'error';
  }
}
watch(() => props.target, load, { immediate: true });
watch(() => [snapshot.versions.k8s, snapshot.versions.gitops], load);
const hunks = computed(() => (info.value ? parseUnified(info.value.diff) : []));

const liveYaml = ref<string | null>(null);
const liveState = ref<'idle' | 'loading' | 'ok' | 'error'>('idle');
const liveError = ref('');
async function loadLive() {
  liveState.value = 'loading';
  try {
    liveYaml.value = (await hub.k8sYaml(props.target)).yaml;
    liveState.value = 'ok';
  } catch (e) {
    liveError.value = (e as Error).message;
    liveState.value = 'error';
  }
}
</script>

<template>
  <div class="grid grid-cols-[minmax(0,1fr)] gap-4">
    <AuCard>
      <div class="flex flex-wrap items-center gap-2">
        <span class="au-metric min-w-0 flex-1 truncate text-xs">{{
          info?.file ?? card.git?.file ?? '—'
        }}</span>
        <template v-if="state === 'ok' && info">
          <AuChip v-if="info.drifted" size="sm" tone="warning">{{
            tw('drawer.diff.drifted')
          }}</AuChip>
          <AuChip v-else size="sm" tone="success">{{ tw('drawer.diff.identical') }}</AuChip>
          <AuChip v-if="card.argo" size="sm" :tone="WEB_TONE[argoSyncTone(card.argo.sync)]"
            >argo · {{ card.argo.sync ?? '?' }}</AuChip
          >
        </template>
      </div>
      <AuSkeleton v-if="state === 'loading'" class="mt-3 h-32" />
      <AuAlert v-else-if="state === 'error'" tone="danger" class="mt-3">{{ error }}</AuAlert>
      <template v-else>
        <p class="mt-2 text-xs text-ink-muted">{{ tw('drawer.diff.hint') }}</p>
        <p v-if="!hunks.length" class="mt-3 text-sm text-ink-muted">{{ tw('drawer.diff.same') }}</p>
        <DiffView v-else :hunks="hunks" :label="tw('drawer.diff.unified')" class="mt-3" />
      </template>
    </AuCard>

    <AuCard>
      <div class="flex items-center gap-2">
        <h3 class="flex-1 font-display text-base">{{ tw('drawer.diff.liveTitle') }}</h3>
        <AuChip size="sm" tone="neutral">{{ tw('drawer.diff.masked') }}</AuChip>
      </div>
      <AuButton
        v-if="liveState === 'idle'"
        class="mt-3"
        variant="secondary"
        :icon="FileCode"
        @click="loadLive"
      >
        {{ tw('drawer.diff.liveYaml') }}
      </AuButton>
      <AuSkeleton v-else-if="liveState === 'loading'" class="mt-3 h-32" />
      <AuAlert v-else-if="liveState === 'error'" tone="danger" class="mt-3">{{
        liveError
      }}</AuAlert>
      <CodeView v-else :text="liveYaml ?? ''" :label="tw('drawer.diff.liveTitle')" class="mt-3" />
    </AuCard>
  </div>
</template>
