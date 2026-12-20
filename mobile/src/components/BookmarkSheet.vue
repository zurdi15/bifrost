<script setup lang="ts">
import { AuAlert, AuButton, AuDialog, AuField, AuInput } from 'audhumla';
import { computed, reactive, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';

import { hub } from '../api/hub';
import type { BookmarkInfo } from '../api/types';

/** Create a bookmark, or edit or remove one made in the UI. */
const props = defineProps<{ open: boolean; bookmark: BookmarkInfo | null }>();
const emit = defineEmits<{ close: []; saved: [] }>();
const { t } = useI18n();

const form = reactive({ name: '', url: '', icon: '', group: '' });
const busy = ref(false);
const error = ref<string | null>(null);
const model = computed({
  get: () => props.open,
  set: (value) => !value && emit('close'),
});

watch(
  () => props.open,
  (open) => {
    if (!open) return;
    form.name = props.bookmark?.name ?? '';
    form.url = props.bookmark?.url ?? '';
    form.icon = props.bookmark?.icon ?? '';
    form.group = props.bookmark?.group ?? '';
    error.value = null;
  },
);

async function run(task: () => Promise<unknown>) {
  busy.value = true;
  error.value = null;
  try {
    await task();
    emit('saved');
    emit('close');
  } catch (e) {
    error.value = (e as Error).message;
  } finally {
    busy.value = false;
  }
}

function save() {
  if (!form.name.trim() || !form.url.trim()) return;
  void run(() =>
    props.bookmark
      ? hub.patchBookmark(props.bookmark.id, { ...form })
      : hub.createBookmark({ ...form }),
  );
}
function remove() {
  if (props.bookmark) void run(() => hub.deleteBookmark(props.bookmark!.id));
}
</script>

<template>
  <AuDialog
    v-model:open="model"
    :title="bookmark ? t('panel.editBookmarkTitle') : t('panel.addBookmark')"
    presentation="sheet"
  >
    <form id="bookmark-form" class="grid grid-cols-[minmax(0,1fr)] gap-3" @submit.prevent="save">
      <AuField :label="t('panel.fields.name')" required>
        <AuInput v-model="form.name" autocapitalize="sentences" />
      </AuField>
      <AuField :label="t('panel.fields.url')" required>
        <AuInput
          v-model="form.url"
          type="url"
          inputmode="url"
          autocapitalize="off"
          spellcheck="false"
        />
      </AuField>
      <AuField :label="t('panel.fields.group')">
        <AuInput v-model="form.group" />
      </AuField>
      <AuField :label="t('panel.fields.icon')" :hint="t('panel.fields.iconHint')">
        <AuInput v-model="form.icon" autocapitalize="off" spellcheck="false" />
      </AuField>
      <AuAlert v-if="error" tone="danger">{{ error }}</AuAlert>
    </form>
    <template #footer>
      <AuButton
        v-if="bookmark"
        variant="ghost"
        tone="danger"
        class="me-auto"
        :disabled="busy"
        @click="remove"
      >
        {{ t('common.delete') }}
      </AuButton>
      <AuButton
        type="submit"
        form="bookmark-form"
        :loading="busy"
        :disabled="!form.name.trim() || !form.url.trim()"
      >
        {{ t('common.save') }}
      </AuButton>
    </template>
  </AuDialog>
</template>
