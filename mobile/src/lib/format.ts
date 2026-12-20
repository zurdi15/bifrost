/** "1.4 GB" with the phone's locale. */
export function bytes(value: number | null | undefined, locale: string): string {
  if (value === null || value === undefined) return '—';
  const units = ['B', 'KB', 'MB', 'GB', 'TB', 'PB'];
  let n = value;
  let unit = 0;
  while (n >= 1024 && unit < units.length - 1) {
    n /= 1024;
    unit += 1;
  }
  return `${new Intl.NumberFormat(locale, { maximumFractionDigits: n < 10 && unit > 0 ? 1 : 0 }).format(n)} ${units[unit]}`;
}

export function pct(value: number | null | undefined, locale: string): string {
  if (value === null || value === undefined) return '—';
  return `${new Intl.NumberFormat(locale, { maximumFractionDigits: 0 }).format(value)} %`;
}

export function uptime(bootTs: number | null | undefined, nowMs = Date.now()): string {
  if (!bootTs) return '—';
  const s = Math.max(0, Math.floor(nowMs / 1000 - bootTs));
  const d = Math.floor(s / 86_400);
  const h = Math.floor((s % 86_400) / 3600);
  const m = Math.floor((s % 3600) / 60);
  return d ? `${d}d ${h}h` : h ? `${h}h ${m}m` : `${m}m`;
}

/** "k3s-1 · 12:04" style subtitle: the non-empty parts. */
export function joinParts(...parts: (string | null | undefined | false)[]): string {
  return parts.filter(Boolean).join(' · ');
}
