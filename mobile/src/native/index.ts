import { Capacitor, registerPlugin } from '@capacitor/core';

import type { BifrostNative } from './types';
import { WebNative } from './web';

export * from './types';

export const isAndroid = Capacitor.getPlatform() === 'android';

export const native: BifrostNative = isAndroid
  ? registerPlugin<BifrostNative>('BifrostNative')
  : new WebNative();
