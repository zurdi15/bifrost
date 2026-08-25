import {
  mdiCloseOctagonOutline,
  mdiDeleteOutline,
  mdiDownloadOutline,
  mdiPause,
  mdiPlay,
  mdiPower,
  mdiPlayCircleOutline,
  mdiRestart,
  mdiSourceBranchSync,
  mdiPauseCircleOutline,
  mdiSourceCommit,
  mdiStop,
  mdiSync,
  mdiTrashCanOutline,
  mdiUpdate,
} from '@mdi/js';

import type { ContainerInfo, NodeInfo } from '@/api/types';

/** Action target strings (docs/control-plane.md):
 *   docker:<node_uuid>:<container name>   — the name is the stable key
 *   k8s:<cluster>:<kind>:<namespace>:<name> — the card id itself
 * Machine cards (node UIs, endpoints) have no target. */
export function targetFor(card: ContainerInfo): string | null {
  switch (card.source) {
    case 'k8s':
      return card.id.startsWith('k8s:') ? card.id : null;
    case 'node':
    case 'endpoint':
      return null;
    default:
      // docker (older hubs omit `source` for docker containers)
      return card.node_uuid && card.name ? `docker:${card.node_uuid}:${card.name}` : null;
  }
}

export type ParsedTarget =
  | { family: 'docker'; node: string; name: string }
  | { family: 'k8s'; cluster: number; kind: string; namespace: string; name: string }
  | { family: 'node'; node: string };

export function parseTarget(target: string): ParsedTarget | null {
  if (target.startsWith('docker:')) {
    const rest = target.slice('docker:'.length);
    const at = rest.indexOf(':');
    if (at <= 0 || at === rest.length - 1) return null;
    return { family: 'docker', node: rest.slice(0, at), name: rest.slice(at + 1) };
  }
  if (target.startsWith('k8s:')) {
    const parts = target.split(':');
    if (parts.length !== 5) return null;
    const cluster = Number(parts[1]);
    if (!Number.isInteger(cluster)) return null;
    return { family: 'k8s', cluster, kind: parts[2], namespace: parts[3], name: parts[4] };
  }
  if (target.startsWith('node:')) {
    const node = target.slice('node:'.length);
    return node ? { family: 'node', node } : null;
  }
  return null;
}

/** Route to a target's drawer. */
export function drawerPath(target: string): string {
  return `/services/${encodeURIComponent(target)}`;
}

/** The short, human half of a target: the container / workload name. */
export function targetName(target: string): string {
  // A batch update (F11) has no single service behind it.
  if (target === 'gitops:batch') return 'batch';
  const parsed = parseTarget(target);
  if (!parsed) return target;
  return parsed.family === 'node' ? parsed.node : parsed.name;
}

/** i18n key for an action kind ("docker.restart" → "actions.kind.docker.restart"). */
export function kindLabel(kind: string): string {
  return `actions.kind.${kind}`;
}

export interface ServiceAction {
  kind: string;
  /** i18n key of the menu label. */
  labelKey: string;
  icon: string;
  /** Destructive: rendered in the down tone. */
  danger?: boolean;
  /** Asks inline before running. */
  confirm?: boolean;
  /** i18n key of a note shown with the confirmation. */
  noteKey?: string;
  /** Params sent with the action. */
  params?: Record<string, unknown>;
  /** Worth drawing the eye to (drift, clone behind): rendered in the brand tone. */
  highlight?: boolean;
  /** Not run from the menu: navigates here instead (heavier confirmations
   * live in the drawer — removing a service asks for its name). */
  href?: string;
}

/** Removing a service is a commit that deletes its folder (docs/control-plane.md,
 * F12); the menu entry only leads to the drawer's type-the-name zone. */
function removeAction(card: ContainerInfo, target: string): ServiceAction[] {
  if (!card.git) return [];
  return [
    {
      kind: 'gitops.app.remove',
      labelKey: 'actions.kind.gitops.app.remove',
      icon: mdiTrashCanOutline,
      danger: true,
      href: `${drawerPath(target)}#remove`,
    },
  ];
}

const DOCKER: Record<string, ServiceAction> = {
  start: { kind: 'docker.start', labelKey: 'actions.kind.docker.start', icon: mdiPlay },
  stop: { kind: 'docker.stop', labelKey: 'actions.kind.docker.stop', icon: mdiStop, confirm: true },
  restart: {
    kind: 'docker.restart',
    labelKey: 'actions.kind.docker.restart',
    icon: mdiRestart,
    confirm: true,
  },
  pause: { kind: 'docker.pause', labelKey: 'actions.kind.docker.pause', icon: mdiPause },
  unpause: { kind: 'docker.unpause', labelKey: 'actions.kind.docker.unpause', icon: mdiPlay },
  pull: { kind: 'docker.pull', labelKey: 'actions.kind.docker.pull', icon: mdiDownloadOutline },
  kill: {
    kind: 'docker.kill',
    labelKey: 'actions.kind.docker.kill',
    icon: mdiCloseOctagonOutline,
    danger: true,
    confirm: true,
  },
};

const K8S_WORKLOAD_KINDS = new Set(['deployment', 'statefulset', 'daemonset']);

/** GitOps entries for a docker card (docs/control-plane.md, F10): a compose
 * project whose clone is the GitOps repo deploys from Git; one that drifted
 * can adopt the running tag into Git; a container compose does not manage
 * can only be recreated Watchtower-style. */
function dockerGitopsActions(card: ContainerInfo): ServiceAction[] {
  if (card.compose) {
    if (!card.clone?.tracked) return [];
    const out: ServiceAction[] = [
      {
        kind: 'compose.deploy',
        labelKey: 'actions.kind.compose.deploy',
        icon: mdiSourceBranchSync,
        confirm: true,
        highlight: !!card.drift || (card.clone.behind ?? 0) > 0,
      },
    ];
    if (card.drift && card.image) {
      out.push({
        kind: 'gitops.image.set',
        labelKey: 'actions.kind.gitops.adopt',
        icon: mdiSourceCommit,
        confirm: true,
        noteKey: 'actions.note.adopt',
        params: { image: card.image, deploy: false },
      });
    }
    return out;
  }
  return [
    {
      kind: 'docker.recreate',
      labelKey: 'actions.kind.docker.recreate',
      icon: mdiUpdate,
      danger: true,
      confirm: true,
      noteKey: 'actions.note.recreate',
    },
  ];
}

function argoActions(card: ContainerInfo): ServiceAction[] {
  if (!card.argo) return [];
  return [
    { kind: 'argo.refresh', labelKey: 'actions.kind.argo.refresh', icon: mdiSync },
    {
      kind: 'argo.sync',
      labelKey: 'actions.kind.argo.sync',
      icon: mdiSourceBranchSync,
      confirm: true,
      highlight: card.argo.sync === 'OutOfSync',
    },
  ];
}

/** The actions that make sense for a card in its current state, in menu order. */
export function availableActions(card: ContainerInfo): ServiceAction[] {
  const target = targetFor(card);
  if (!target) return [];

  if (card.source === 'k8s') {
    const parsed = parseTarget(target);
    if (parsed?.family !== 'k8s') return [];
    if (K8S_WORKLOAD_KINDS.has(parsed.kind)) {
      // A restart deletes the pods one by one; with a single replica that
      // is a brief outage, and the cards do not carry replica counts, so
      // the note shows unless the hub says there is more than one.
      const single = card.replicas === undefined || card.replicas === null || card.replicas <= 1;
      return [
        {
          kind: 'k8s.restart',
          labelKey: 'actions.kind.k8s.restart',
          icon: mdiRestart,
          confirm: true,
          noteKey: single ? 'actions.note.singleReplica' : undefined,
        },
        ...argoActions(card),
        ...removeAction(card, target),
      ];
    }
    if (parsed.kind === 'cronjob') {
      return [
        {
          kind: 'k8s.cronjob.run',
          labelKey: 'actions.kind.k8s.cronjob.run',
          icon: mdiPlayCircleOutline,
        },
        // Cards carry no suspended flag; resume lives in the Jobs view.
        {
          kind: 'k8s.cronjob.suspend',
          labelKey: 'actions.kind.k8s.cronjob.suspend',
          icon: mdiPauseCircleOutline,
          confirm: true,
          noteKey: 'actions.note.suspend',
          params: { suspended: true },
        },
      ];
    }
    if (parsed.kind === 'pod') {
      return [
        {
          kind: 'k8s.pod.delete',
          labelKey: 'actions.kind.k8s.pod.delete',
          icon: mdiDeleteOutline,
          danger: true,
          confirm: true,
        },
      ];
    }
    return [];
  }

  const gitops = dockerGitopsActions(card);
  const remove = removeAction(card, target);
  switch (card.state) {
    case 'running':
      return [DOCKER.restart, DOCKER.stop, DOCKER.pause, DOCKER.pull, ...gitops, DOCKER.kill, ...remove];
    case 'paused':
      return [DOCKER.unpause, DOCKER.kill, ...remove];
    case 'restarting':
      return [DOCKER.kill, ...remove];
    case 'exited':
    case 'created':
    case 'dead':
      return [DOCKER.start, DOCKER.pull, ...gitops, ...remove];
    default:
      return remove;
  }
}


export interface HostAction {
  kind: 'host.reboot' | 'host.shutdown';
  /** i18n key of the button label. */
  labelKey: string;
  icon: string;
  danger: boolean;
}

/** Reboot and shutdown exist only for nodes whose agent advertises
 * host.control (BIFROST_AGENT_HOST_CONTROL); both ask for the node's name
 * before running (docs/control-plane.md, F14). */
export function hostActions(node: Pick<NodeInfo, 'caps'> | null | undefined): HostAction[] {
  if (!node?.caps?.includes('host.control')) return [];
  return [
    { kind: 'host.reboot', labelKey: 'actions.kind.host.reboot', icon: mdiRestart, danger: false },
    { kind: 'host.shutdown', labelKey: 'actions.kind.host.shutdown', icon: mdiPower, danger: true },
  ];
}
