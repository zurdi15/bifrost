import { useI18n } from 'vue-i18n';

/**
 * The web's strings (`web.` in the app's messages), sentence-cased: the web writes its labels
 * in lower case, the app starts every label and sentence with a capital.
 */
export function useWebT() {
  const { t, te } = useI18n();
  const tw = (key: string, params: Record<string, unknown> = {}) => {
    const text = t(`web.${key}`, params);
    return text.charAt(0).toUpperCase() + text.slice(1);
  };
  const has = (key: string) => te(`web.${key}`);
  return { tw, has };
}
