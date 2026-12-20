import { computed } from 'vue';
import { createI18n } from 'vue-i18n';

import en from './en';
import es from './es';

export type Locale = 'es' | 'en';

const KEY = 'bf-locale';

function initial(): Locale {
  const saved = typeof localStorage !== 'undefined' ? localStorage.getItem(KEY) : null;
  if (saved === 'es' || saved === 'en') return saved;
  return typeof navigator !== 'undefined' && navigator.language.toLowerCase().startsWith('en')
    ? 'en'
    : 'es';
}

export const i18n = createI18n({
  legacy: false,
  locale: initial(),
  fallbackLocale: 'es',
  messages: { es, en },
});

export const locale = computed<Locale>(() => i18n.global.locale.value as Locale);

export function setLocale(next: Locale): void {
  i18n.global.locale.value = next;
  localStorage.setItem(KEY, next);
  document.documentElement.lang = next;
}
