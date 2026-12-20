import { useI18n } from 'vue-i18n';

import { hub } from '../api/hub';
import type { ActionInfo } from '../api/types';
import { useActions, type RunOutcome } from '../stores/actions';

export interface ActionRequest {
  kind: string;
  target: string;
  /** What it does, as the toast and the confirmation say it ("Reiniciar romm"). */
  label: string;
  params?: Record<string, unknown>;
  /** Ask first (and always the fingerprint). */
  confirm?: boolean;
  /** Said under the question. */
  note?: string;
  destructive?: boolean;
  /** Another endpoint that answers with an action (a file commit, an update batch). */
  submit?: () => Promise<ActionInfo>;
}

/** Every write of the ported screens: through the actions store, keyed by target and kind. */
export function useRunAction() {
  const actions = useActions();
  const { t } = useI18n();
  function run(req: ActionRequest): Promise<RunOutcome | null> {
    return actions.run(`${req.target}:${req.kind}`, {
      question: t('actions.ask', { label: req.label }),
      description: req.note,
      confirmLabel: req.label,
      destructive: req.destructive,
      skipConfirm: req.confirm === false,
      submit: req.submit ?? (() => hub.action(req.kind, req.target, req.params ?? {})),
    });
  }
  /** An action on this target is under way from this phone. */
  const busy = (target: string) => [...actions.running].some((key) => key.startsWith(`${target}:`));
  return { run, busy };
}
