<script setup lang="ts">
import { computed, onScopeDispose, ref, useId, watch } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute } from "vue-router";
import { mdiDotsHorizontal } from "@mdi/js";

import BfIcon from "@/lib/primitives/BfIcon.vue";

// The nav's overflow: sections visited less often, behind one ⋯ slot. The
// menu floats over the page (never pushes it) and closes on navigation,
// Escape or a click elsewhere. Desktop opens it downward, the dock upward.
export interface NavEntry {
  to: string;
  key: string;
  icon: string;
  badge: number;
}

const props = defineProps<{
  items: NavEntry[];
  /** One of these is the current page: the slot wears the active colour. */
  active: boolean;
  placement: "down" | "up";
  size: number;
}>();

const { t } = useI18n();
const route = useRoute();
const open = ref(false);
const root = ref<HTMLElement | null>(null);
const button = ref<HTMLButtonElement | null>(null);
const menuId = useId();

const badge = computed(() =>
  props.items.reduce((sum, item) => sum + item.badge, 0),
);

function isCurrent(item: NavEntry): boolean {
  return route.path === item.to || route.path.startsWith(`${item.to}/`);
}

function close(refocus = false): void {
  open.value = false;
  if (refocus) button.value?.focus();
}

function onPointerDown(event: PointerEvent): void {
  if (!root.value?.contains(event.target as Node)) close();
}
function onKey(event: KeyboardEvent): void {
  if (event.key === "Escape") close(true);
}

watch(open, (isOpen) => {
  if (isOpen) {
    document.addEventListener("pointerdown", onPointerDown, true);
    document.addEventListener("keydown", onKey);
  } else {
    document.removeEventListener("pointerdown", onPointerDown, true);
    document.removeEventListener("keydown", onKey);
  }
});
watch(
  () => route.path,
  () => close(),
);
onScopeDispose(() => close());
</script>

<template>
  <div ref="root" class="more" :class="placement">
    <button
      ref="button"
      type="button"
      class="more-btn"
      :class="{ active, open, 'bf-tip-bottom': placement === 'down' }"
      :aria-label="t('nav.more')"
      :aria-expanded="open"
      :aria-controls="menuId"
      :title="placement === 'up' ? t('nav.more') : undefined"
      :data-bf-tip="placement === 'down' && !open ? t('nav.more') : undefined"
      @click="open = !open"
    >
      <BfIcon :path="mdiDotsHorizontal" :size="size" />
      <span v-if="badge > 0" class="badge bf-metric">{{ badge }}</span>
    </button>
    <ul v-if="open" :id="menuId" class="menu">
      <li v-for="item in items" :key="item.to">
        <RouterLink
          :to="item.to"
          class="entry"
          :class="{ current: isCurrent(item) }"
          :aria-current="isCurrent(item) ? 'page' : undefined"
        >
          <BfIcon :path="item.icon" :size="18" />
          <span class="label">{{ t(item.key) }}</span>
          <span v-if="item.badge > 0" class="count bf-metric">{{
            item.badge
          }}</span>
        </RouterLink>
      </li>
    </ul>
  </div>
</template>

<style scoped>
.more {
  position: relative;
  z-index: 1;
  display: flex;
}
.more-btn {
  position: relative;
  display: flex;
  align-items: center;
  justify-content: center;
  width: var(--more-w);
  height: var(--more-h);
  padding: 0;
  border: 0;
  border-radius: var(--bf-radius-pill);
  background: transparent;
  color: var(--bf-ink-muted);
  cursor: pointer;
  transition: color var(--bf-dur-150);
}
.more-btn:hover,
.more-btn.open {
  color: var(--bf-ink);
}
.more-btn.active {
  color: var(--bf-brand);
}
.badge {
  position: absolute;
  top: 0.15rem;
  right: 0.45rem;
  min-width: 1rem;
  height: 1rem;
  padding: 0 0.28rem;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: var(--bf-radius-pill);
  background: var(--bf-brand);
  color: var(--bf-bg);
  font-size: 0.58rem;
  font-weight: 700;
  line-height: 1;
  pointer-events: none;
}
.menu {
  position: absolute;
  right: -0.28rem;
  min-width: 13rem;
  margin: 0;
  padding: 0.35rem;
  list-style: none;
  border: 1px solid var(--bf-line);
  border-radius: var(--bf-radius-card);
  background: var(--bf-surface-raised);
  box-shadow: var(--bf-shadow-lift);
  animation: more-in var(--bf-dur-150) var(--bf-ease-spring) both;
}
.down .menu {
  top: calc(100% + 0.6rem);
  transform-origin: top right;
}
.up .menu {
  bottom: calc(100% + 0.75rem);
  transform-origin: bottom right;
}
@keyframes more-in {
  from {
    opacity: 0;
    transform: scale(0.96);
  }
  to {
    opacity: 1;
    transform: none;
  }
}
.entry {
  display: flex;
  align-items: center;
  gap: 0.7rem;
  padding: 0.55rem 0.7rem;
  border-radius: var(--bf-radius-ctl);
  text-decoration: none;
  color: var(--bf-ink-secondary);
  font-size: 0.85rem;
  transition:
    color var(--bf-dur-150),
    background-color var(--bf-dur-150);
}
.entry:hover {
  color: var(--bf-ink);
  background: var(--bf-surface);
}
.entry.current {
  color: var(--bf-brand);
  background: var(--bf-brand-tint);
}
.label {
  flex: 1;
}
.count {
  font-size: 0.7rem;
  color: var(--bf-ink-muted);
}
</style>
