/** The operator key (control plane, docs/control-plane.md) lives in
 * sessionStorage: asked once per tab, gone when the tab closes. Kept in its
 * own module so the API client can attach it without importing a store. */

const STORAGE_KEY = 'bf-operator';
export const OPERATOR_HEADER = 'X-Bifrost-Operator';

export function getOperatorKey(): string | null {
  try {
    return sessionStorage.getItem(STORAGE_KEY);
  } catch {
    return null;
  }
}

export function setOperatorKey(key: string | null): void {
  try {
    if (key) sessionStorage.setItem(STORAGE_KEY, key);
    else sessionStorage.removeItem(STORAGE_KEY);
  } catch {
    /* private mode / storage blocked: the key just lives in memory-less calls */
  }
}

/** Header map to spread into a fetch: empty when no key is stored. */
export function operatorHeaders(): Record<string, string> {
  const key = getOperatorKey();
  return key ? { [OPERATOR_HEADER]: key } : {};
}
