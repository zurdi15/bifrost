import type { AuChipTone } from 'audhumla';

import type { Tone as WebTone } from '../utils/gitops';

/** The web's status vocabulary in Audhumla's tones. */
export const WEB_TONE: Record<WebTone, AuChipTone> = {
  up: 'success',
  warn: 'warning',
  degraded: 'warning',
  down: 'danger',
  unknown: 'neutral',
  neutral: 'neutral',
  brand: 'accent',
};
