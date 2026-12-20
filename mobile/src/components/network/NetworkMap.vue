<script setup lang="ts">
import { computed } from 'vue';

import { INTERNET_ID, type TailnetDevice, type TailnetEdge } from '../../api/tailnet';
import { computeLayout, mergeEdges } from '../../composables/useTailnetLayout';

/**
 * The constellation, still: the same deterministic layout the web settles, drawn once to fit the
 * phone. Tap a device to open its dossier; the selected one lights its links.
 */
const props = defineProps<{
  devices: TailnetDevice[];
  edges: TailnetEdge[];
  internet: boolean;
  selected: string | null;
  match: (d: TailnetDevice) => boolean;
  label: string;
}>();
const emit = defineEmits<{ select: [id: string] }>();
const W = 360;
const H = 420;

const pairs = computed(() => mergeEdges(props.edges));
const ids = computed(() => [
  ...props.devices.map((d) => d.id),
  ...(props.internet ? [INTERNET_ID] : []),
]);
const positions = computed(() =>
  computeLayout(
    ids.value,
    pairs.value.map((p) => [p.a, p.b] as const),
    W,
    H,
    props.internet ? { [INTERNET_ID]: { x: W / 2, y: 28 } } : {},
  ),
);
const at = (id: string) => positions.value.get(id) ?? { x: W / 2, y: H / 2 };
const lit = (a: string, b: string) =>
  !!props.selected && (a === props.selected || b === props.selected);
const short = (name: string) => (name.length > 14 ? `${name.slice(0, 13)}…` : name);
</script>

<template>
  <svg
    :viewBox="`0 0 ${W} ${H}`"
    role="img"
    :aria-label="label"
    class="h-auto w-full touch-manipulation"
  >
    <line
      v-for="p in pairs"
      :key="`${p.a}|${p.b}`"
      :x1="at(p.a).x"
      :y1="at(p.a).y"
      :x2="at(p.b).x"
      :y2="at(p.b).y"
      :class="lit(p.a, p.b) ? 'stroke-accent' : 'stroke-line'"
      :stroke-width="lit(p.a, p.b) ? 2 : 1"
      :stroke-dasharray="p.ab && p.ba ? undefined : '4 3'"
    />
    <g v-if="internet" :transform="`translate(${at(INTERNET_ID).x} ${at(INTERNET_ID).y})`">
      <circle r="9" class="fill-surface stroke-info" stroke-width="1.5" />
      <text y="22" text-anchor="middle" class="fill-ink-muted font-mono text-xs">internet</text>
    </g>
    <g
      v-for="d in devices"
      :key="d.id"
      :transform="`translate(${at(d.id).x} ${at(d.id).y})`"
      role="button"
      tabindex="0"
      :aria-label="d.name"
      :class="['cursor-pointer outline-none', !match(d) && 'opacity-30']"
      @click="emit('select', d.id)"
      @keydown.enter="emit('select', d.id)"
    >
      <circle r="18" class="fill-transparent" />
      <circle
        :r="d.id === selected ? 9 : 7"
        :class="[
          d.online ? 'fill-success' : 'fill-ink-faint',
          d.id === selected ? 'stroke-accent' : 'stroke-surface',
        ]"
        stroke-width="2"
      />
      <text y="22" text-anchor="middle" class="fill-ink font-mono text-xs">
        {{ short(d.name) }}
      </text>
    </g>
  </svg>
</template>
