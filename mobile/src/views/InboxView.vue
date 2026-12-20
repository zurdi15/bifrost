<script setup lang="ts">
import { Archive, Bell, Check, CheckCheck } from '@lucide/vue';
import {
  AuButton,
  AuEmptyState,
  AuIconButton,
  AuListRow,
  AuPullToRefresh,
  AuRelativeTime,
  AuSegmented,
  AuSkeleton,
  AuStatusDot,
  toast,
  type AuSegmentedItem,
} from 'audhumla';
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRouter } from 'vue-router';

import DayHeading from '../components/DayHeading.vue';
import NotificationSheet from '../components/NotificationSheet.vue';
import OfflineNote from '../components/OfflineNote.vue';
import { groupByDay, toneOf, type InboxFilter } from '../domain/inbox';
import { joinParts } from '../lib/format';
import { useInbox } from '../stores/inbox';

const props = defineProps<{ id: number | null; action: string | null }>();
const { t } = useI18n();
const inbox = useInbox();
const router = useRouter();

const filters = computed<AuSegmentedItem<InboxFilter>[]>(() =>
  (['all', 'alerts', 'deploys', 'agents'] as const).map((value) => ({
    value,
    label: t(`inbox.filters.${value}`),
  })),
);
const groups = computed(() => groupByDay(inbox.visible));
const firstLoad = computed(() => inbox.loading && !inbox.items.length);

function openItem(id: number) {
  void router.push(`/inbox/${id}`);
}

async function archive(id: number) {
  await inbox.archive(id);
  toast({
    id: `archived-${id}`,
    title: t('inbox.archived'),
    tone: 'neutral',
    action: { label: t('inbox.undo'), onClick: () => void inbox.unarchive(id) },
  });
}
</script>

<template>
  <AuPullToRefresh
    class="h-[calc(100dvh-var(--au-dock-height)-3.5rem-env(safe-area-inset-top))]"
    @refresh="inbox.load"
  >
    <div class="grid grid-cols-[minmax(0,1fr)] gap-3 px-4 pt-3">
      <OfflineNote v-if="inbox.offline" :fetched-at="inbox.fetchedAt" />
      <AuSegmented
        v-model="inbox.filter"
        :items="filters"
        :label="t('inbox.filterLabel')"
        size="sm"
        class="max-w-full justify-self-start overflow-x-auto"
      />
    </div>

    <div v-if="firstLoad" class="grid grid-cols-[minmax(0,1fr)] gap-2 p-4">
      <AuSkeleton v-for="n in 6" :key="n" class="h-16" />
    </div>
    <AuEmptyState
      v-else-if="!groups.length"
      :icon="Bell"
      :title="t('inbox.empty')"
      :description="t('inbox.emptyHint')"
      class="py-16"
    />
    <template v-else>
      <section v-for="group in groups" :key="group.day">
        <DayHeading :day="group.day" />
        <div class="grid grid-cols-[minmax(0,1fr)] gap-2 px-4">
          <AuListRow
            v-for="item in group.items"
            :key="item.id"
            :label="item.title"
            :sublabel="joinParts(item.project, item.host) || undefined"
            :leading-action="
              item.read_at
                ? undefined
                : {
                    label: t('inbox.markRead'),
                    icon: Check,
                    tone: 'accent',
                    onAction: () => inbox.markRead([item.id]),
                  }
            "
            :trailing-action="{
              label: t('inbox.archive'),
              icon: Archive,
              tone: 'neutral',
              onAction: () => archive(item.id),
            }"
            :class="item.read_at ? 'opacity-75' : undefined"
            @click="openItem(item.id)"
          >
            <template #leading>
              <AuStatusDot
                :tone="toneOf(item.status)"
                :label="t(`status.${item.status}`, item.status)"
              />
            </template>
            <template #trailing>
              <span class="flex flex-col items-end gap-1 text-xs text-ink-muted">
                <AuRelativeTime :value="item.ts * 1000" />
                <AuStatusDot
                  v-if="!item.read_at"
                  tone="accent"
                  size="sm"
                  :label="t('inbox.unread')"
                />
              </span>
            </template>
          </AuListRow>
        </div>
      </section>
      <div v-if="inbox.nextBefore !== null" class="grid place-items-center p-4">
        <AuButton variant="ghost" :loading="inbox.loadingMore" @click="inbox.loadMore">{{
          t('common.loadMore')
        }}</AuButton>
      </div>
    </template>
  </AuPullToRefresh>
  <Teleport defer to="#header-actions">
    <AuIconButton
      :icon="CheckCheck"
      :label="t('inbox.markAllRead')"
      variant="ghost"
      :disabled="!inbox.unread"
      @click="inbox.markAllRead"
    />
  </Teleport>
  <NotificationSheet :id="props.id" :action="props.action" @close="router.replace('/inbox')" />
</template>
