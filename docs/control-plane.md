# Control plane (phases F9–F15 — design)

Bifrost observes; the control plane makes it operate. Docker containers on any
node with an agent, and Kubernetes workloads on any watched cluster, are
managed from the hub. The design is shaped by one fact about GitOps homelabs:
**a commit is the only write that lasts.**

With ArgoCD auto-sync + `selfHeal` + `prune`, any change made directly against
the cluster that differs from the manifest is undone within minutes. Compose
does the same in slow motion: the next `docker compose up -d` puts the
container back on the tag the file says. So the control plane has two layers,
and the UI always makes clear which one you are in:

| Layer | What | How |
|---|---|---|
| **Ephemeral** | Actions that do not diverge from Git and therefore survive: restart, stop/start, live logs, run a CronJob now, delete a stuck pod, pull, prune. | Straight to the runtime: `docker.sock` through the node's agent, the k8s API through the hub. |
| **Declarative** | Everything that must last: update/pin a version, scale, suspend a CronJob, change config, add/remove a service, roll back. | A commit in the GitOps repo; ArgoCD (k8s) or the node's agent (Docker) applies it, and the hub follows the deploy until it is healthy. Rollback is `git revert`. |

## Principles

1. **Git is the truth.** The hub never leaves a cluster or host in a state Git
   does not describe. What ArgoCD or compose would revert is never done through
   the API — it is done through a commit.
2. **The hub coordinates, it does not execute on hosts.** Docker is touched by
   the host's own agent; Kubernetes by the hub (as today). No SSH, no host
   credentials in the hub.
3. **Every operation is an `Action`** — id, kind, target, params, status, log,
   result. It publishes `action.started` / `action.finished` / `action.failed`
   on the EventBus, so the timeline, alert rules and UI toasts come for free.
4. **Off by default.** Without OIDC (or `BIFROST_CONTROL=open`)
   the hub is read-only, exactly as before. The agent only accepts actions with
   `BIFROST_AGENT_CONTROL=true` — the `:ro` on the socket bind mount is
   cosmetic: connecting to a unix socket does not consult the mount's
   read-only flag.
5. **Infrastructure-agnostic.** Repo layout, templates, domain and volume base
   are configuration; the reference repo conventions ship in
   `examples/gitops/`.
6. **The hub never holds the private age key.** At most it encrypts with the
   public recipient from the repo's `.sops.yaml`.
7. **A deploy never tramples work in progress.** The Docker deploy refuses to
   `git pull` over a dirty tree on the host and says so.

## Decisions (taken)

| # | Decision |
|---|---|
| D1 | Write actions are gated by an **operator key** (`BIFROST_OPERATOR_KEY`), asked once per browser session and sent as `X-Bifrost-Operator`. The dashboard stays open for reading. `BIFROST_CONTROL=open` is the explicit no-key alternative. **Superseded** by [notifications.md](notifications.md) N3: OIDC login and per-machine tokens from F17; the key is gone since F18 (hub 0.36). |
| D2 | GitOps commits **push straight to the deploy branch** (`main`); rollback is a revert. PR mode may come later. |
| D3 | Docker deploys run in a throwaway **`bifrost-deploy` helper container** (git + docker cli + compose) started by the agent. **Any image change made from Bifrost to a compose-managed container goes through Git first**; the Watchtower-style `recreate` exists only for containers without compose labels. Drift (host runs a tag Git does not say) offers both *deploy from Git* and *adopt into Git*. |
| D4 | k8s restart = **delete the workload's pods one at a time**, waiting for Ready in between. No `restartedAt` annotation (selfHeal would revert it and roll out twice). |
| D5 | Secrets from the UI are **encrypt-only**: the hub image carries `sops`, reads the public recipient from the repo's `.sops.yaml` and writes an encrypted `secret.yaml` + `secret-generator.yaml`. It can never decrypt. |
| D6 | **App-of-apps in the GitOps repo**: one root `Application` over the applications folder. Creating/removing an app is a commit; the hub never creates `Application` CRs by API. |
| D7 | Updates are **manual only** (no auto-update, no maintenance window). Policies still govern what is proposed. |
| D8 | Order: F9 → F10 → F11 → F12 → F13 → F14 → F15. |

## Architecture

```
Vue SPA ──REST+WS──► bifrost-hub ──push──► GitOps repo ──sync──► ArgoCD → cluster
                      │  actions/   runner, log stream, follow-up
                      │  gitops/    clone, bump, scaffold, drift
                      │  registry/  tags, digests, policies
                      │  k8s/ops    pods, jobs, logs, exec  ──ephemeral──► k8s API
                      └──action frames──► bifrost-agent ──► docker.sock
                                                        └─► helper: git pull → compose up -d
```

### Hub modules

| Module | Responsibility |
|---|---|
| `app/control.py` | `control_mode()` (`off` / `key` / `open`) and the `require_operator` FastAPI dependency. In `off` mode every control endpoint is 404 — the control plane does not exist. |
| `app/actions/` | `Action` rows + runner (one asyncio task per action, a lock per target so ephemeral actions on the same service run serially), in-memory log buffers fanned out to WebSocket subscribers, bus events, timeouts, re-adoption of `running` rows after a hub restart (marked `unknown`). Executors register by kind. |
| `app/agent_rpc.py` | Hub→agent request channel generalising `speedtest`: `request(node_uuid, kind, params, on_log, timeout)` sends an `action` frame and resolves on `action_result`; `action_log` frames are routed to `on_log`. Ids are opaque strings: `a-<action id>` for persisted actions, `s-<n>` for streams/queries that are never persisted. |
| `app/k8s/ops.py` | Ephemeral writes with the existing httpx client (`post`, `patch`, `delete`, `stream`): delete pod, rolling restart, create Job from CronJob, `pods/log?follow`, describe (pods with container states + recent Warning events). |
| `app/gitops/` (F10) | Local clone under `/data/gitops/`, single worker with a lock (`pull --rebase` → commit → push → retry on non-fast-forward), textual image bumps, replicas/suspend/ConfigMap edits, scaffold and removal of apps, drift. |
| `app/registry/` (F11) | Evolution of `updates/`: tags + digests persisted in `image_tags`, Docker and k8s images, policies. |

### Agent

- Capability `docker.control` in `hello`, only with `BIFROST_AGENT_CONTROL=true`
  (and Docker available). `host.control` (F14) additionally needs
  `BIFROST_AGENT_HOST_CONTROL=true` and a privileged container.
- `internal/control`: executes action kinds against the dockermon client;
  `docker.logs` and `docker.exec` (F14) run until `action_cancel`.
- Log chunks (`action_log`) are **unsequenced**: they bypass the ring and are
  dropped when disconnected. Results (`action_result`) are sequenced — a result
  must survive a hub restart (the hub updating itself).
- `ContainerInfo.compose` (F10): `project`, `service`, `working_dir`,
  `config_files`, plus the enclosing clone's `remote`, `rel_path`, `head`,
  `dirty` — read from the `com.docker.compose.*` labels and by walking up from
  `working_dir` under `HOST_ROOT` to `.git`.

## Protocol additions (proto 1, additive)

| Dir. | `t` | Payload | Notes |
|---|---|---|---|
| h→a | `action` | `{id, kind, params}` | `id` is an opaque string. One action in flight per container; a duplicate gets `action_result{ok:false, error:"busy"}`. |
| h→a | `action_cancel` | `{id}` | Stops a long-running action (`docker.logs`, `docker.exec`, `docker.pull`). |
| a→h | `action_log` | `{id, ts, chunk}` | **No `seq`**, never buffered. |
| a→h | `action_result` | `{seq, ts, id, ok, result, error}` | Sequenced. `result` is a free-form object. |
| a→h | `hello` | `caps: [..., "docker.control", "host.control"]` | Without the cap the UI offers no actions for that node. |

Agent action kinds (F9): `docker.start`, `docker.stop`, `docker.restart`,
`docker.pause`, `docker.unpause`, `docker.kill`, `docker.pull`,
`docker.inspect`, `docker.logs`. Params always carry `container_id` and `name`
(the agent uses the id, falls back to the name). `docker.stop`/`restart` accept
`timeout` (seconds). `docker.pull` accepts `image` (defaults to the container's).
`docker.logs` accepts `tail` (lines) and streams `action_log` chunks until
cancelled; its result is `{}`. `docker.inspect` returns
`{image, image_id, created, env: [{name, value}], mounts: [{source, destination, mode}],
ports, network_mode, restart_policy, labels, cmd, entrypoint, user, tty}`.

## Hub API (F9)

All control endpoints live under `/api/v1`. `require_operator` applies to the
ones marked **op**; in `off` mode they return 404.

| Endpoint | Purpose |
|---|---|
| `GET /control` | `{"mode": "off"\|"key"\|"open"}` — never the key. Open. |
| `POST /control/verify` **op** | 204 when the header is accepted (always in `open`), 403 otherwise. The SPA calls it once before storing the key in `sessionStorage`. |
| `POST /actions` **op** | Body `{kind, target, params?}` → 202 + Action. Unknown kind → 422; target whose node has no `docker.control` → 409. |
| `GET /actions?target=&kind=&status=&limit=` | Newest first. Open (it is history). |
| `GET /actions/{id}` | Action. |
| `GET /actions/{id}/log` | `text/plain`, the persisted log. |
| `POST /actions/{id}/cancel` **op** | Best effort → 202. |
| `WS /api/ws/actions/{id}` | Replays the buffered log as `{"log": chunk}` frames, then live chunks, then `{"status": ..., "error": ..., "result": ...}` and closes. Open. |
| `WS /api/ws/logs` | Live container logs. First client frame `{"operator": key, "target": ..., "tail": 200, "pod"?: ..., "container"?: ..., "previous"?: bool}`; the hub answers `{"ok": true}` or `{"error": ...}` + close. Then `{"log": chunk}` frames, `{"end": true, "reason": ...}` on stream end. Docker targets stream through the agent (`docker.logs`), k8s targets through `pods/log?follow=true`. |
| `GET /inspect?target=` **op** | Docker: live `docker.inspect` through the agent (values of env vars whose names match `PASS\|SECRET\|TOKEN\|KEY\|PWD` are masked as `•••` with `masked: true`). k8s: `describe` — pods with per-container states (`waiting.reason`, `terminated.reason`, exit codes, restarts) and the last 20 Warning events of the workload. |

Action JSON:

```json
{"id": 12, "kind": "docker.restart", "target": "docker:<node_uuid>:<container_name>",
 "params": {}, "status": "queued|running|succeeded|failed|cancelled|unknown",
 "requested_ip": "100.64.0.9", "created_at": 1756100000, "started_at": 1756100001,
 "finished_at": 1756100004, "result": {}, "error": null, "log_bytes": 512,
 "label": "restart romm"}
```

Targets:

- `docker:<node_uuid>:<container_name>` — the name is the stable key (ids
  change on recreation; the hub resolves the current id from `containers`).
- `k8s:<cluster_id>:<kind>:<namespace>:<name>` with kind in
  `deployment|statefulset|daemonset|cronjob|pod`.
- `node:<node_uuid>` (F14 host actions).

Hub action kinds (F9): the `docker.*` kinds above (except `inspect`/`logs`,
which are queries and streams, not persisted actions), plus `k8s.restart`
(rolling pod deletion, waits for `readyReplicas >= replicas`, 5 min timeout),
`k8s.pod.delete`, `k8s.cronjob.run` (creates a Job from the CronJob's
`jobTemplate`, named `<cronjob>-manual-<unix ts>`, with an `ownerReference` to
the CronJob so the watcher records the run like a scheduled one; result
`{"job": name}`).

Bus events: `action.started`, `action.finished`, `action.failed` — payload
`{id, kind, target, label, node_uuid?, cluster_id?, duration_s?, error?}`.
Persisted in `events`; `action.failed` is `warning`. Alert rules can match
them like any other topic.

### RBAC

`examples/k8s/rbac-operator.yaml` — a second ServiceAccount for clusters where
the control plane is wanted. On top of the viewer: `pods: delete`,
`pods/log: get`, `pods/exec: create` (F14), `jobs: create, delete`,
`applications.argoproj.io: get, list, watch, patch` (F10). Deliberately **no**
`patch` on deployments: version and replicas live in Git.

## F10 — GitOps (contract)

### Configuration

| Env | Meaning |
|---|---|
| `BIFROST_GITOPS_REPO` | Repo URL. `https://…` with `BIFROST_GITOPS_TOKEN` (pushed as `x-access-token:<token>@`), or `git@host:owner/repo.git` with `BIFROST_GITOPS_SSH_KEY` (path to a deploy key with write access, mounted into the hub). Unset → the declarative layer does not exist: no versions, no drift. |
| `BIFROST_GITOPS_BRANCH` | Deploy branch (`main`). Commits go straight there (D2). |
| `BIFROST_GITOPS_AUTHOR` | `bifrost <bifrost@localhost>` — commit author; the action id and requester IP go in the commit body. |
| `BIFROST_GITOPS_K8S_LAYOUT` | Where an app's kustomize folder lives: `k8s/{namespace}/{app}`. Used only as a fallback — the real mapping comes from ArgoCD Applications (`spec.source.path`) and from scanning the repo for the manifest. |
| `BIFROST_GITOPS_ARGO_LAYOUT` | `k8s/admin/argocd/applications/{namespace}/{app}.yaml` (F12 scaffold). |
| `BIFROST_GITOPS_FETCH_INTERVAL_S` | Fetch cadence for drift (300). |

The clone lives in `/data/gitops/repo`. The hub image carries `git` and `ssh`.

### `app/gitops/` (hub)

- `repo.py` — `GitRepo`: `ensure()` (clone or fetch; `git fetch origin && git reset --hard origin/<branch>` — the hub never holds local state, every commit is pushed at once); `head() -> sha`; `read(path) -> str`; `ls(path) -> list[str]`; `commit(files: dict[path, content], message, body) -> sha` (write, `git add`, `git commit --author`, `git push`; on a non-fast-forward rejection re-ensure and retry the edit callback up to 3 times); `revert(sha, message) -> sha`; `log(path, limit)`; `is_ancestor(a, b)`; `behind(sha) -> int | None` (`rev-list --count sha..origin/branch`, None when the sha is unknown locally). All git calls via `asyncio.create_subprocess_exec`, `GIT_TERMINAL_PROMPT=0`, token never on the command line (the remote URL is set once in the clone's config; `git remote set-url` on every ensure so a rotated token takes effect), never logged.
- `worker.py` — one `asyncio.Lock` around every write; `fetch_loop` every `gitops_fetch_interval_s` publishing `gitops.status` `{head, fetched_at, error}` on change.
- `files.py` — pure text functions, tested without git: `find_images(text, fmt)` → `[{"line": n, "image": ref, "container": name|None, "doc": index}]` for k8s manifests (`image:` lines inside `containers:` / `initContainers:` of Deployment/StatefulSet/DaemonSet/CronJob docs; `container` = the `- name:` of that container) and compose files (`services.<svc>.image`; `container` = service name); `replace_image(text, line, new_ref)` → text with only that line changed (quotes and indentation preserved); `set_replicas(text, workload_name, n)` and `set_suspend(text, cronjob_name, bool)` (find the doc by kind+name, edit the spec-level line, insert after `spec:` when absent) — they raise `ValueError` when the doc or line cannot be found unambiguously.
- `mapping.py` — resolves a target to its Git location:
  - k8s: `k8s_argo_apps` row whose `path` folder contains a manifest with that kind+name (scan the folder's `*.yaml`); else scan `k8s/**/*.yaml` for the manifest; else the layout template. Result `{"path": folder, "file": manifest, "argo": app name|None}`.
  - docker: the container's `compose` info: its `remote` must match `gitops_repo` (normalized: scheme, `.git`, user, `github.com:` vs `/` all ignored) — then `file = rel_path + "/" + relpath(config_file, working_dir)` for the first config file that declares the service; `{"path": rel_path, "file": ..., "service": service}`. A container whose clone is another repo, or not a clone, has no Git location (`git: null`).
- `models`: `GitopsCommit` (table `gitops_commits`: id, sha, message, kind, target, files_json, action_id, created_at, reverted_by) and `K8sArgoApp` (table `k8s_argo_apps`: id, cluster_id, name, path, repo_url, target_revision, sync_status, health_status, revision, operation_json, conditions_json, updated_at; unique (cluster_id, name)). One Alembic migration.

### ArgoCD (hub)

- The watcher lists `/apis/argoproj.io/v1alpha1/applications` (all namespaces; a 404 means no ArgoCD — skip silently) and syncs `k8s_argo_apps`. `mapper.map_argo_app(obj)`.
- `app/k8s/argo.py`: `refresh(cluster_id, name, hard=False)` — merge-patch `metadata.annotations["argocd.argoproj.io/refresh"] = "normal"|"hard"`; `sync(cluster_id, name, prune=True)` — merge-patch `{"operation": {"sync": {"prune": prune, "revision": "<targetRevision>"}, "initiatedBy": {"username": "bifrost"}}}`; `wait_synced(cluster_id, name, sha, log, timeout=600)` — poll the Application every 5 s until `status.sync.revision` is `sha` or a descendant of it (`repo.is_ancestor(sha, revision)`) AND `status.health.status == "Healthy"`; `Degraded` after the revision is reached → raise with the app's `status.conditions` and the `describe` warning events. Applications live in the `argocd` namespace by default; use the row's namespace.
- Cards (`k8s_services_list`) gain `argo: {name, sync, health, revision} | null`; `git` and `drift` (below).

### Card fields (both sources)

```json
"git":   {"path": "k8s/apps/romm", "file": "k8s/apps/romm/deployment.yaml",
          "image": "rommapp/romm:5.2.0", "line": 91, "argo": "romm"}      // or null
"drift": {"kind": "image", "git": "rommapp/romm:5.3.0", "running": "rommapp/romm:5.2.0"}  // or null
"compose": {"project": "bifrost", "service": "bifrost-hub", "working_dir": "/home/x/ginnugagap/docker/bifrost", "file": "docker/bifrost/docker-compose.hub.yml"}   // docker only, or null
"clone": {"remote": "git@github.com:o/r.git", "head": "bb933a4…", "branch": "main", "behind": 3, "tracked": true}   // docker only, or null; tracked = remote is the gitops repo
```

`git.image` is what the repo says for this container (first image of the workload, or the one whose `container` name matches); `drift` compares it with the running image (tag part; a digest-pinned runtime image never drifts).

### Hub action kinds (F10)

| Kind | Target | Params | Does |
|---|---|---|---|
| `gitops.image.set` | docker / k8s | `{image, deploy?: true, container?}` | Replaces the image line in Git (`chore(<app>): <name> <old> → <new>`), records `gitops_commits`, then when `deploy`: k8s → `argo.refresh` + `wait_synced`; docker → `compose.deploy` on the node (below). `deploy: false` is *adopt into Git* (write the running tag, deploy nothing). Result `{commit, file, old, new}`. Timeout 15 min. |
| `gitops.revert` | docker / k8s | `{commit}` | `git revert` of a commit this hub made for this target, then the same follow-up. Marks the original row `reverted_by`. |
| `compose.deploy` | docker | `{service?: bool}` (default: only this container's compose service) | Agent action `compose.deploy` (below); the log is the helper's output. Refuses (409 at validation) when the container has no compose info or its clone is not the gitops repo (`clone.tracked` false). |
| `docker.recreate` | docker | `{image?}` | Agent action `docker.recreate` — Watchtower-style, only for containers **without** compose info (validation refuses otherwise: "managed by compose — change the image in Git"). |
| `argo.refresh` | k8s | `{hard?: false}` | Refresh the workload's Application. |
| `argo.sync` | k8s | `{}` | Sync it and `wait_synced` to the current target revision. |

### Agent (F10)

- `ContainerInfo.compose` from the `com.docker.compose.project`, `.service`, `.project.working_dir`, `.project.config_files` labels; the clone from walking up `HOST_ROOT + working_dir` to a `.git` directory: `remote` = `[remote "origin"] url` of `.git/config`, `branch`/`head` from `.git/HEAD` (+ `refs/heads/<b>` or `packed-refs`). Pure file parsing, no git binary. Cached per working_dir for 60 s.
- Action `compose.deploy` params `{working_dir, config_files, service?, pull?: bool}`: runs the helper image `ghcr.io/zurdi15/bifrost-deploy:<agent version>` (`latest` for `dev`; override `BIFROST_AGENT_DEPLOY_IMAGE`) through the Engine API — pull the image if missing, create a container with binds `/var/run/docker.sock:/var/run/docker.sock` and `<working_dir>:<working_dir>`, `WorkingDir`, `User` = uid:gid of the working_dir on the host, `HOME=/tmp/home` with the owner's `~/.ssh`, `~/.gitconfig` and `~/.git-credentials` bind-mounted read-only under it when they exist (home resolved from the host's `/etc/passwd`) — the pull authenticates exactly as that person would at the terminal; `GIT_SSH_COMMAND=ssh -o StrictHostKeyChecking=accept-new`; `Cmd` = one shell script: `git status --porcelain` non-empty → print it, exit 3; `git pull --ff-only`; `docker compose -f … up -d [service]` (with `--pull always` when `pull`); stream its logs into `action_log`; wait; remove. Helpers carry `bifrost.helper=true`; any the agent is not itself driving and that is not running (a create the daemon finished after the agent gave up on it, a remove that timed out, an agent that died mid-run) is removed on agent start and every 10 minutes. Exit 3 → `action_result{ok:false, error:"working tree has local changes — reconcile the clone by hand"}`, other non-zero → `error:"helper exited N"`. Result `{exit_code, head}` (head printed by the script as the last line `HEAD <sha>`).
- Action `docker.recreate` params `{container_id, image?}`: inspect (full), pull, stop, rename old to `<name>-old-<ts>`, create with the same Config/HostConfig/NetworkingConfig and the new image, start, remove old on success (on failure: remove the new one, rename the old back, start it). Log every step.
- Action `host.repo` params `{working_dir}`: helper `git status --porcelain && git rev-parse HEAD` → result `{dirty, changes: [...], head, branch}`.

### API (F10)

| Endpoint | Purpose |
|---|---|
| `GET /gitops` | `{configured, repo (token stripped), branch, head, fetched_at, error}` |
| `GET /gitops/commits?target=&limit=` | `GitopsCommit` rows, newest first: `{id, sha, message, kind, target, files, action_id, created_at, reverted_by}` |
| `GET /gitops/service?target=` | The mapping + files: `{git, drift, argo, files: [{path, size}], images: [{file, line, image, container}]}` |
| `GET /gitops/file?path=` **op** | `text/plain` content of one repo file (read-only, path must be inside the clone) |
| `GET /gitops/history?path=&limit=` | `git log` of one path: `[{sha, ts, author, message}]` |
| `GET /k8s/argo` | `k8s_argo_apps` rows |

Bus: `gitops.commit` `{sha, message, kind, target, action_id}` (persisted, info), `gitops.status` `{head, fetched_at, error}` (category events), `k8s.argo.updated` `{cluster_id}` (category k8s; the UI re-snapshots like on `k8s.synced`).

## F11 — Updates (contract)

Manual only (D7): the registry proposes, a person clicks. `app/registry/`
replaces `app/updates/watcher.py` (same module path kept as a thin shim for
`results` until nothing imports it).

### Data

- `image_tags` — `image` (repo without tag), `tag`, `digest` (manifest digest
  from `HEAD /v2/<repo>/manifests/<tag>`, only fetched for tags that are
  running somewhere), `first_seen`, `last_seen`; unique `(image, tag)`.
- `update_policies` — `subject` (a target string, or `*` for the global
  default), `track` ∈ `pinned|patch|minor|major|digest`, `ignore_re`,
  `updated_at`. Built-in default when no `*` row: `track=major`,
  `ignore_re=(?i)(rc|beta|alpha|dev|nightly|preview)`.
- `ContainerInfo.image_digest` (agent, additive): the `RepoDigests[0]` of the
  container's image as pulled (`GET /images/<id>/json`), cached per image id.
  k8s pods carry it in `status.containerStatuses[].imageID` (`repo@sha256:…`,
  with an optional `docker-pullable://` prefix) — stored per container state.

### Sweep

`sweep_once()` every 6 h (`REGISTRY_INTERVAL_S`), 90 s after boot, and on
`POST /updates/sweep`. Collects every distinct image across `containers` and
`k8s_workloads.images_json`; per repo lists tags as today (Docker Hub v2 API
for `docker.io`, registry v2 `tags/list` with an anonymous pull token
elsewhere; up to 300 tags), upserts `image_tags`; for each *running* tag with
a `digest` policy (or a non-semver tag) `HEAD`s the manifest (Accept: OCI
index, Docker manifest list, v2 manifest) and stores the digest. Per-repo
failures are logged at debug and skipped; a 429 stops the sweep early and
doubles the next interval once. Publishes `image.update` per **new** best
candidate (unchanged from today's payload plus `target`, `kind`) and
`updates.swept {checked, updates}` at the end.

### Candidates

`candidates(current_tag, tags, policy) -> {patch, minor, major, digest}` with
the tag **shape** preserved: same `v` prefix, same number of numeric
components, same suffix presence (`10.10.3-ls250` only competes with
`X.Y.Z-lsNNN`; `5.2.0` never proposes `5.3.0-rc1`); `ignore_re` filters;
`track` caps what the card shows (`update` = best allowed candidate,
`update_kind` = its class). `pinned` shows nothing; `digest` compares the
stored manifest digest with the running `image_digest` and proposes "new
build" (`update` = same tag, `update_kind: digest`).

### API

| Endpoint | Purpose |
|---|---|
| `GET /updates` | Every service with a comparable image: `{target, name, node_name, source, image, current, image_digest, candidates: {patch, minor, major, digest}, update, update_kind, policy: {track, ignore_re, inherited}, git: bool, checked_at}` |
| `PUT /updates/policy` **op** | `{subject, track, ignore_re?}`; `subject: "*"` sets the default |
| `DELETE /updates/policy/{subject}` **op** | Back to inherited |
| `POST /updates/sweep` **op** | 202, runs a sweep in the background |
| `POST /updates/apply` **op** | `{items: [{target, image}]}` → one action `gitops.update` (target `gitops:batch`, label "update N services"): **one commit** touching every file (`chore(images): romm 5.2.0→5.3.1, jellyfin …`), then follow-ups per item — `argo.refresh` + `wait_synced` per distinct Application, `compose.deploy` per distinct (node, project). Result `{commit, items: [{target, ok, error}]}`; the action fails if any follow-up fails (the commit stays; revert is offered). Items whose target has no Git location are refused at validation (422 naming them). |

Cards: `update` keeps its meaning (a tag), plus `update_kind`. UI: `/updates`
view (table by host/cluster, candidate chips, policy select, multi-select →
"Update N", "Check now"), a count badge on the nav icon, the Version tab's
tag datalist fed from `candidates`.

## F12 — New service and declarative edits (contract)

### Templates

`hub/app/gitops/templates/` (shipped) with overrides under
`/data/gitops/templates/` (same file names win). Python `string.Template`
(`$name`, `$namespace`, `$image`, `$port`, `$host`, `$volumes_base`, …);
files: `k8s/deployment.yaml`, `k8s/service.yaml`, `k8s/ingress.yaml`,
`k8s/configmap.yaml`, `k8s/secret.yaml`, `k8s/secret-generator.yaml`,
`k8s/kustomization.yaml`, `k8s/application.yaml`, `docker/service.yml`
(one compose service block). `examples/gitops/templates/` mirrors them for
documentation, and its README lists every placeholder: scalars come from the
wizard, `*_block` placeholders are fragments the hub pre-renders (YAML has no
conditionals) — empty or fully indented. Settings: `BIFROST_GITOPS_VOLUMES_BASE` (`/srv/volumes/{namespace}/{app}`),
`BIFROST_GITOPS_INGRESS_CLASS` (`traefik`), `BIFROST_GITOPS_INGRESS_ANNOTATIONS`
(YAML map, default `traefik.ingress.kubernetes.io/router.entrypoints: web,websecure`),
`BIFROST_GITOPS_ARGO_REPO_URL` (defaults to the gitops repo URL without token).

### Scaffold

`POST /gitops/scaffold/preview` **op** and action kind `gitops.app.create`
share one body:

```json
{"kind": "k8s", "cluster_id": 1, "namespace": "apps", "name": "paperless",
 "image": "ghcr.io/paperless-ngx/paperless-ngx:2.14.7", "port": 8000,
 "host": "paperless.example.net",            // "" = no ingress
 "volumes": [{"name": "data", "mount": "/usr/src/paperless/data", "path": ""}],   // path "" → volumes_base/<name>
 "env": {"PAPERLESS_URL": "https://paperless.example.net"},
 "secrets": {"PAPERLESS_SECRET_KEY": "…"},   // encrypt-only, D5
 "resources": "M",                            // S: 50m/64Mi–300m/256Mi · M: 100m/128Mi–500m/512Mi · L: 250m/256Mi–2000m/2Gi
 "meta": {"group": "apps", "icon": "", "hide": false},
 "replicas": 1}
```

and for Docker `{"kind": "docker", "node_uuid": "…", "project_dir": "docker/paperless" (repo path), "compose_file": "docker-compose.yml", "name", "image", "port", "env", "volumes": [{"path", "mount"}], "restart": "unless-stopped", "labels": {"bifrost.group": "…"}}`.
Preview returns `{files: {path: content}, warnings: [..]}` (existing path →
422 "app already exists"). The action commits those files
(`feat(<ns>): add <name>`), then for k8s waits until the root app has created
the Application and it is Healthy (`wait_synced` on the new app, 15 min);
for Docker runs `compose.deploy` on the node with `{service: false}` — a new
project dir has no container yet, so the params come from the repo path (the
agent's clone root + project_dir).

Secrets: the hub image carries `sops` (pinned release, amd64+arm64). The
repo's `.sops.yaml` gives the age recipient for the target path (first
`creation_rules` entry whose `path_regex` matches); the plaintext manifest is
encrypted with `sops --encrypt --age <recipient> --encrypted-regex '^(data|stringData)$'`
in a temp dir and only the ciphertext is written. Without `.sops.yaml` or
`sops`, scaffold refuses secrets with a clear warning and still creates the app.

### Declarative edits (hub action kinds)

| Kind | Target | Params | Does |
|---|---|---|---|
| `k8s.scale` | k8s deployment/statefulset | `{replicas}` | `set_replicas` in the manifest → commit `chore(<app>): scale <name> to N` → refresh + `wait_synced`. `0` pauses (the card already renders `paused`). |
| `k8s.cronjob.suspend` | k8s cronjob | `{suspended: bool}` | `set_suspend` → commit → refresh. |
| `gitops.config.set` | k8s | `{data: {key: value \| null}, restart: true}` | Edits the app's ConfigMap (`configmap.yaml` in the app folder; keys added/replaced/removed, values always double-quoted) → commit → refresh + wait → `rolling_restart` when `restart`. |
| `gitops.secret.set` | k8s | `{data: {key: value}}` | Rewrites the app's `secret.yaml` **entirely** (values are write-only: sops only exposes key names, never values), encrypts, ensures `secret-generator.yaml` + a `generators:` entry in `kustomization.yaml` → commit → refresh + wait → rolling restart. |
| `gitops.app.remove` | k8s / docker | `{}` | k8s: delete the app folder and its Application file → commit `chore(<ns>): remove <name>` → wait until the Application is gone (the finalizer prunes resources; hostPath data untouched). Docker: remove the service block from the compose file → commit → agent `docker.stop` + `docker.remove` (new agent kind `docker.remove {container_id}`, removes the container, keeps volumes) → `compose.deploy`. |

API helpers: `GET /gitops/config?target=` → `{configmap: {file, data}, secret: {file, keys}}` (secret keys only).

UI: `/services/new` wizard (kind, destination, name, image with tag datalist,
port, host derived from `service_domain`, volumes, env, secrets, resources,
meta) with a diff preview step (files as tabs, mono) and a submit that opens
the action in the tray; Version tab gains a replicas stepper (k8s) and a
suspend toggle (cronjobs; also in Jobs view); Config tab gains a ConfigMap
key/value editor and a write-only Secret editor; the ⋯ menu gains "Remove
service" (danger, type the name to confirm).

## F13 — Automation (contract)

- **Clone health.** Every `gitops_fetch_interval_s` the hub asks each node
  with `docker.control` for `host.repo` once per clone: tracked compose
  projects are grouped by their clone's root (`working_dir` minus the
  reported `rel_path`), and the clone is asked from its first project's
  directory (`s-` ids, never persisted). Every project in the clone keeps the
  answer in memory for its card: `clone.dirty`, `clone.changes` (count),
  `clone.behind` (from the reported head). The clone's transitions publish,
  once, `gitops.clone.dirty` / `gitops.clone.behind` / `gitops.clone.clean`
  `{uuid, node_name, project, projects, working_dir, behind, changes}`, where
  `working_dir` is the clone's root, `projects` the compose projects in it and
  `project` their names joined
  (persisted, dirty/behind are `warning`) — an alert rule on them is the
  "pigateway has hand edits" notification the outage post-mortem asked for.
  `GET /gitops/clones` lists them.
- **Canary rollback.** When a deploy follow-up fails after the commit
  (`wait_synced` Degraded/timeout, `compose.deploy` non-zero), the action's
  `result.rollback` carries `{commit, revert_kind: "gitops.revert"}`; the tray
  and the Version tab render a "Roll back" button on that action. Nothing
  reverts by itself (D7 spirit).
- **Other clients of the hub API**: any script with a service token calls
  `GET /snapshot`, `GET /updates`, `POST /actions`, `GET /k8s/argo` instead of
  `kubectl`. Bifrost's side of this is only that every action carries
  `requested_ip` and an optional `params.requested_by` string (free text,
  shown in the timeline after the token's name). The reference deployment's
  Telegram bot did this until the Android app (F20) replaced it in 0.36.

## F14 — Terminal, config editor, host (contract)

### Terminal

`WS /api/ws/exec` — first client frame
`{"operator": key, "target": ..., "cmd": ["/bin/sh"], "pod"?: ..., "container"?: ..., "cols": 120, "rows": 32}`;
hub answers `{"ok": true}` or `{"error"}` + close. Then binary frames both
ways: client → hub raw stdin bytes; hub → client raw output bytes. Text
frames from the client carry control: `{"resize": {"cols", "rows"}}`.
Server ends with a text frame `{"end": true, "exit_code": n}`.

- Docker: agent kind `docker.exec` params `{container_id, cmd, tty: true, cols, rows}`.
  The agent creates the exec (`POST /containers/{id}/exec` with
  AttachStdin/Stdout/Stderr, Tty), starts it on a raw unix connection
  (`Connection: Upgrade` + `Upgrade: tcp` hijack), pumps output into
  unsequenced `action_bytes` frames `{id, data: base64}` and reads input from
  `action_input` frames `{id, data: base64}` / `{id, resize: {cols, rows}}`
  (`POST /exec/{id}/resize`). Cancel (`action_cancel`) closes the session.
  New protocol frames (additive): h→a `action_input`, a→h `action_bytes`.
- k8s: the hub opens `pods/exec` on the API server over WebSocket
  (`websockets` dependency; subprotocol `v4.channel.k8s.io`, channels 0
  stdin / 1 stdout / 2 stderr / 4 resize as JSON `{"Width","Height"}`), with
  the cluster's auth (bearer token or client cert). `tty=true`, `stdin=true`,
  `command` from `cmd`.
- Every session is an `Action` row (`kind: docker.exec` / `k8s.exec`, target,
  requester, duration, `result: {exit_code, bytes_in, bytes_out}`) — the
  timeline shows who opened a shell where and for how long; the transcript
  itself is **not** stored.
- UI: a **Terminal** tab in the drawer (xterm.js: `@xterm/xterm`,
  `@xterm/addon-fit`), pod/container selectors for k8s, shell selector
  (`/bin/sh`, `/bin/bash`, custom), operator-gated.

### Config editor

`PUT /gitops/file` **op** `{path, content, message?}` is action kind
`gitops.file.set` (target derived from the path's owner: the app whose folder
or compose project contains it; `gitops:file` when none): commit
`chore: edit <path>` (or the message), then the owner's follow-up
(`argo.refresh` + `wait_synced`, or `compose.deploy` of that project). Binary
files and paths outside the clone are refused; a stale base (the file changed
in Git since it was loaded — `base_sha` param) → 409 with the current content.
UI: the Config tab's viewer becomes an editor (mono textarea with line
numbers) with a line diff preview before "Commit".

### Host actions

Agent capability `host.control` (`BIFROST_AGENT_HOST_CONTROL=true`, requires
`pid: host` and `privileged: true`): kinds `host.reboot`, `host.shutdown`
run `nsenter -t 1 -m -u -i -n -p -- systemctl <reboot|poweroff>` (fallback
`/sbin/reboot` / `/sbin/poweroff` when systemctl is absent); the agent image
adds `util-linux-misc` for `nsenter`. Hub kinds `host.reboot` / `host.shutdown`
on `node:<uuid>` targets (validation: cap present); the action succeeds when
the agent's result arrives or the socket closes within 30 s (a reboot kills
the agent before it can answer — the hub treats "socket closed after the
frame was sent" as success and the row says so). UI: on the node page, behind
a type-the-node-name confirmation.

## F15 — Beyond (contract)

- **Backups** (Storage page, web and app): `GET /k8s/backups` lists the CronJobs that
  take them (`bifrost.backup: "true"` as annotation or label; without it, a name that
  contains "backup"; `"false"` opts out), each with its last run, its last good one
  (duration, and size when the Job's log has a `bifrost.size=<bytes>` line, which is kept
  with the run), the next one (cron expression evaluated hub-side, timezone from the
  CronJob) and `overdue`. Late is read off the schedule, with nothing to configure: a fire
  time and its grace (a quarter of the interval, 1 h to 12 h) went by and no run has
  succeeded since. `backup.overdue` (warning) and `backup.recovered` on transition,
  compared with what was last told, so a hub restart loses none.
- **Live vs Git**: `GET /gitops/diff?target=` → `{file, doc, live_yaml, git_yaml, diff}`:
  the live object fetched from the API server, normalized the way
  `kubectl neat` does (drop `status`, `metadata.managedFields`,
  `metadata.uid/resourceVersion/creationTimestamp/generation`,
  `kubectl.kubernetes.io/last-applied-configuration`, ArgoCD tracking
  labels/annotations, defaulted fields the manifest does not set — keys
  absent from the Git doc are dropped from the live doc before diffing) vs
  the manifest doc from Git, as a unified diff. UI: a **Diff** tab in the
  drawer (k8s only) with a side-by-side mono view; a "drifted" chip on the
  card when the diff is non-empty and Argo says Synced (i.e. drift that Argo
  ignores).
- **YAML viewer**: `GET /k8s/yaml?target=` **op** → the live object as YAML
  (secrets' `data` values masked). UI: the Diff tab's "live" side is that.

## Schema additions

| Table | Content |
|---|---|
| `actions` | id, kind, target, label, params_json, status, requested_ip, created_at, started_at, finished_at, result_json, error, log (≤ 256 KB). |
| `k8s_pods.container_states_json` | per container: name, ready, restarts, state (`running\|waiting\|terminated`), reason, message, exit_code. |
| `image_tags` (F11) | image, tag, digest, first_seen, last_seen. |
| `update_policies` (F11) | subject, track (`pinned\|patch\|minor\|major\|digest`), ignore_re. |
| `gitops_commits` (F10) | sha, message, files_json, action_id, kind, reverted_by. |
| `k8s_argo_apps` (F10) | cluster_id, name, path, sync_status, health_status, revision, operation_json, conditions_json. |

## UI

- **Cards**: a ⋯ menu with the actions that apply (by `source`, agent
  capability and policy). New chips: failure reason, drift, Argo sync/health
  (F10). Dangerous actions confirm inline, not in a modal.
- **Service drawer** `/services/:id`: tabs *Overview · Logs · Version (F10/F11)
  · Config (F10/F14) · History*.
- **Action tray**: bottom-right, like the mobile dock — running actions with
  live log, result, link. Toasts come from the bus, so actions started by the
  app or a script show up too.
- **Timeline** `/events`: events, actions, commits, syncs.
- **Operator mode**: the first action asks for the key once
  (`sessionStorage`); with the control plane off, the menus do not exist.
- **Updates** `/updates` (F11), **New service** wizard (F12), **Terminal** in
  the drawer (F14).

## Phases

| Phase | Scope |
|---|---|
| **F9 — Control base** | Actions framework, operator gate, agent `docker.control` with ephemeral actions and logs, `k8s/ops` (restart, logs, run CronJob, delete pod, describe), operator RBAC, card menus, drawer (Overview/Logs/History), action tray, `/events`. |
| **F10 — GitOps** | Clone + worker, bump/pin/rollback for k8s and Docker, compose metadata in the agent, `bifrost-deploy` image and `compose.deploy`, drift (image and clone) with *adopt into Git*, Application watch with refresh/sync, commit → sync → healthy follow-up, Version tab. |
| **F11 — Updates** | Persistent registry with digests and k8s coverage, policies, `/updates` with multi-select and a single commit, new alert topics. |
| **F12 — New service** | Wizard with diff preview, configurable templates in `examples/gitops/templates`, scale/suspend/ConfigMap through Git, remove app, encrypt-only secrets. |
| **F13 — Automation** | Host clone health as an alert, canary rollback offered after a failed deploy, external clients of the hub API. |
| **F14 — Terminal and host** | Web terminal (`docker exec`, `pods/exec`), config editor in Git for any file of an app folder, host reboot/shutdown through the agent (`host.control`). |
| **F15 — Beyond** | Backups widget (last run size/duration, alignment between cluster and NAS schedules), live-vs-Git YAML diff for any k8s resource, YAML viewer. |

## Risks

| Risk | Mitigation |
|---|---|
| The hub writes to the repo that runs the homelab. | Token scoped to contents; every commit carries the action id; `gitops_commits` makes anything it did revertible; the clone under `/data` is recreated if corrupt. |
| selfHeal undoes actions that looked fine. | Nothing selfHeal would revert is offered through the API. |
| A deploy tramples local edits on a host. | The helper aborts on a dirty tree and shows it; the drift chip warns first. |
| Docker Hub rate limits. | 6 h cache per image, backoff, digests only for mutable tags, no full sweep on start. |
| No users, so no "who". | Source IP on every action; the operator key can become per-person later. |
| The hub restarts mid-action. | Actions are rows; on start, `running` rows are re-adopted where a follow-up is possible, else marked `unknown`. Agent results travel with `seq`. |
| Single-node cluster: restart is downtime. | The confirmation says so ("1 replica: brief outage"); pausing is explicit and declarative. |
