import {
  mdiCloseOctagonOutline,
  mdiDeleteOutline,
  mdiDownloadOutline,
  mdiPause,
  mdiPauseCircleOutline,
  mdiPlay,
  mdiPlayCircleOutline,
  mdiPower,
  mdiRestart,
  mdiSourceBranchSync,
  mdiSourceCommit,
  mdiStop,
  mdiSync,
  mdiTrashCanOutline,
  mdiUpdate,
} from '@mdi/js';

import type { ActionIcon } from '@/utils/targets';

/** The web's glyph for each action icon (the Android app maps the same names to its own). */
export const ACTION_ICON: Record<ActionIcon, string> = {
  play: mdiPlay,
  stop: mdiStop,
  restart: mdiRestart,
  pause: mdiPause,
  pull: mdiDownloadOutline,
  kill: mdiCloseOctagonOutline,
  deploy: mdiSourceBranchSync,
  commit: mdiSourceCommit,
  recreate: mdiUpdate,
  refresh: mdiSync,
  run: mdiPlayCircleOutline,
  suspend: mdiPauseCircleOutline,
  delete: mdiDeleteOutline,
  remove: mdiTrashCanOutline,
  power: mdiPower,
};
