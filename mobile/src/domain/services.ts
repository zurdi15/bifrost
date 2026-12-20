// Ported from the GitOps repo's Telegram bot (telegram_bot/bot/hub.py), which the app replaces.
import type { ArgoInfo, ContainerInfo, Snapshot } from '../api/types';

export type Tone = 'success' | 'warning' | 'danger' | 'info' | 'neutral' | 'accent';

export interface Service {
  /** The action target: docker:<node>:<name> or k8s:<cluster>:<kind>:<ns>:<name>. */
  target: string;
  name: string;
  /** Host for docker, cluster (node_name) for k8s. */
  group: string;
  source: 'docker' | 'k8s';
  state: string;
  health: string | null;
  reason: string | null;
  url: string | null;
  image: string | null;
  argo: ArgoInfo | null;
  update: string | null;
}

/** Every operable service, docker and k8s, one flat list sorted by group then name. */
export function servicesFromSnapshot(
  snapshot: Pick<Snapshot, 'containers' | 'service_cards'>,
): Service[] {
  const out: Service[] = [];
  for (const [nodeUuid, containers] of Object.entries(snapshot.containers ?? {})) {
    for (const c of containers) {
      if (c.meta?.hide) continue;
      out.push({
        target: `docker:${nodeUuid}:${c.name}`,
        name: c.meta?.name || c.name,
        group: c.node_name || nodeUuid.slice(0, 8),
        source: 'docker',
        state: c.state || 'unknown',
        health: c.health ?? null,
        reason: null,
        url: c.meta?.url ?? null,
        image: c.image ?? null,
        argo: null,
        update: c.update ?? null,
      });
    }
  }
  for (const card of snapshot.service_cards ?? ([] as ContainerInfo[])) {
    if (card.source !== 'k8s' || card.meta?.hide) continue;
    out.push({
      target: card.id,
      name: card.meta?.name || card.name,
      group: card.node_name || 'k8s',
      source: 'k8s',
      state: card.state || 'unknown',
      health: card.health ?? null,
      reason: card.reason ?? null,
      url: card.meta?.url ?? null,
      image: card.image ?? null,
      argo: card.argo ?? null,
      update: card.update ?? null,
    });
  }
  const key = (s: Service) => [s.group.toLowerCase(), s.name.toLowerCase()] as const;
  return out.sort((a, b) => {
    const [ga, na] = key(a);
    const [gb, nb] = key(b);
    return ga === gb ? na.localeCompare(nb) : ga.localeCompare(gb);
  });
}

export type ServiceCondition = 'crashing' | 'unhealthy' | 'running' | 'paused' | 'unknown' | 'down';

/** The bot's state_icon, as a condition the screens give a tone and a word. */
export function conditionOf(
  service: Pick<Service, 'reason' | 'health' | 'state'>,
): ServiceCondition {
  if (service.reason) return 'crashing';
  if (service.health === 'unhealthy') return 'unhealthy';
  if (service.state === 'running') return 'running';
  if (service.state === 'paused') return 'paused';
  if (service.state === 'unknown') return 'unknown';
  return 'down';
}

export const CONDITION_TONE: Record<ServiceCondition, Tone> = {
  crashing: 'danger',
  unhealthy: 'warning',
  running: 'success',
  paused: 'info',
  unknown: 'neutral',
  down: 'danger',
};

export type ServiceVerb = 'restart' | 'stop' | 'start' | 'resume';

/** [hub action kind, verb] the service accepts right now. */
export function actionsFor(service: Pick<Service, 'source' | 'state'>): [string, ServiceVerb][] {
  if (service.source === 'k8s') return [['k8s.restart', 'restart']];
  if (service.state === 'running') {
    return [
      ['docker.restart', 'restart'],
      ['docker.stop', 'stop'],
    ];
  }
  if (service.state === 'paused') return [['docker.unpause', 'resume']];
  return [['docker.start', 'start']];
}

/** Application name → the k8s card target the hub operates on. */
export function targetsByApp(services: Service[]): Record<string, string> {
  const out: Record<string, string> = {};
  for (const s of services) if (s.argo?.name) out[s.argo.name] = s.target;
  return out;
}
