import { describe, expect, it } from 'vitest';

import type { ContainerInfo } from '@/api/types';

import { availableActions, drawerPath, hostActions, parseTarget, targetFor, targetName } from './targets';

function card(overrides: Partial<ContainerInfo> = {}): ContainerInfo {
  return {
    id: 'abc123',
    name: 'romm',
    image: 'rommapp/romm:5.2.0',
    state: 'running',
    health: null,
    ports: [],
    meta: {},
    started_at: 0,
    updated_at: 0,
    node_uuid: 'node-1',
    node_name: 'pigateway',
    source: 'docker',
    ...overrides,
  };
}

describe('targetFor', () => {
  it('keys docker cards on node uuid + container name, never the docker id', () => {
    expect(targetFor(card())).toBe('docker:node-1:romm');
    expect(targetFor(card({ source: undefined }))).toBe('docker:node-1:romm');
  });

  it('uses the card id for k8s cards', () => {
    const k8s = card({ id: 'k8s:1:deployment:apps:romm', source: 'k8s', node_uuid: 'k8s:1' });
    expect(targetFor(k8s)).toBe('k8s:1:deployment:apps:romm');
  });

  it('gives machine cards no target', () => {
    expect(targetFor(card({ source: 'node' }))).toBeNull();
    expect(targetFor(card({ source: 'endpoint' }))).toBeNull();
  });
});

describe('parseTarget', () => {
  it('round-trips docker and k8s targets', () => {
    expect(parseTarget('docker:node-1:romm')).toEqual({ family: 'docker', node: 'node-1', name: 'romm' });
    expect(parseTarget('k8s:7:cronjob:admin:volume-backup')).toEqual({
      family: 'k8s',
      cluster: 7,
      kind: 'cronjob',
      namespace: 'admin',
      name: 'volume-backup',
    });
    expect(parseTarget('node:abc')).toEqual({ family: 'node', node: 'abc' });
  });

  it('keeps container names that contain a colon', () => {
    expect(parseTarget('docker:node-1:odd:name')).toEqual({ family: 'docker', node: 'node-1', name: 'odd:name' });
  });

  it('rejects junk', () => {
    expect(parseTarget('k8s:x:deployment:apps:romm')).toBeNull();
    expect(parseTarget('docker:node-1')).toBeNull();
    expect(parseTarget('nope')).toBeNull();
  });

  it('names and routes', () => {
    expect(targetName('docker:node-1:romm')).toBe('romm');
    expect(drawerPath('k8s:1:deployment:apps:romm')).toBe('/services/k8s%3A1%3Adeployment%3Aapps%3Aromm');
  });
});

describe('availableActions', () => {
  const kinds = (c: ContainerInfo): string[] => availableActions(c).map((a) => a.kind);

  it('follows the docker container state', () => {
    // A container compose does not manage (no `compose` info) can only be
    // recreated in place — see the gitops block below for the compose case.
    expect(kinds(card({ state: 'running' }))).toEqual([
      'docker.restart',
      'docker.stop',
      'docker.pause',
      'docker.pull',
      'docker.recreate',
      'docker.kill',
    ]);
    expect(kinds(card({ state: 'paused' }))).toEqual(['docker.unpause', 'docker.kill']);
    expect(kinds(card({ state: 'exited' }))).toEqual(['docker.start', 'docker.pull', 'docker.recreate']);
    expect(kinds(card({ state: 'created' }))).toEqual(['docker.start', 'docker.pull', 'docker.recreate']);
    expect(kinds(card({ state: 'restarting' }))).toEqual(['docker.kill']);
  });

  it('marks destructive docker actions', () => {
    const kill = availableActions(card()).find((a) => a.kind === 'docker.kill');
    expect(kill?.danger).toBe(true);
    expect(kill?.confirm).toBe(true);
    const stop = availableActions(card()).find((a) => a.kind === 'docker.stop');
    expect(stop?.confirm).toBe(true);
    expect(stop?.danger).toBeFalsy();
  });

  it('offers restart on k8s workloads with the single-replica note', () => {
    const k8s = card({ id: 'k8s:1:deployment:apps:romm', source: 'k8s', node_uuid: 'k8s:1' });
    const [restart] = availableActions(k8s);
    expect(restart.kind).toBe('k8s.restart');
    expect(restart.confirm).toBe(true);
    expect(restart.noteKey).toBe('actions.note.singleReplica');
    expect(availableActions({ ...k8s, replicas: 3 })[0].noteKey).toBeUndefined();
  });

  it('offers run-now on cronjobs and delete on pods', () => {
    expect(kinds(card({ id: 'k8s:1:cronjob:admin:backup', source: 'k8s' }))).toEqual([
      'k8s.cronjob.run',
      'k8s.cronjob.suspend',
    ]);
    const suspend = availableActions(card({ id: 'k8s:1:cronjob:admin:backup', source: 'k8s' }))[1];
    expect(suspend.params).toEqual({ suspended: true });
    expect(suspend.confirm).toBe(true);
    expect(kinds(card({ id: 'k8s:1:pod:apps:romm-abc', source: 'k8s' }))).toEqual([
      'k8s.pod.delete',
    ]);
  });

  it('offers nothing for machines', () => {
    expect(kinds(card({ source: 'node' }))).toEqual([]);
  });

  describe('gitops (F10)', () => {
    const compose = { project: 'bifrost', service: 'romm', working_dir: '/srv/x', file: 'docker/x.yml' };
    const tracked = { remote: 'git@github.com:o/r.git', head: 'abc', branch: 'main', behind: 0, tracked: true };

    it('deploys from Git only when the clone is the GitOps repo', () => {
      expect(kinds(card({ compose, clone: tracked }))).toContain('compose.deploy');
      expect(kinds(card({ compose, clone: { ...tracked, tracked: false } }))).not.toContain(
        'compose.deploy',
      );
      expect(kinds(card({ compose, clone: null }))).not.toContain('compose.deploy');
      // Stopped containers can still be deployed from Git.
      expect(kinds(card({ state: 'exited', compose, clone: tracked }))).toContain('compose.deploy');
    });

    it('highlights the deploy when the runtime drifted or the clone is behind', () => {
      const find = (c: ContainerInfo) => availableActions(c).find((a) => a.kind === 'compose.deploy');
      expect(find(card({ compose, clone: tracked }))?.highlight).toBe(false);
      expect(find(card({ compose, clone: { ...tracked, behind: 3 } }))?.highlight).toBe(true);
      const drift = { kind: 'image', git: 'a/b:2', running: 'a/b:1' };
      expect(find(card({ compose, clone: tracked, drift }))?.highlight).toBe(true);
    });

    it('offers adopt-into-Git only on drift, with the running image and no deploy', () => {
      const drift = { kind: 'image', git: 'rommapp/romm:5.3.0', running: 'rommapp/romm:5.2.0' };
      const adopt = availableActions(card({ compose, clone: tracked, drift })).find(
        (a) => a.kind === 'gitops.image.set',
      );
      expect(adopt?.params).toEqual({ image: 'rommapp/romm:5.2.0', deploy: false });
      expect(adopt?.confirm).toBe(true);
      expect(kinds(card({ compose, clone: tracked }))).not.toContain('gitops.image.set');
    });

    it('recreates only containers compose does not manage', () => {
      expect(kinds(card({ compose: null }))).toContain('docker.recreate');
      expect(kinds(card({ compose, clone: tracked }))).not.toContain('docker.recreate');
      const recreate = availableActions(card()).find((a) => a.kind === 'docker.recreate');
      expect(recreate?.danger).toBe(true);
      expect(recreate?.confirm).toBe(true);
      expect(recreate?.noteKey).toBe('actions.note.recreate');
    });

    it('adds Argo refresh/sync on workloads with an Application', () => {
      const k8s = card({ id: 'k8s:1:deployment:apps:romm', source: 'k8s', node_uuid: 'k8s:1' });
      expect(kinds(k8s)).toEqual(['k8s.restart']);
      const withArgo = { ...k8s, argo: { name: 'romm', sync: 'OutOfSync', health: 'Healthy', revision: null } };
      expect(kinds(withArgo)).toEqual(['k8s.restart', 'argo.refresh', 'argo.sync']);
      expect(availableActions(withArgo).find((a) => a.kind === 'argo.sync')?.highlight).toBe(true);
      expect(availableActions(withArgo).find((a) => a.kind === 'argo.sync')?.confirm).toBe(true);
    });
  });
});

describe('declarative edits (F12)', () => {
  const kinds = (c: ContainerInfo): string[] => availableActions(c).map((a) => a.kind);
  const git = { path: 'k8s/apps/romm', file: 'k8s/apps/romm/deployment.yaml', image: 'rommapp/romm:5.2.0', line: 91, argo: 'romm' };

  it('offers remove only for services with a place in Git, leading to the drawer', () => {
    expect(kinds(card())).not.toContain('gitops.app.remove');
    const remove = availableActions(card({ git })).find((a) => a.kind === 'gitops.app.remove');
    expect(remove?.danger).toBe(true);
    expect(remove?.href).toBe('/services/docker%3Anode-1%3Aromm#remove');
    expect(kinds(card({ git }))).toEqual([
      'docker.restart',
      'docker.stop',
      'docker.pause',
      'docker.pull',
      'docker.recreate',
      'docker.kill',
      'gitops.app.remove',
    ]);
    // A stopped or unknown-state service can still be removed.
    expect(kinds(card({ git, state: 'exited' }))).toContain('gitops.app.remove');
    expect(kinds(card({ git, state: 'weird' }))).toEqual(['gitops.app.remove']);
  });

  it('offers remove on k8s workloads with a manifest', () => {
    const k8s = card({ id: 'k8s:1:deployment:apps:romm', source: 'k8s', node_uuid: 'k8s:1', git });
    expect(kinds(k8s)).toEqual(['k8s.restart', 'gitops.app.remove']);
    expect(availableActions(k8s).at(-1)?.href).toBe('/services/k8s%3A1%3Adeployment%3Aapps%3Aromm#remove');
  });
});


describe('hostActions', () => {
  it('offers reboot and shutdown only behind the host.control capability', () => {
    expect(hostActions({ caps: ['system', 'docker'] })).toEqual([]);
    expect(hostActions(null)).toEqual([]);
    const actions = hostActions({ caps: ['system', 'host.control'] });
    expect(actions.map((a) => a.kind)).toEqual(['host.reboot', 'host.shutdown']);
    expect(actions.find((a) => a.kind === 'host.shutdown')?.danger).toBe(true);
  });
});
