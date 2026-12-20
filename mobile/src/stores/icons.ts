import { defineStore } from 'pinia';
import { reactive } from 'vue';

import { hub } from '../api/hub';
import { iconCandidates } from '../utils/autoIcon';

interface IconSubject {
  name: string;
  image?: string | null;
  meta?: { name?: string };
}

/**
 * Icons for services and bookmarks that set none, by name, from the hub's index (the web's
 * icon store): lookups batch into one request; null is a known miss, absent not asked yet.
 */
export const useIcons = defineStore('icons', () => {
  const resolved = reactive(new Map<string, string | null>());
  const queue = new Set<string>();
  let timer: ReturnType<typeof setTimeout> | null = null;

  async function flush() {
    timer = null;
    const names = [...queue];
    queue.clear();
    if (!names.length) return;
    try {
      const got = await hub.resolveIcons(names);
      for (const name of names) resolved.set(name, got[name] ?? null);
    } catch {
      // unset: the next ensure() asks again
    }
  }

  function ensure(subject: IconSubject) {
    for (const name of iconCandidates(subject)) if (!resolved.has(name)) queue.add(name);
    if (queue.size && timer === null) timer = setTimeout(() => void flush(), 50);
  }

  function iconFor(subject: IconSubject): string | null {
    for (const name of iconCandidates(subject)) {
      const hit = resolved.get(name);
      if (hit) return hit;
    }
    return null;
  }

  function isMiss(subject: IconSubject): boolean {
    return iconCandidates(subject).every((name) => resolved.get(name) === null);
  }

  return { ensure, iconFor, isMiss };
});
