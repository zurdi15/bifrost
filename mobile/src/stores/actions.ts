import { confirm, toast } from 'audhumla';
import { defineStore } from 'pinia';
import { ref } from 'vue';

import { ApiError, OfflineError } from '../api/client';
import { hub } from '../api/hub';
import type { ActionFinal, ActionInfo } from '../api/types';
import { followAction } from '../api/ws';
import { i18n } from '../i18n';
import { native } from '../native';

export interface RunRequest {
  /** What the confirmation asks ("¿Reiniciar romm?"). */
  question: string;
  description?: string;
  /** The button: the verb ("Reiniciar"). */
  confirmLabel: string;
  destructive?: boolean;
  /** Says it all: no confirmation sheet (the user already chose in a sheet of its own). */
  skipConfirm?: boolean;
  submit: () => Promise<ActionInfo>;
}

export interface RunOutcome {
  action: ActionInfo | null;
  final: ActionFinal | null;
  log: string;
}

export const useActions = defineStore('actions', () => {
  const running = ref<Set<string>>(new Set());
  const lastLog = ref<{ label: string; log: string } | null>(null);
  const t = i18n.global.t;

  /** Every write: confirm → fingerprint → hub → follow to the end → toast. */
  async function run(key: string, req: RunRequest): Promise<RunOutcome | null> {
    if (running.value.has(key)) return null;
    if (!req.skipConfirm) {
      const ok = await confirm({
        title: req.question,
        description: req.description,
        confirmLabel: req.confirmLabel,
        cancelLabel: t('common.cancel'),
        tone: req.destructive ? 'danger' : 'default',
      });
      if (!ok) return null;
    }
    const auth = await native.authenticate({ title: req.confirmLabel, subtitle: req.question });
    if (!auth.ok) {
      if (auth.error)
        toast({ title: t('actions.authFailed'), description: auth.error, tone: 'warning' });
      return null;
    }
    running.value = new Set(running.value).add(key);
    let action: ActionInfo | null = null;
    let log = '';
    try {
      action = await req.submit();
      toast({
        id: `action-${action.id}`,
        title: action.label,
        description: t('actions.running'),
        tone: 'info',
        duration: Infinity,
      });
      const follow = followAction(action.id, (chunk) => (log += chunk));
      let final = await follow.done;
      // The socket can drop (the phone slept): the hub still knows how it ended.
      if (!final) {
        const fresh = await hub.getAction(action.id).catch(() => null);
        if (fresh) final = { status: fresh.status, error: fresh.error, result: fresh.result };
      }
      report(action, final, log);
      return { action, final, log };
    } catch (error) {
      const description =
        error instanceof OfflineError
          ? t('errors.offline')
          : error instanceof ApiError
            ? error.detail
            : String(error);
      toast({ title: t('actions.refused'), description, tone: 'danger' });
      return { action, final: null, log };
    } finally {
      const next = new Set(running.value);
      next.delete(key);
      running.value = next;
    }
  }

  function report(action: ActionInfo, final: ActionFinal | null, log: string) {
    const id = `action-${action.id}`;
    if (final?.status === 'succeeded') {
      toast({ id, title: action.label, description: t('actions.done'), tone: 'success' });
      return;
    }
    if (!final || final.status === 'queued' || final.status === 'running') {
      toast({ id, title: action.label, description: t('actions.stillRunning'), tone: 'info' });
      return;
    }
    lastLog.value = { label: action.label, log };
    toast({
      id,
      title: action.label,
      description: final.error ?? t(`actions.status.${final.status}`),
      tone: 'danger',
      action: log
        ? {
            label: t('actions.viewLog'),
            onClick: () => (lastLog.value = { label: action.label, log }),
          }
        : undefined,
    });
  }

  return { running, lastLog, run };
});
