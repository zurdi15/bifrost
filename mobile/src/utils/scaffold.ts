import type {
  ScaffoldResources,
  ScaffoldSpec,
  ScaffoldSpecDocker,
  ScaffoldSpecK8s,
} from '@/api/types';

/** Kubernetes names are DNS labels: lowercase alphanumerics and dashes,
 * starting and ending with an alphanumeric. Compose service names get the
 * same rule — they become container and host names. */
export const NAME_RE = /^[a-z0-9]([-a-z0-9]*[a-z0-9])?$/;
export const NAME_MAX = 63;

export const RESOURCE_SIZES: ScaffoldResources[] = ['S', 'M', 'L'];

/** What each size means on the hub's templates (docs/control-plane.md, F12). */
export const RESOURCE_TEXT: Record<ScaffoldResources, string> = {
  S: '50m / 64Mi → 300m / 256Mi',
  M: '100m / 128Mi → 500m / 512Mi',
  L: '250m / 256Mi → 2000m / 2Gi',
};

export interface KeyValue {
  key: string;
  value: string;
}

export interface VolumeRow {
  name: string;
  mount: string;
  path: string;
}

/** The wizard's model — one flat object for both destinations; buildSpec()
 * picks what the chosen kind needs. */
export interface ScaffoldForm {
  kind: 'k8s' | 'docker';
  clusterId: number | null;
  namespace: string;
  nodeUuid: string | null;
  projectDir: string;
  composeFile: string;
  name: string;
  image: string;
  port: string;
  ingress: boolean;
  host: string;
  replicas: number;
  resources: ScaffoldResources;
  group: string;
  icon: string;
  hide: boolean;
  restart: string;
  volumes: VolumeRow[];
  env: KeyValue[];
  secrets: KeyValue[];
}

export function emptyForm(): ScaffoldForm {
  return {
    kind: 'k8s',
    clusterId: null,
    namespace: 'apps',
    nodeUuid: null,
    projectDir: '',
    composeFile: 'docker-compose.yml',
    name: '',
    image: '',
    port: '',
    ingress: true,
    host: '',
    replicas: 1,
    resources: 'M',
    group: '',
    icon: '',
    hide: false,
    restart: 'unless-stopped',
    volumes: [],
    env: [],
    secrets: [],
  };
}

export type NameError = 'empty' | 'invalid' | 'long';

export function validateName(name: string): NameError | null {
  const value = name.trim();
  if (!value) return 'empty';
  if (value.length > NAME_MAX) return 'long';
  return NAME_RE.test(value) ? null : 'invalid';
}

/** `<name>.<domain>` when both are known, else "" (no ingress host to suggest). */
export function defaultHost(name: string, domain: string): string {
  const n = name.trim();
  const d = domain.trim().replace(/^\.+/, '');
  return n && d ? `${n}.${d}` : '';
}

/** Where the compose project of a new Docker service goes by default. */
export function defaultProjectDir(name: string): string {
  const n = name.trim();
  return n ? `docker/${n}` : '';
}

/** Rows → object; blank keys are dropped, keys trimmed, last one wins. */
export function pairsToRecord(rows: KeyValue[]): Record<string, string> {
  const out: Record<string, string> = {};
  for (const row of rows) {
    const key = row.key.trim();
    if (key) out[key] = row.value;
  }
  return out;
}

/** Sanity checks before a preview is worth asking for; i18n keys under scaffold.err. */
export function formErrors(form: ScaffoldForm): string[] {
  const errors: string[] = [];
  const nameError = validateName(form.name);
  if (nameError) errors.push(`name.${nameError}`);
  if (!form.image.trim()) errors.push('image');
  const port = Number(form.port);
  if (!Number.isInteger(port) || port < 1 || port > 65535) errors.push('port');
  if (form.kind === 'k8s') {
    if (form.clusterId === null) errors.push('cluster');
    if (validateName(form.namespace)) errors.push('namespace');
    if (form.ingress && !form.host.trim()) errors.push('host');
    if (!Number.isInteger(form.replicas) || form.replicas < 0) errors.push('replicas');
    if (form.volumes.some((v) => validateName(v.name) || !v.mount.trim())) errors.push('volumes');
  } else {
    if (!form.nodeUuid) errors.push('node');
    if (!form.projectDir.trim() || form.projectDir.startsWith('/') || form.projectDir.includes('..')) {
      errors.push('projectDir');
    }
    if (!form.composeFile.trim() || form.composeFile.includes('/')) errors.push('composeFile');
    if (form.volumes.some((v) => !v.path.trim() || !v.mount.trim())) errors.push('volumes');
  }
  if (form.secrets.some((s) => s.key.trim() && !s.value)) errors.push('secretValue');
  return errors;
}

export function buildSpec(form: ScaffoldForm): ScaffoldSpec {
  const name = form.name.trim();
  const image = form.image.trim();
  const port = Number(form.port);
  if (form.kind === 'k8s') {
    const spec: ScaffoldSpecK8s = {
      kind: 'k8s',
      cluster_id: form.clusterId ?? 0,
      namespace: form.namespace.trim(),
      name,
      image,
      port,
      host: form.ingress ? form.host.trim() : '',
      volumes: form.volumes.map((v) => ({
        name: v.name.trim(),
        mount: v.mount.trim(),
        path: v.path.trim(),
      })),
      env: pairsToRecord(form.env),
      secrets: pairsToRecord(form.secrets),
      resources: form.resources,
      meta: { group: form.group.trim(), icon: form.icon.trim(), hide: form.hide },
      replicas: form.replicas,
    };
    return spec;
  }
  const labels: Record<string, string> = {};
  if (form.group.trim()) labels['bifrost.group'] = form.group.trim();
  if (form.icon.trim()) labels['bifrost.icon'] = form.icon.trim();
  if (form.hide) labels['bifrost.hide'] = 'true';
  const spec: ScaffoldSpecDocker = {
    kind: 'docker',
    node_uuid: form.nodeUuid ?? '',
    project_dir: form.projectDir.trim().replace(/\/+$/, ''),
    compose_file: form.composeFile.trim(),
    name,
    image,
    port,
    env: pairsToRecord(form.env),
    volumes: form.volumes.map((v) => ({ path: v.path.trim(), mount: v.mount.trim() })),
    restart: form.restart.trim() || 'unless-stopped',
    labels,
  };
  return spec;
}

/** The action target the new service will answer to once it exists. */
export function specTarget(spec: ScaffoldSpec): string {
  return spec.kind === 'k8s'
    ? `k8s:${spec.cluster_id}:deployment:${spec.namespace}:${spec.name}`
    : `docker:${spec.node_uuid}:${spec.name}`;
}
