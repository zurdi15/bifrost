import type { EventInfo, WsEvent } from '@/api/types';
import { drawerPath } from '@/utils/targets';

// The hub's timeline, shared by the web's Events page and the app's: what a
// row is, which family it belongs to, and the one line that describes it.

export const FAMILIES = [
  'nodes',
  'containers',
  'k8s',
  'actions',
  'gitops',
  'updates',
  'backups',
  'disks',
  'endpoints',
  'tailnet',
  'other',
] as const;
export type Family = (typeof FAMILIES)[number];

export interface EventRow {
  key: string;
  ts: number;
  kind: string;
  severity: string;
  payload: Record<string, unknown>;
  family: Family;
}

/** The translator a description needs: vue-i18n's t and te, or a wrapper. */
export interface Translate {
  t: (key: string, params?: Record<string, unknown>) => string;
  te: (key: string) => boolean;
}

export function familyOf(kind: string): Family {
  if (kind.startsWith('node.')) return 'nodes';
  if (kind.startsWith('container')) return 'containers';
  if (kind.startsWith('image.') || kind.startsWith('updates.')) return 'updates';
  if (kind.startsWith('k8s.')) return 'k8s';
  if (kind.startsWith('action.')) return 'actions';
  if (kind.startsWith('gitops.')) return 'gitops';
  if (kind.startsWith('backup.')) return 'backups';
  if (kind.startsWith('disk.')) return 'disks';
  if (kind.startsWith('endpoint.')) return 'endpoints';
  if (kind.startsWith('tailnet.')) return 'tailnet';
  return 'other';
}

/** Same rule the hub uses to store severity (app/events.py), applied to live
 * frames the socket delivers without one. */
export function severityOf(topic: string, data: Record<string, unknown>): string {
  if (topic === 'node.status' && (data.status === 'offline' || data.status === 'degraded'))
    return 'warning';
  if (topic === 'k8s.cronjob.run' && !data.succeeded) return 'warning';
  if (topic === 'endpoint.status' && (data.ok === false || data.kind === 'cert')) return 'warning';
  if (topic === 'tailnet.device.offline' || topic === 'action.failed') return 'warning';
  if (
    topic === 'gitops.clone.dirty' ||
    topic === 'gitops.clone.behind' ||
    topic === 'backup.overdue'
  ) {
    return 'warning';
  }
  return 'info';
}

/** Live frames worth a timeline row: what the hub persists, plus actions. */
export const LIVE_TOPICS =
  /^(node\.(status|deleted)|container\.event|k8s\.(cronjob\.run|cluster\.discovered)|disk\.updated|endpoint\.status|tailnet\.device\.|action\.|image\.update|updates\.swept|gitops\.|backup\.)/;

export function fromRest(e: EventInfo): EventRow {
  return {
    key: `e${e.id}`,
    ts: e.ts,
    kind: e.kind,
    severity: e.severity,
    payload: e.payload,
    family: familyOf(e.kind),
  };
}

export function fromLive(e: WsEvent, now = Math.floor(Date.now() / 1000)): EventRow {
  return {
    key: `w${e.seq}`,
    ts: now,
    kind: e.topic,
    severity: severityOf(e.topic, e.data),
    payload: e.data,
    family: familyOf(e.topic),
  };
}

const str = (v: unknown): string => (typeof v === 'string' ? v : v == null ? '' : String(v));

function kindText(kind: string, tr: Translate): string {
  const key = `actions.kind.${kind}`;
  return tr.te(key) ? tr.t(key) : kind;
}

export function describe(row: EventRow, tr: Translate): string {
  const p = row.payload;
  const { t } = tr;
  switch (row.kind) {
    case 'node.status':
      return `${str(p.name) || str(p.uuid).slice(0, 8)} → ${str(p.status)}`;
    case 'node.deleted':
      return `${str(p.name) || str(p.uuid).slice(0, 8)} removed`;
    case 'container.event':
      return `${str(p.name)}: ${str(p.action)}${p.image ? ` (${str(p.image)})` : ''}`;
    case 'k8s.cronjob.run':
      return `${str(p.cronjob)}: ${p.succeeded ? 'ok' : 'failed'}${p.duration_s != null ? ` · ${str(p.duration_s)}s` : ''}${p.failure_reason ? ` · ${str(p.failure_reason)}` : ''}`;
    case 'k8s.cluster.discovered':
      return `${str(p.name)} (${str(p.distro)})`;
    case 'disk.updated': {
      const disks = Array.isArray(p.disks) ? (p.disks as Record<string, unknown>[]) : [];
      const failed = disks.filter((d) => d.smart_status === 'failed').map((d) => str(d.serial));
      return failed.length > 0 ? `SMART failed: ${failed.join(', ')}` : `${disks.length} disks`;
    }
    case 'endpoint.status':
      if (p.kind === 'ingress')
        return p.ok ? t('events.clusterUp') : t('events.clusterDown', { n: str(p.count) || '?' });
      return p.kind === 'cert'
        ? `${str(p.host)} · cert expires in ${str(p.cert_days)}d`
        : `${str(p.host) || str(p.uuid).slice(0, 8)} ${p.ok ? 'up' : 'DOWN'}${p.status ? ` · HTTP ${str(p.status)}` : ''}`;
    case 'image.update':
      return `${str(p.image)} → ${str(p.latest)}${p.kind ? ` (${str(p.kind)})` : ''}`;
    case 'updates.swept':
      return t('events.swept', { checked: str(p.checked) || '0', updates: str(p.updates) || '0' });
    case 'gitops.commit':
      return `${str(p.sha).slice(0, 7)} ${str(p.message)}`;
    case 'gitops.status':
      return p.error ? `fetch failed · ${str(p.error)}` : `head ${str(p.head).slice(0, 7)}`;
    case 'gitops.clone.dirty':
      return t('events.cloneDirty', {
        node: str(p.node_name),
        project: str(p.project),
        n: str(p.changes) || '?',
      });
    case 'gitops.clone.behind':
      return t('events.cloneBehind', {
        node: str(p.node_name),
        project: str(p.project),
        n: str(p.behind) || '?',
      });
    case 'gitops.clone.clean':
      return t('events.cloneClean', { node: str(p.node_name), project: str(p.project) });
    case 'backup.overdue':
      return t('events.backupOverdue', { name: str(p.name) });
    case 'backup.recovered':
      return t('events.backupRecovered', { name: str(p.name) });
    default:
      if (row.kind.startsWith('action.')) {
        const status = str(p.status) || row.kind.slice('action.'.length);
        const label = str(p.label) || kindText(str(p.kind), tr);
        const via = p.requested_by ? ` · ${t('actions.via', { who: str(p.requested_by) })}` : '';
        return `${label} · ${status}${p.duration_s != null ? ` · ${str(p.duration_s)}s` : ''}${via}${p.error ? ` · ${str(p.error)}` : ''}`;
      }
      if (row.kind.startsWith('tailnet.device.')) return str(p.name) || str(p.id);
      return Object.entries(p)
        .filter(([, v]) => typeof v !== 'object')
        .slice(0, 4)
        .map(([k, v]) => `${k}=${str(v)}`)
        .join(' ');
  }
}

export function actionTarget(row: EventRow): string | null {
  return (row.kind.startsWith('action.') ||
    row.kind === 'gitops.commit' ||
    row.kind === 'image.update') &&
    typeof row.payload.target === 'string'
    ? row.payload.target
    : null;
}

/** Actions link to the service's history; commits to its version tab; a batch
 * update has no single service and goes to Updates. */
export function rowLink(row: EventRow): string | null {
  const target = actionTarget(row);
  if (!target) return null;
  if (target === 'gitops:batch') return '/updates';
  return `${drawerPath(target)}#${row.kind === 'gitops.commit' || row.kind === 'image.update' ? 'version' : 'history'}`;
}
