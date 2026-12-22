<script setup lang="ts">
import { AuMenu, type AuMenuEntry } from 'audhumla';
import { computed, type Component } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRoute, useRouter } from 'vue-router';
import { Ellipsis } from '@lucide/vue';

import BfIcon from '@/lib/primitives/BfIcon.vue';

// The nav's overflow: sections visited less often, behind one ⋯ slot, in an
// AuMenu (floats, closes on Escape or a click elsewhere, a sheet on touch).
// Desktop opens it downward, the dock upward.
export interface NavEntry {
  to: string;
  key: string;
  icon: Component;
  badge: number;
}

const props = defineProps<{
  items: NavEntry[];
  /** One of these is the current page: the slot wears the active colour. */
  active: boolean;
  placement: 'down' | 'up';
  size: number;
}>();

const { t } = useI18n();
const route = useRoute();
const router = useRouter();

const badge = computed(() => props.items.reduce((sum, item) => sum + item.badge, 0));

function isCurrent(item: NavEntry): boolean {
  return route.path === item.to || route.path.startsWith(`${item.to}/`);
}

// The current page is the accent item, as the active slot is in the bar.
const entries = computed<AuMenuEntry[]>(() =>
  props.items.map((item) => ({
    label: t(item.key),
    icon: item.icon,
    tone: isCurrent(item) ? ('accent' as const) : ('default' as const),
    count: item.badge > 0 ? item.badge : undefined,
    onSelect: () => void router.push(item.to),
  })),
);
</script>

<template>
  <div class="more" :class="placement">
    <AuMenu
      :items="entries"
      :title="t('nav.more')"
      :side="placement === 'down' ? 'bottom' : 'top'"
      align="center"
    >
      <template #trigger>
        <button
          type="button"
          class="more-btn"
          :class="{ active, 'bf-tip-bottom': placement === 'down' }"
          :aria-label="t('nav.more')"
          :title="placement === 'up' ? t('nav.more') : undefined"
          :data-bf-tip="placement === 'down' ? t('nav.more') : undefined"
        >
          <BfIcon :icon="Ellipsis" :size="size" />
          <span v-if="badge > 0" class="badge bf-metric">{{ badge }}</span>
        </button>
      </template>
    </AuMenu>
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
.more-btn[aria-expanded='true'] {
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
</style>
