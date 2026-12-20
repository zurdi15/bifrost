/**
 * What the app shows offline: the inbox and the last snapshot, in IndexedDB (one store,
 * key → JSON value). Without IndexedDB (tests) it is a Map for the session.
 */
const DB = 'bifrost';
const STORE = 'cache';

const memory = new Map<string, unknown>();
let opening: Promise<IDBDatabase | null> | null = null;

function database(): Promise<IDBDatabase | null> {
  if (typeof indexedDB === 'undefined') return Promise.resolve(null);
  opening ??= new Promise((resolve) => {
    const req = indexedDB.open(DB, 1);
    req.onupgradeneeded = () => req.result.createObjectStore(STORE);
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => resolve(null);
  });
  return opening;
}

export async function cacheGet<T>(key: string): Promise<T | null> {
  const db = await database();
  if (!db) return (memory.get(key) as T | undefined) ?? null;
  return new Promise((resolve) => {
    const req = db.transaction(STORE).objectStore(STORE).get(key);
    req.onsuccess = () => resolve((req.result as T | undefined) ?? null);
    req.onerror = () => resolve(null);
  });
}

export async function cacheSet(key: string, value: unknown): Promise<void> {
  const db = await database();
  if (!db) {
    memory.set(key, value);
    return;
  }
  await new Promise<void>((resolve) => {
    const tx = db.transaction(STORE, 'readwrite');
    // Plain JSON: Vue proxies do not survive structured clone.
    tx.objectStore(STORE).put(JSON.parse(JSON.stringify(value)), key);
    tx.oncomplete = () => resolve();
    tx.onerror = () => resolve();
  });
}

export async function cacheClear(): Promise<void> {
  memory.clear();
  const db = await database();
  if (!db) return;
  await new Promise<void>((resolve) => {
    const tx = db.transaction(STORE, 'readwrite');
    tx.objectStore(STORE).clear();
    tx.oncomplete = () => resolve();
    tx.onerror = () => resolve();
  });
}
