<script setup lang="ts">
import type { Hunk } from '../utils/diff';

/** Unified hunks: what went, in danger; what came, in success; the context around them. */
defineProps<{ hunks: Hunk[]; label: string }>();
const MARK = { add: '+', del: '−', ctx: ' ' } as const;
const TONE = { add: 'bg-success-subtle', del: 'bg-danger-subtle', ctx: '' } as const;
</script>

<template>
  <div
    :aria-label="label"
    role="region"
    tabindex="0"
    class="au-metric max-h-[60dvh] overflow-auto rounded-ctl bg-surface-sunken text-xs leading-5"
  >
    <div class="grid min-w-max">
      <template v-for="(h, hi) in hunks" :key="hi">
        <div class="bg-surface px-3 py-1 text-ink-muted">
          @@ -{{ h.oldStart }},{{ h.oldLines }} +{{ h.newStart }},{{ h.newLines }} @@
        </div>
        <div
          v-for="(l, li) in h.lines"
          :key="`${hi}-${li}`"
          :class="['grid grid-cols-[2.5rem_2.5rem_1rem_auto] pe-3', TONE[l.kind]]"
        >
          <span class="pe-2 text-end text-ink-faint select-none">{{ l.oldNo ?? '' }}</span>
          <span class="pe-2 text-end text-ink-faint select-none">{{ l.newNo ?? '' }}</span>
          <span class="select-none">{{ MARK[l.kind] }}</span>
          <span>{{ l.text || ' ' }}</span>
        </div>
      </template>
    </div>
  </div>
</template>
