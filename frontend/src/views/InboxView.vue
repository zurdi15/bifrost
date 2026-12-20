<script setup lang="ts">
import { computed, onMounted, onScopeDispose, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute, useRouter } from "vue-router";
import {
  mdiAlertOutline,
  mdiArchiveArrowDownOutline,
  mdiCheckCircleOutline,
  mdiCloseCircleOutline,
  mdiHelpCircleOutline,
  mdiInformationOutline,
} from "@mdi/js";

import { api } from "@/api/client";
import type {
  HubAction,
  NotificationDelivery,
  NotificationItem,
} from "@/api/types";
import BfButton from "@/lib/primitives/BfButton.vue";
import BfChip from "@/lib/primitives/BfChip.vue";
import BfIcon from "@/lib/primitives/BfIcon.vue";
import { useControlStore } from "@/stores/control";
import { useLiveStore } from "@/stores/live";
import {
  INBOX_FILTERS,
  type InboxFilter,
  useNotificationsStore,
} from "@/stores/notifications";
import { formatClock, formatRelative } from "@/utils/format";

// The hub's inbox (docs/notifications.md, F16): every notification a rule
// recorded, whoever produced it. Rows expand in place; /inbox/:id opens one.
const { t, locale } = useI18n();
const route = useRoute();
const router = useRouter();
const inbox = useNotificationsStore();
const live = useLiveStore();
const control = useControlStore();

const GLYPH: Record<string, { icon: string; tone: string }> = {
  ok: { icon: mdiCheckCircleOutline, tone: "up" },
  fail: { icon: mdiCloseCircleOutline, tone: "down" },
  warn: { icon: mdiAlertOutline, tone: "warn" },
  ask: { icon: mdiHelpCircleOutline, tone: "brand" },
  info: { icon: mdiInformationOutline, tone: "muted" },
};
const glyph = (status: string) => GLYPH[status] ?? GLYPH.info;

const now = ref(Math.floor(Date.now() / 1000));
const tick = setInterval(
  () => (now.value = Math.floor(Date.now() / 1000)),
  60_000,
);
onScopeDispose(() => clearInterval(tick));

const openId = ref<number | null>(null);
const deliveries = ref<Record<number, NotificationDelivery[]>>({});
const confirming = ref<string | null>(null);

onMounted(async () => {
  await inbox.load();
  void inbox.refreshUnread();
  await openFromRoute();
});

async function openFromRoute(): Promise<void> {
  const id = Number(route.params.id);
  // Already open: open() itself rewrote the URL, which lands back here.
  if (!Number.isInteger(id) || id <= 0 || openId.value === id) return;
  if (!inbox.items.some((i) => i.id === id)) {
    try {
      const { deliveries: found, ...item } = await api.notification(id);
      inbox.items = [item, ...inbox.items].sort((a, b) => b.id - a.id);
      deliveries.value = { ...deliveries.value, [id]: found };
    } catch {
      return; // gone (retention) or never existed: just the list
    }
  }
  await open(id, false);
}
watch(() => route.params.id, openFromRoute);

async function open(id: number, push = true): Promise<void> {
  if (openId.value === id) {
    openId.value = null;
    confirming.value = null;
    if (push) void router.replace("/inbox");
    return;
  }
  openId.value = id;
  confirming.value = null;
  if (push) void router.replace(`/inbox/${id}`);
  void inbox.markRead([id]);
  try {
    const detail = await api.notification(id);
    deliveries.value = { ...deliveries.value, [id]: detail.deliveries };
  } catch {
    /* deliveries are a detail */
  }
}

function setFilter(next: InboxFilter): void {
  openId.value = null;
  void inbox.setFilter(next);
}
function toggleUnread(): void {
  openId.value = null;
  void inbox.setFilter(inbox.filter, !inbox.unreadOnly);
}

async function runAction(
  item: NotificationItem,
  action: HubAction,
): Promise<void> {
  const key = `${item.id}:${action.id}`;
  if (action.destructive && confirming.value !== key) {
    confirming.value = key;
    return;
  }
  confirming.value = null;
  await control.run(
    action.kind,
    action.target,
    `${action.label} · ${item.title}`,
    action.params,
  );
}

/** Links inside the hub open in-app; anything else in a new tab. */
function internalPath(url: string): string | null {
  try {
    const parsed = new URL(url, location.origin);
    return parsed.origin === location.origin
      ? parsed.pathname + parsed.search + parsed.hash
      : null;
  } catch {
    return null;
  }
}

interface Group {
  day: string;
  rows: NotificationItem[];
}
const groups = computed<Group[]>(() => {
  const today = new Date();
  const yesterday = new Date(today);
  yesterday.setDate(today.getDate() - 1);
  const label = (ts: number): string => {
    const d = new Date(ts * 1000);
    if (d.toDateString() === today.toDateString()) return t("events.today");
    if (d.toDateString() === yesterday.toDateString())
      return t("events.yesterday");
    return d.toLocaleDateString([], { dateStyle: "medium" });
  };
  const out: Group[] = [];
  for (const row of inbox.items) {
    const day = label(row.ts);
    const last = out[out.length - 1];
    if (last && last.day === day) last.rows.push(row);
    else out.push({ day, rows: [row] });
  }
  return out;
});

const context = (item: NotificationItem): string =>
  [item.project, item.host].filter(Boolean).join(" · ");

const deliveryTone = (status: string): "up" | "warn" | "down" | "neutral" =>
  status === "sent"
    ? "up"
    : status === "failed" || status === "gone"
      ? "down"
      : status === "pending"
        ? "warn"
        : "neutral";
</script>

<template>
  <section class="inbox">
    <header class="section-head">
      <h2 class="title">{{ t("inbox.title") }}</h2>
      <BfChip v-if="live.connection === 'live'" tone="up" mono>{{
        t("events.live")
      }}</BfChip>
      <span class="spacer" />
      <span class="segmented" role="group" :aria-label="t('inbox.filter')">
        <button
          v-for="f in INBOX_FILTERS"
          :key="f"
          type="button"
          class="seg"
          :class="{ on: inbox.filter === f }"
          :aria-pressed="inbox.filter === f"
          @click="setFilter(f)"
        >
          {{ t(`inbox.filters.${f}`) }}
        </button>
      </span>
      <button
        type="button"
        class="seg toggle"
        :class="{ on: inbox.unreadOnly }"
        :aria-pressed="inbox.unreadOnly"
        @click="toggleUnread"
      >
        {{ t("inbox.unreadOnly") }}
        <span v-if="inbox.unread > 0" class="count bf-metric">{{
          inbox.unread
        }}</span>
      </button>
      <BfButton
        size="sm"
        :disabled="inbox.unread === 0"
        @click="inbox.markAllRead()"
      >
        {{ t("inbox.markAllRead") }}
      </BfButton>
    </header>

    <p v-if="inbox.loaded && inbox.items.length === 0" class="empty">
      {{ inbox.unreadOnly ? t("inbox.emptyUnread") : t("inbox.empty") }}
    </p>

    <div v-for="group in groups" :key="group.day" class="group">
      <h3 class="day">{{ group.day }}</h3>
      <ul class="list">
        <li
          v-for="item in group.rows"
          :key="item.id"
          class="row"
          :class="[
            `status-${item.status}`,
            { unread: item.read_at === null, open: openId === item.id },
          ]"
        >
          <button
            type="button"
            class="head"
            :aria-expanded="openId === item.id"
            @click="open(item.id)"
          >
            <span
              class="glyph"
              :class="`tone-${glyph(item.status).tone}`"
              :aria-label="t(`inbox.status.${item.status}`)"
            >
              <BfIcon :path="glyph(item.status).icon" :size="17" />
            </span>
            <span class="main">
              <span class="row-title">{{ item.title }}</span>
              <span v-if="context(item)" class="context bf-metric">{{
                context(item)
              }}</span>
            </span>
            <time
              class="when bf-metric"
              :datetime="new Date(item.ts * 1000).toISOString()"
              :title="formatClock(item.ts)"
            >
              {{ formatRelative(item.ts, now, String(locale)) }}
            </time>
            <span
              v-if="item.read_at === null"
              class="unread-mark"
              :aria-label="t('inbox.unread')"
            />
          </button>

          <div v-if="openId === item.id" class="detail bf-rise-in">
            <p v-if="item.body" class="body">{{ item.body }}</p>
            <p v-if="item.url" class="link-line">
              <RouterLink
                v-if="internalPath(item.url)"
                :to="internalPath(item.url)!"
                class="link"
              >
                {{ t("inbox.open") }}
              </RouterLink>
              <a
                v-else
                :href="item.url"
                target="_blank"
                rel="noopener noreferrer"
                class="link bf-metric"
              >
                {{ item.url }}
              </a>
            </p>
            <div
              v-if="item.actions.length > 0 && control.mode !== 'off'"
              class="actions"
            >
              <BfButton
                v-for="action in item.actions"
                :key="action.id"
                size="sm"
                :variant="
                  confirming === `${item.id}:${action.id}` ? 'primary' : 'ghost'
                "
                @click="runAction(item, action)"
              >
                {{
                  confirming === `${item.id}:${action.id}`
                    ? t("inbox.confirm", { action: action.label })
                    : action.label
                }}
              </BfButton>
            </div>
            <div class="foot">
              <span class="meta bf-metric"
                >{{ item.topic }} · {{ formatClock(item.ts) }}</span
              >
              <span class="deliveries">
                <BfChip
                  v-for="d in deliveries[item.id] ?? []"
                  :key="`${d.channel}:${d.target}`"
                  :tone="deliveryTone(d.status)"
                  mono
                  :data-bf-tip="d.last_error ?? undefined"
                >
                  {{ d.channel }} ·
                  {{ t(`inbox.delivery.${d.status}`, d.status) }}
                </BfChip>
              </span>
              <span class="spacer" />
              <BfButton
                size="sm"
                :aria-label="t('inbox.archive')"
                @click="inbox.archive(item.id)"
              >
                <BfIcon :path="mdiArchiveArrowDownOutline" :size="14" />
                {{ t("inbox.archive") }}
              </BfButton>
            </div>
          </div>
        </li>
      </ul>
    </div>

    <div v-if="inbox.hasMore" class="more">
      <BfButton size="sm" :disabled="inbox.loading" @click="inbox.loadMore()">{{
        t("inbox.more")
      }}</BfButton>
    </div>
  </section>
</template>

<style scoped>
.section-head {
  display: flex;
  align-items: center;
  gap: 0.6rem;
  margin: 1rem 0 1.1rem;
  flex-wrap: wrap;
}
.title {
  margin: 0;
  font-size: 0.85rem;
  font-weight: 650;
  text-transform: uppercase;
  letter-spacing: 0.14em;
  color: var(--bf-ink-secondary);
}
.spacer {
  flex: 1;
}
.segmented {
  display: inline-flex;
  padding: 0.15rem;
  gap: 0.1rem;
  border: 1px solid var(--bf-line);
  border-radius: var(--bf-radius-pill);
}
.seg {
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  padding: 0.2rem 0.65rem;
  border: 1px solid transparent;
  border-radius: var(--bf-radius-pill);
  background: transparent;
  color: var(--bf-ink-faint);
  font: inherit;
  font-size: 0.7rem;
  font-weight: 600;
  cursor: pointer;
  transition:
    color var(--bf-dur-150),
    background-color var(--bf-dur-150);
}
.seg:hover {
  color: var(--bf-ink);
}
.seg.on {
  color: var(--bf-brand);
  background: var(--bf-brand-tint);
}
.toggle {
  border-color: var(--bf-line);
}
.toggle.on {
  border-color: transparent;
}
.count {
  font-size: 0.62rem;
  color: var(--bf-ink-secondary);
}
.empty {
  color: var(--bf-ink-muted);
  padding: 2.5rem 0;
  text-align: center;
}
.group {
  margin-bottom: 1.2rem;
}
.day {
  margin: 0 0 0.4rem;
  font-size: 0.68rem;
  font-weight: 650;
  text-transform: uppercase;
  letter-spacing: 0.12em;
  color: var(--bf-ink-faint);
}
.list {
  list-style: none;
  margin: 0;
  padding: 0;
  border: 1px solid var(--bf-line);
  border-radius: var(--bf-radius-card);
  background: var(--bf-surface);
  overflow: hidden;
}
.row {
  border-bottom: 1px solid var(--bf-line);
  border-left: 2px solid transparent;
}
.row:last-child {
  border-bottom: 0;
}
/* Alerts wear a stripe; the glyph and its label say it too. */
.row.status-fail {
  border-left-color: var(--bf-status-down);
}
.row.status-warn,
.row.status-ask {
  border-left-color: var(--bf-status-warn);
}
.head {
  display: flex;
  align-items: center;
  gap: 0.7rem;
  width: 100%;
  padding: 0.55rem 0.85rem 0.55rem 0.75rem;
  border: 0;
  background: transparent;
  font: inherit;
  text-align: left;
  color: inherit;
  cursor: pointer;
}
.head:hover {
  background: var(--bf-surface-raised);
}
.glyph {
  flex: none;
  display: inline-flex;
}
.tone-up {
  color: var(--bf-status-up);
}
.tone-down {
  color: var(--bf-status-down);
}
.tone-warn {
  color: var(--bf-status-warn);
}
.tone-brand {
  color: var(--bf-brand);
}
.tone-muted {
  color: var(--bf-ink-muted);
}
.main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 0.1rem;
}
.row-title {
  font-size: 0.85rem;
  color: var(--bf-ink-secondary);
  overflow-wrap: anywhere;
}
.row.unread .row-title {
  color: var(--bf-ink-strong);
  font-weight: 600;
}
.context {
  font-size: 0.7rem;
  color: var(--bf-ink-muted);
}
.when {
  flex: none;
  font-size: 0.7rem;
  color: var(--bf-ink-muted);
}
.unread-mark {
  flex: none;
  width: 7px;
  height: 7px;
  border-radius: var(--bf-radius-pill);
  background: var(--bf-brand);
}
.detail {
  padding: 0 0.85rem 0.75rem 2.6rem;
  display: flex;
  flex-direction: column;
  gap: 0.55rem;
}
.body {
  margin: 0;
  font-size: 0.8rem;
  color: var(--bf-ink);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.link-line {
  margin: 0;
  font-size: 0.75rem;
}
.link {
  color: var(--bf-brand);
  text-decoration: none;
  overflow-wrap: anywhere;
}
.link:hover {
  color: var(--bf-brand-hover);
}
.actions {
  display: flex;
  gap: 0.4rem;
  flex-wrap: wrap;
}
.foot {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  flex-wrap: wrap;
}
.meta {
  font-size: 0.66rem;
  color: var(--bf-ink-faint);
}
.deliveries {
  display: inline-flex;
  gap: 0.3rem;
  flex-wrap: wrap;
}
.more {
  display: flex;
  justify-content: center;
  margin: 0.5rem 0 1.5rem;
}
</style>
