import { useColorScheme } from 'audhumla';

/** Read before the first paint too, by the script in index.html. */
export const SCHEME_KEY = 'bf-scheme';

/**
 * Dark, light or the system's. Bifrost is dark until someone says otherwise, whatever the
 * system prefers: with nothing stored, "dark" is what gets stored.
 */
export function useScheme() {
  try {
    if (localStorage.getItem(SCHEME_KEY) === null) localStorage.setItem(SCHEME_KEY, 'dark');
  } catch {
    /* storage blocked: the theme follows the system for this visit */
  }
  return useColorScheme({ storageKey: SCHEME_KEY });
}
