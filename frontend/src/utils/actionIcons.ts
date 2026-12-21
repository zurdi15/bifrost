import type { Component } from 'vue';
import {
  CirclePause,
  CirclePlay,
  CircleStop,
  Download,
  GitCommitHorizontal,
  GitPullRequestArrow,
  OctagonX,
  Pause,
  Play,
  Power,
  RefreshCw,
  RotateCcw,
  Square,
  Trash2,
  Upload,
} from '@lucide/vue';

import type { ActionIcon } from '@/utils/targets';

/** The web's glyph for each action icon: the same Lucide glyph the app uses (mobile/src/lib/actionIcons.ts). */
export const ACTION_ICON: Record<ActionIcon, Component> = {
  play: Play,
  stop: Square,
  restart: RotateCcw,
  pause: Pause,
  pull: Download,
  kill: OctagonX,
  deploy: GitPullRequestArrow,
  commit: GitCommitHorizontal,
  recreate: Upload,
  refresh: RefreshCw,
  run: CirclePlay,
  suspend: CirclePause,
  delete: CircleStop,
  remove: Trash2,
  power: Power,
};
