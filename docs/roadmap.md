# Roadmap

All planned phases are built:

- **F0 — Foundation**: monorepo, design system + Storybook, multi-arch Dockerfiles, CI,
  hub skeleton with Alembic + EventBus, agent skeleton.
- **F1 — Nodes & live metrics**: protocol v1 (enroll, seq/ack with ring-buffer resume,
  heartbeat), system collectors, batched metrics store, UI WebSocket, node cards with
  heartbeat pulse / gauges / streaming sparklines / down flatline, node detail with hero
  morph.
- **F2 — Docker discovery**: unversioned Engine-API client over the socket, live lifecycle
  events + debounced reconcile, `bifrost.*` labels, Services section.
- **F3 — Time series**: raw→1m→1h downsampler with retention, res=auto queries,
  filesystems with NFS stale detection, uPlot history panels with zoom.
- **F4 — Disks**: smartctl JSON collector, per-serial disk upsert + temperature history,
  Storage view with SMART detail and pre-fail highlighting.
- **F5 — Kubernetes**: agent-side cluster detection (k3s/kubeadm/k0s markers), hub-side
  auto-registration with localhost URL rewrite, per-cluster inventory sync,
  CronJob/Job run history with events, Jobs view.
- **F6 — Agentless endpoints**: http/tcp/ping checks from the hub (the HAOS path),
  latency history, endpoint node cards, inline creation form.
- **F7 — Widgets**: hub-side widget type registry (weather via cached Open-Meteo proxy,
  clock), widgets CRUD + data dispatch, dashboard layout persistence, Ambient section
  with edit mode (add/reorder/resize/configure/remove).
- **F8 — Alerting**: EventBus-subscribing rules engine with per-subject cooldowns,
  ntfy + webhook notifiers, rules CRUD + test endpoint, Alerts view.

## Shipped after the initial phases

- Service customization from the UI (overrides) and via `bifrost.*` labels/annotations
  in Docker **and** Kubernetes; auto-icons from the selfh.st index.
- Kubernetes workloads as dashboard service cards (one per deployment, ingress-derived
  URLs).
- Bookmarks: UI CRUD + declarative `bookmarks.yml` ingestion with live re-sync;
  UI edits write through to the file, so it always holds the full set.
- Nodes page split from the dashboard (services/bookmarks/widgets tabs + ambient rail),
  mobile glass dock, styled tooltips, node URLs.
- Home Assistant widget (entities via long-lived token, hub-proxied and cached).
- Tailnet section: hub-side Tailscale admin-API poller + best-effort ACL
  evaluator, rendered as an interactive constellation map — per-node
  reachability with ports, exit-node internet gate, device dossier. Optional
  (`BIFROST_TAILSCALE_API_KEY`); a fixture document drives the seeded demo.

## Control plane (F9–F15, shipped)

Design, decisions and the API/protocol contract: [control-plane.md](control-plane.md).
Git is the truth: ephemeral actions go straight to the runtime, everything that
must last is a commit in the GitOps repo. Every phase is opt-in
(`BIFROST_OPERATOR_KEY`, `BIFROST_AGENT_CONTROL`, `BIFROST_GITOPS_REPO`) and
additive — without them the hub behaves exactly as before.

- **F9 — Control base**: actions framework + operator key, agent
  `docker.control` (start/stop/restart/pause/kill/pull/inspect/logs), k8s
  ephemeral ops (rolling restart, run CronJob now, delete pod, describe,
  logs), operator RBAC, card menus, service drawer, action tray, events
  timeline.
- **F10 — GitOps**: repo clone + worker, image bump/pin/rollback for k8s and
  Docker, compose metadata from the agent, `bifrost-deploy` helper, drift
  (deploy from Git / adopt into Git), ArgoCD Application watch + refresh/sync,
  commit → sync → healthy follow-up.
- **F11 — Updates**: persistent registry (tags + digests, Docker and k8s),
  per-service policies, `/updates` with multi-select and a single commit.
- **F12 — New service**: wizard with diff preview, configurable templates,
  scale/suspend/ConfigMap through Git, remove app, encrypt-only secrets.
- **F13 — Automation**: host clone health (dirty / behind) as events and
  alerts, rollback offered after a failed deploy, `requested_by` on actions so
  a Telegram bot (or any client) shows up in the timeline.
- **F14 — Terminal and host**: web terminal (`docker exec`, `pods/exec`),
  config editor in Git, host reboot/shutdown through the agent.
- **F15 — Beyond**: backups widget (last run, size, next run, overdue),
  live-vs-Git diff and live YAML viewer for any k8s workload, "drifted" chip
  for drift ArgoCD ignores.

## Notifications and identity (F16–F21, in progress)

Design, decisions and contracts: [notifications.md](notifications.md). The hub becomes the
notification centre (inbox, catalogue in es/en, deploy detection, external producers) and
pushes to a companion Android app over Web Push; writes move from the operator key to OIDC
plus per-machine tokens.

- **F16 — Inbox and deploy events** *(implemented)*: notifications + deliveries, es/en catalogue,
  `deploy.*` from ArgoCD operations / Docker image changes / hub version, failing workloads,
  heartbeat to a dead-man's switch, Inbox view.
- **F17 — Identity** *(implemented)*: OIDC login (browser, app via one-time code), hub sessions, machine
  tokens, break-glass CLI; operator key deprecated.
- **F18 — Producer ingest** *(ingest implemented; key removal waits for the deployment)*: `POST /api/v1/notify`; operator key removed.
- **F19 — Devices and Web Push** (implemented): VAPID, device push subscriptions, payload v1, dismiss sync.
- **F20 — Android app** (`mobile/`) *(implemented; on-phone checks pending)*: Capacitor + Vue +
  Audhumla, UnifiedPush, biometric writes, signed APK per `mobile-v*` tag, connect by QR. Since
  0.2.0 every dashboard section is in the app too (native port, shared logic copied verbatim).
- **F21 — Parity** (implemented): threshold producers, mount events.

## Future ideas

- Streaming Kubernetes watches (resourceVersion resume) instead of the 30s poll.
- HAOS add-on wrapping the agent image ([haos.md](haos.md)).
- Per-container CPU/memory stats from the Docker stats API.
- Endpoint latency history (checks already record it — chart it like node metrics).
- Dashboard widgets for storage/backup summaries.
- Light theme (`html.bf-light` redefinition — tokens are ready).

Reading stays open by design (protection belongs to the network layer). Writing gets an
identity in F17: an OIDC login or a machine token instead of the shared operator key.
