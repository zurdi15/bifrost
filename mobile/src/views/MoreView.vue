<script setup lang="ts">
import {
  Activity,
  Boxes,
  Clock,
  GitPullRequestArrow,
  HardDrive,
  Network,
  Plus,
  Route,
  Settings,
} from '@lucide/vue';
import { AuListRow } from 'audhumla';
import type { Component } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRouter } from 'vue-router';

/** Everything the web has that does not fit in the bottom bar. */
const { t } = useI18n();
const router = useRouter();
const SECTIONS: { to: string; key: string; icon: Component }[] = [
  { to: '/storage', key: 'storage', icon: HardDrive },
  { to: '/jobs', key: 'jobs', icon: Clock },
  { to: '/gateway', key: 'gateway', icon: Route },
  { to: '/network', key: 'network', icon: Network },
  { to: '/events', key: 'events', icon: Activity },
  { to: '/argo', key: 'argo', icon: GitPullRequestArrow },
  { to: '/services/new', key: 'newService', icon: Plus },
  { to: '/settings', key: 'settings', icon: Settings },
];
</script>

<template>
  <div class="grid grid-cols-[minmax(0,1fr)] gap-2 p-4">
    <AuListRow
      v-for="s in SECTIONS"
      :key="s.to"
      :label="t(`titles.${s.key}`)"
      :sublabel="t(`more.${s.key}`)"
      chevron
      @click="router.push(s.to)"
    >
      <template #leading
        ><component :is="s.icon ?? Boxes" class="size-5 text-ink-muted" aria-hidden="true"
      /></template>
    </AuListRow>
  </div>
</template>
