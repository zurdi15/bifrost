<script setup lang="ts">
import { computed, ref, watch, watchEffect } from 'vue';

import { isImageRef, useImageSrc } from '../lib/authedImage';
import { useIcons } from '../stores/icons';

/**
 * A service's or bookmark's icon, as the web picks it: the one it sets (image or text), else
 * one found by name, else its own favicon through the hub, else its initial.
 */
const props = withDefaults(
  defineProps<{
    name: string;
    icon?: string | null;
    image?: string | null;
    /** The hub's favicon path for it, tried when the index has nothing. */
    favicon?: string | null;
    /** Machines draw no auto icon: their name is a host, not an app. */
    auto?: boolean;
  }>(),
  { icon: null, image: null, favicon: null, auto: true },
);

const icons = useIcons();
const subject = computed(() => ({ name: props.name, image: props.image }));
watchEffect(() => {
  if (!props.icon && props.auto) icons.ensure(subject.value);
});

const broken = ref(new Set<string>());
watch(
  () => [props.icon, props.name],
  () => (broken.value = new Set()),
);

const chosen = computed<{ kind: 'image' | 'text'; value: string } | null>(() => {
  const ok = (value: string | null | undefined): value is string =>
    !!value && !broken.value.has(value);
  if (props.icon && !isImageRef(props.icon)) return { kind: 'text', value: props.icon };
  if (ok(props.icon)) return { kind: 'image', value: props.icon };
  if (props.icon) return null;
  const auto = props.auto ? icons.iconFor(subject.value) : null;
  if (ok(auto)) return { kind: 'image', value: auto };
  if (props.auto && ok(props.favicon) && icons.isMiss(subject.value))
    return { kind: 'image', value: props.favicon };
  return null;
});
const src = useImageSrc(() => (chosen.value?.kind === 'image' ? chosen.value.value : null));
const initial = computed(() => props.name.trim().charAt(0).toUpperCase() || '?');

function failed() {
  if (chosen.value) broken.value = new Set(broken.value).add(chosen.value.value);
}
</script>

<template>
  <span
    class="grid size-9 shrink-0 place-items-center overflow-hidden rounded-ctl bg-surface-sunken text-sm font-semibold text-ink-muted"
    aria-hidden="true"
  >
    <img
      v-if="chosen?.kind === 'image' && src"
      :src="src"
      alt=""
      loading="lazy"
      class="size-6 object-contain"
      @error="failed"
    />
    <span v-else-if="chosen?.kind === 'text'" class="text-lg leading-none">{{ chosen.value }}</span>
    <span v-else>{{ initial }}</span>
  </span>
</template>
