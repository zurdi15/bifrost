import { SystemBars, SystemBarsStyle } from '@capacitor/core';
import { COLOR_SCHEME_CHANGE, useColorScheme, type ColorSchemeChangeDetail } from 'audhumla';

import { isAndroid } from '../native';

/** Read before the first paint too, by the script in index.html. */
export const SCHEME_KEY = 'bf-scheme';

let barsFollow = false;

/** The clock and the battery have to show on whatever the app is painted with. */
function followBars() {
  if (barsFollow || !isAndroid) return;
  barsFollow = true;
  window.addEventListener(COLOR_SCHEME_CHANGE, (event) => {
    const { scheme } = (event as CustomEvent<ColorSchemeChangeDetail>).detail;
    void SystemBars.setStyle({
      style: scheme === 'light' ? SystemBarsStyle.Light : SystemBarsStyle.Dark,
    });
  });
}

/** Dark, light or the phone's. Dark until someone says otherwise, as on the web. */
export function useScheme() {
  followBars();
  if (localStorage.getItem(SCHEME_KEY) === null) localStorage.setItem(SCHEME_KEY, 'dark');
  return useColorScheme({ storageKey: SCHEME_KEY });
}
