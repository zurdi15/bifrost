import { describe, expect, it } from 'vitest';

import {
  buildSpec,
  defaultHost,
  defaultProjectDir,
  emptyForm,
  formErrors,
  pairsToRecord,
  specTarget,
  validateName,
} from './scaffold';

describe('validateName', () => {
  it('accepts DNS labels only', () => {
    expect(validateName('paperless')).toBeNull();
    expect(validateName('it-tools')).toBeNull();
    expect(validateName('')).toBe('empty');
    expect(validateName('   ')).toBe('empty');
    expect(validateName('Paperless')).toBe('invalid');
    expect(validateName('-x')).toBe('invalid');
    expect(validateName('x_y')).toBe('invalid');
    expect(validateName('a'.repeat(64))).toBe('long');
  });
});

describe('defaults', () => {
  it('derives the host from the service domain, never without one', () => {
    expect(defaultHost('paperless', 'example.net')).toBe('paperless.example.net');
    expect(defaultHost('paperless', '')).toBe('');
    expect(defaultHost('', 'example.net')).toBe('');
    expect(defaultHost('x', '.example.net')).toBe('x.example.net');
  });

  it('puts a docker project under docker/<name>', () => {
    expect(defaultProjectDir('pihole')).toBe('docker/pihole');
    expect(defaultProjectDir('')).toBe('');
  });

  it('turns rows into a record, dropping blank keys', () => {
    expect(
      pairsToRecord([
        { key: ' A ', value: '1' },
        { key: '', value: 'x' },
        { key: 'B', value: '' },
      ]),
    ).toEqual({ A: '1', B: '' });
  });
});

describe('buildSpec', () => {
  it('builds a k8s spec per the contract', () => {
    const form = emptyForm();
    Object.assign(form, {
      clusterId: 1,
      namespace: 'apps',
      name: 'paperless',
      image: 'ghcr.io/paperless-ngx/paperless-ngx:2.14.7',
      port: '8000',
      host: 'paperless.example.net',
      replicas: 1,
      resources: 'M',
      group: 'apps',
      volumes: [{ name: 'data', mount: '/usr/src/paperless/data', path: '' }],
      env: [{ key: 'PAPERLESS_URL', value: 'https://paperless.example.net' }],
      secrets: [{ key: 'PAPERLESS_SECRET_KEY', value: 's3cr3t' }],
    });
    expect(formErrors(form)).toEqual([]);
    const spec = buildSpec(form);
    expect(spec).toEqual({
      kind: 'k8s',
      cluster_id: 1,
      namespace: 'apps',
      name: 'paperless',
      image: 'ghcr.io/paperless-ngx/paperless-ngx:2.14.7',
      port: 8000,
      host: 'paperless.example.net',
      volumes: [{ name: 'data', mount: '/usr/src/paperless/data', path: '' }],
      env: { PAPERLESS_URL: 'https://paperless.example.net' },
      secrets: { PAPERLESS_SECRET_KEY: 's3cr3t' },
      resources: 'M',
      meta: { group: 'apps', icon: '', hide: false },
      replicas: 1,
    });
    expect(specTarget(spec)).toBe('k8s:1:deployment:apps:paperless');
  });

  it('drops the host when the ingress is off', () => {
    const form = { ...emptyForm(), clusterId: 1, name: 'x', image: 'a/b:1', port: '80', host: 'x.y', ingress: false };
    const spec = buildSpec(form);
    expect(spec.kind === 'k8s' && spec.host).toBe('');
  });

  it('builds a docker spec with bifrost labels from the meta fields', () => {
    const form = emptyForm();
    Object.assign(form, {
      kind: 'docker',
      nodeUuid: 'node-1',
      projectDir: 'docker/pihole/',
      name: 'pihole',
      image: 'pihole/pihole:2024.07.0',
      port: '80',
      group: 'network',
      hide: true,
      volumes: [{ name: '', mount: '/etc/pihole', path: './etc-pihole' }],
      env: [{ key: 'TZ', value: 'Europe/Madrid' }],
    });
    expect(formErrors(form)).toEqual([]);
    const spec = buildSpec(form);
    expect(spec).toEqual({
      kind: 'docker',
      node_uuid: 'node-1',
      project_dir: 'docker/pihole',
      compose_file: 'docker-compose.yml',
      name: 'pihole',
      image: 'pihole/pihole:2024.07.0',
      port: 80,
      env: { TZ: 'Europe/Madrid' },
      volumes: [{ path: './etc-pihole', mount: '/etc/pihole' }],
      restart: 'unless-stopped',
      labels: { 'bifrost.group': 'network', 'bifrost.hide': 'true' },
    });
    expect(specTarget(spec)).toBe('docker:node-1:pihole');
  });
});

describe('formErrors', () => {
  it('names what is missing', () => {
    const errors = formErrors(emptyForm());
    expect(errors).toContain('name.empty');
    expect(errors).toContain('image');
    expect(errors).toContain('port');
    expect(errors).toContain('cluster');
  });

  it('refuses an ingress without a host and secrets without values', () => {
    const form = { ...emptyForm(), clusterId: 1, name: 'x', image: 'a/b:1', port: '80' };
    expect(formErrors(form)).toEqual(['host']);
    expect(formErrors({ ...form, ingress: false, secrets: [{ key: 'K', value: '' }] })).toEqual([
      'secretValue',
    ]);
  });

  it('keeps docker project dirs inside the repo', () => {
    const form = { ...emptyForm(), kind: 'docker' as const, nodeUuid: 'n', name: 'x', image: 'a/b:1', port: '80' };
    expect(formErrors({ ...form, projectDir: '/etc' })).toEqual(['projectDir']);
    expect(formErrors({ ...form, projectDir: '../x' })).toEqual(['projectDir']);
    expect(formErrors({ ...form, projectDir: 'docker/x', composeFile: 'a/b.yml' })).toEqual(['composeFile']);
  });
});
