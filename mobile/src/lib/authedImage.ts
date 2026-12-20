import { ref, watch, type Ref } from 'vue';

import { baseUrl, token } from '../api/client';

/**
 * Images the hub serves behind the login (favicons, portal icons): an <img> cannot send the
 * bearer, so they are fetched with it and shown from a blob URL, once per session.
 */
const cache = new Map<string, Promise<string | null>>();

function load(path: string): Promise<string | null> {
  let hit = cache.get(path);
  if (!hit) {
    hit = (async () => {
      try {
        const response = await fetch(`${baseUrl()}${path}`, {
          headers: token() ? { Authorization: `Bearer ${token()}` } : {},
        });
        if (!response.ok) return null;
        return URL.createObjectURL(await response.blob());
      } catch {
        cache.delete(path);
        return null;
      }
    })();
    cache.set(path, hit);
  }
  return hit;
}

/** Hub-relative paths ("/api/v1/…") go through the bearer; absolute URLs load as they are. */
export function useImageSrc(source: () => string | null | undefined): Ref<string | null> {
  const src = ref<string | null>(null);
  watch(
    source,
    async (value) => {
      if (!value) {
        src.value = null;
        return;
      }
      if (!value.startsWith('/')) {
        src.value = value;
        return;
      }
      src.value = null;
      const loaded = await load(value);
      if (source() === value) src.value = loaded;
    },
    { immediate: true },
  );
  return src;
}

export function isImageRef(icon: string | null | undefined): boolean {
  return !!icon && /^(https?:\/\/|\/)/.test(icon);
}
