import type { AuChipTone } from 'audhumla';

import type { ContainerInfo, NodeInfo } from '../api/types';
import { WEB_TONE } from '../lib/tones';
import { formatBytes } from '../utils/format';
import { argoLabel, argoQuiet, argoTone, formatDrift } from '../utils/gitops';
import { targetFor } from '../utils/targets';

/** A card's state in the web's node-status words (ContainerCard). */
export type CardStatus = 'online' | 'degraded' | 'pending' | 'disabled' | 'unknown' | 'offline';

export function cardStatus(card: ContainerInfo): CardStatus {
  if (card.stale) return 'unknown';
  if (card.health === 'unhealthy') return 'degraded';
  switch (card.state) {
    case 'running':
      return 'online';
    case 'restarting':
    case 'starting':
      return 'pending';
    case 'paused':
      return 'disabled';
    case 'unknown':
      return 'unknown';
    default:
      return 'offline';
  }
}

export const STATUS_TONE: Record<CardStatus, AuChipTone> = {
  online: 'success',
  degraded: 'warning',
  pending: 'warning',
  disabled: 'neutral',
  unknown: 'neutral',
  offline: 'danger',
};

export function cardName(card: ContainerInfo): string {
  return card.meta.name || card.name;
}

/** "romm:5.2.0" out of "ghcr.io/rommapp/romm:5.2.0@sha256:…". */
export function shortImage(card: ContainerInfo): string {
  const image = card.image ?? '';
  return image.split('/').pop()?.split('@')[0] ?? image;
}

/** "12.3% · 240 MB": pct for docker, millicores for k8s, bytes for both. */
export function usageText(card: ContainerInfo): string {
  const parts: string[] = [];
  if (card.cpu_pct !== null && card.cpu_pct !== undefined)
    parts.push(`${card.cpu_pct.toFixed(1)}%`);
  else if (card.cpu_millis !== null && card.cpu_millis !== undefined)
    parts.push(`${card.cpu_millis}m`);
  if (card.mem_bytes !== null && card.mem_bytes !== undefined)
    parts.push(formatBytes(card.mem_bytes, 0));
  return parts.join(' · ');
}

export interface CardChip {
  key: string;
  tone: AuChipTone;
  /** Literal text, or an i18n key with params when `i18n` is set. */
  text: string;
  i18n?: Record<string, unknown>;
}

/**
 * The quiet chips of a card: only what needs attention (the calm state shows nothing) —
 * an update, drift from Git, Argo not Synced+Healthy, a clone behind or edited by hand,
 * a live object that differs from its manifest.
 */
export function cardChips(card: ContainerInfo): CardChip[] {
  const out: CardChip[] = [];
  if (card.update) out.push({ key: 'update', tone: 'info', text: card.update });
  if (card.drift) out.push({ key: 'drift', tone: 'warning', text: formatDrift(card.drift) });
  if (card.argo && !argoQuiet(card.argo))
    out.push({ key: 'argo', tone: WEB_TONE[argoTone(card.argo)], text: argoLabel(card.argo) });
  const clone = card.clone;
  if (clone?.tracked && (clone.behind ?? 0) > 0)
    out.push({
      key: 'behind',
      tone: 'warning',
      text: 'panel.chips.behind',
      i18n: { n: clone.behind },
    });
  if (clone?.tracked && clone.dirty)
    out.push({
      key: 'dirty',
      tone: 'danger',
      text: 'panel.chips.dirty',
      i18n: { n: clone.changes ?? 0 },
    });
  if (card.drifted && argoQuiet(card.argo))
    out.push({ key: 'drifted', tone: 'warning', text: 'panel.chips.drifted', i18n: {} });
  return out;
}

/** The line under a card's name: why it is not fine, else its image and usage. */
export function cardSubtitle(
  card: ContainerInfo,
  staleText: (reason: string | null) => string,
): string {
  if (card.stale) return staleText(card.stale_reason ?? null);
  if (card.reason) return card.reason;
  return [shortImage(card), usageText(card)].filter(Boolean).join(' · ');
}

/** May this phone act on the card: a target, and for docker an agent that allows control. */
export function canAct(card: ContainerInfo, node: NodeInfo | null): boolean {
  if (!targetFor(card)) return false;
  if (card.source === 'k8s') return true;
  return !!node?.caps?.includes('docker.control');
}

/** The hub's favicon path for a card with a URL, tried when no icon matches its name. */
export function faviconPath(card: ContainerInfo): string | null {
  return card.meta.url ? `/api/v1/icons/service/${encodeURIComponent(card.id)}` : null;
}

/** The key service-meta overrides use: the card id's kind:namespace:name for k8s. */
export function metaKey(card: ContainerInfo): string {
  return card.source === 'k8s' ? card.id.split(':').slice(2).join(':') : card.name;
}
