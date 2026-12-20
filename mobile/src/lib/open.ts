import { Browser } from '@capacitor/browser';

import { isAndroid } from '../native';

/** A link outside the app: the in-app browser on the phone, a new tab in the browser build. */
export async function openExternal(url: string): Promise<void> {
  if (isAndroid) await Browser.open({ url });
  else window.open(url, '_blank', 'noopener');
}
