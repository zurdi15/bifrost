import { App } from '@capacitor/app';

import { isAndroid } from './index';

export const SCHEME = 'dev.zurdi.bifrost';

export type DeepLink =
  | { kind: 'auth'; code: string | null; error: string | null }
  | { kind: 'notification'; id: number; action: string | null }
  | { kind: 'connect'; hub: string };

/** dev.zurdi.bifrost://auth?code= · ://notification/42?action=x · ://connect?hub=https://… */
export function parseLink(raw: string): DeepLink | null {
  let url: URL;
  try {
    url = new URL(raw);
  } catch {
    return null;
  }
  if (url.protocol !== `${SCHEME}:`) return null;
  // Custom schemes keep the "host" inside the pathname in some engines: read both.
  const path = `${url.host}${url.pathname}`.replace(/^\/+/, '');
  const [head, rest] = path.split('/', 2);
  if (head === 'auth') {
    return {
      kind: 'auth',
      code: url.searchParams.get('code'),
      error: url.searchParams.get('error'),
    };
  }
  if (head === 'notification' && rest && /^\d+$/.test(rest)) {
    return { kind: 'notification', id: Number(rest), action: url.searchParams.get('action') };
  }
  if (head === 'connect') {
    const hub = url.searchParams.get('hub');
    if (hub && /^https?:\/\//.test(hub)) return { kind: 'connect', hub };
  }
  return null;
}

/**
 * Every link the app is opened with: the one that launched it and the ones that arrive
 * while it runs. In a browser, `?link=<url>` on the page stands in for the launch link.
 */
export async function onDeepLink(handler: (link: DeepLink) => void): Promise<void> {
  const accept = (raw: string | undefined | null) => {
    const link = raw ? parseLink(raw) : null;
    if (link) handler(link);
  };
  if (isAndroid) {
    await App.addListener('appUrlOpen', (event) => accept(event.url));
    accept((await App.getLaunchUrl())?.url);
    return;
  }
  const params = new URLSearchParams(location.search);
  const raw = params.get('link');
  if (raw) {
    params.delete('link');
    const query = params.toString();
    history.replaceState(
      null,
      '',
      `${location.pathname}${query ? `?${query}` : ''}${location.hash}`,
    );
    accept(raw);
  }
}
