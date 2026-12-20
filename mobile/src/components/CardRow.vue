<script setup lang="ts">
import { AuChip, AuListRow, AuStatusDot } from 'audhumla';
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRouter } from 'vue-router';

import type { ContainerInfo } from '../api/types';
import {
  cardChips,
  cardName,
  cardStatus,
  cardSubtitle,
  faviconPath,
  STATUS_TONE,
} from '../domain/cards';
import { drawerPath, targetFor } from '../utils/targets';
import ServiceIcon from './ServiceIcon.vue';

/** A service or machine of the Panel, as the web's card says it, in one row. */
const props = defineProps<{ card: ContainerInfo }>();
const { t } = useI18n();
const router = useRouter();

const status = computed(() => cardStatus(props.card));
const machine = computed(() => props.card.source === 'node' || props.card.source === 'endpoint');
const subtitle = computed(() =>
  machine.value
    ? (props.card.meta.url ?? '').replace(/^https?:\/\//, '')
    : cardSubtitle(props.card, (reason) =>
        reason ? t('panel.staleReason', { reason }) : t('panel.stale'),
      ),
);
const chips = computed(() => cardChips(props.card));

function open() {
  if (machine.value) {
    void router.push(`/nodes/${props.card.node_uuid}`);
    return;
  }
  const target = targetFor(props.card);
  if (target) void router.push(drawerPath(target));
}
</script>

<template>
  <AuListRow
    :label="cardName(card)"
    :sublabel="subtitle"
    chevron
    :class="card.meta.hide ? 'opacity-60' : undefined"
    @click="open"
  >
    <template #leading>
      <span class="relative">
        <ServiceIcon
          :name="cardName(card)"
          :icon="card.meta.icon"
          :image="card.image"
          :favicon="faviconPath(card)"
          :auto="card.source !== 'node'"
        />
        <AuStatusDot
          :tone="STATUS_TONE[status]"
          :live="status === 'pending'"
          :label="t(`panel.status.${status}`)"
          class="absolute -end-0.5 -bottom-0.5 ring-2 ring-surface"
        />
      </span>
    </template>
    <span v-if="chips.length" class="mt-1.5 flex flex-wrap gap-1">
      <AuChip v-for="chip in chips" :key="chip.key" size="sm" :tone="chip.tone" class="au-metric">
        {{ chip.i18n ? t(chip.text, chip.i18n) : chip.text }}
      </AuChip>
    </span>
  </AuListRow>
</template>
