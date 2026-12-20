import { computed } from 'vue';
import { createI18n } from 'vue-i18n';

import webEn from '../../../frontend/src/i18n/en.json';
import webEs from '../../../frontend/src/i18n/es.json';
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
  // The web's strings show placeholders like <name> as text, never as markup.
  warnHtmlMessage: false,
  // The web's strings ride along under `web.`: the screens ported from it say the same.
  messages: { es: { ...es, web: webEs }, en: { ...en, web: webEn } },
});

export const locale = computed<Locale>(() => i18n.global.locale.value as Locale);

export function setLocale(next: Locale): void {
  i18n.global.locale.value = next;
  localStorage.setItem(KEY, next);
  document.documentElement.lang = next;
}
