# Bifrost — agent instructions

Self-hosted homelab dashboard. Two artifacts, both Docker-only: `bifrost-hub` (FastAPI +
SQLite + Vue SPA) and `bifrost-agent` (Go static binary). Agents push to the hub over an
outbound WebSocket. Full architecture: [docs/architecture.md](docs/architecture.md),
protocol: [docs/protocol.md](docs/protocol.md), roadmap: [docs/roadmap.md](docs/roadmap.md).

## Ground rules

- **Infrastructure-agnostic.** Never hardcode anything about a specific homelab (node names,
  IPs, Tailscale). The reference deployment lives only in `examples/`.
- **With OIDC, Bifrost is a service like any other: everything is behind the login.**
  Reading and writing both need a signed-in user or a machine token (`bfd_` app, `bfs_`
  service; `bfp_` producers only notify) — every API router depends on `require_member`,
  the live sockets check the handshake. Open: health, `/control`, the login itself,
  `POST /notify` (own token check) and the agents' socket (enroll token → per-agent token).
  `BIFROST_PUBLIC_READ=true` reopens reading only. Without OIDC (`off`/`key`/`open`) the
  dashboard stays readable as before. Writes go through `require_operate`; the operator key is gone (F18,
  [docs/notifications.md](docs/notifications.md)).
- **The protocol contract lives in `hub/app/ingest/protocol.py`** (Pydantic). The Go mirror
  is `agent/internal/protocol/`. Change both together; bump `PROTO_VERSION` on breaking
  changes (additive fields don't bump).
- **SQLite discipline.** `bifrost.db` = state/config, migrated with Alembic. `metrics.db` =
  time series, schema via `PRAGMA user_version` in code, single batched writer — never write
  to it from request handlers. Endpoints take their session as `SessionDep` (closes when the
  endpoint returns, not after the response); the event loop has its own small pool, so no
  `session_scope()` may span an `await` (`tests/test_db_pools.py` checks both).
- **All state changes go through the EventBus** (`hub/app/bus.py`) — that's what feeds the
  UI WebSocket, the `events` table, and the alert rules. Notifications (inbox, push to the
  Android app, external producers) are built on it: [docs/notifications.md](docs/notifications.md).
- **Control plane: Git is the truth** ([docs/control-plane.md](docs/control-plane.md)). Ephemeral
  actions (restart, logs, run job) may hit the runtime directly; anything ArgoCD's selfHeal or
  `compose up` would revert (images, replicas, suspend, config, new services) is a commit in
  the GitOps repo. Every write is an `Action` row, gated by `require_operator`, published as
  `action.*` on the bus. Docker is only ever touched by the node's own agent.

## Frontend rules

- Design tokens: `frontend/src/tokens/index.ts` is the source of truth →
  `npm run build:tokens` generates `src/styles/tokens.css` (never edit the generated file).
  The web is moving onto Audhumla (like the app): a `--bf-*` token with an Audhumla
  counterpart aliases its `--au-*` variable from the `bifrost` theme; only Bifrost's own
  (aurora, metric hues, "degraded"…) stay literal. New UI uses `Au*` components. Icons are
  Lucide (`@lucide/vue`), the same glyph the app uses for the same thing; type is Inter, with
  the theme's display face for `h1`–`h3`, as in the app.
  `npm run guard:tokens` enforces: no hex colors, no raw cubic-bezier, no `text-[..px]`
  outside the tokens; `var(--bf-aurora)` only inside `src/layouts/` (Bifrost's own pieces, BfSweep, BfNumberRoll, BfIcon, live in `src/components/`).
- Animations: CSS only (no GSAP/framer-motion/auto-animate). Only `transform`/`opacity`
  (+ SVG stroke). Animate entrances, never exits. The single `prefers-reduced-motion` guard
  lives in `src/styles/animations.css`.
- Two schemes, dark by default (`useScheme`, web and app), switched by variable redefinition
  under `<html data-scheme>`, never Tailwind `dark:` variants. A new literal colour in
  `tokens/index.ts` needs its value in `light` too; an `--au-*` alias follows by itself.
- Every metric value renders in mono with `tabular-nums`.
- **The Android app (`mobile/`) has every web feature.** A section, action or setting added to
  the web goes into the app in the same change, natively with Audhumla. Logic both need lives
  in `frontend/src/utils/` and is copied verbatim into `mobile/src/utils/` (a test checks it).

## Commands

```sh
cd hub && uv sync && uv run pytest                  # hub tests
cd hub && uv run uvicorn app.asgi:app --reload      # hub dev server (port 8000)
cd frontend && npm run dev                          # SPA dev (proxies /api to :8000)
cd frontend && npm run test && npm run typecheck    # vitest + vue-tsc
cd frontend && npm run storybook                    # Bifrost's own components (Audhumla has its catalog)
cd mobile && npm run test && npm run build          # Android app: vitest, then guard + vue-tsc + vite
cd mobile && npm run dev                            # the app in a browser on :5174 (native shim, /api → :8000)
docker run --rm -v $PWD/agent:/src -w /src golang:1.23-alpine go test ./...   # agent tests (no local Go)
cd notify && python3 -m unittest discover -s tests   # bifrost-notify (stdlib only, Python ≥ 3.10)
```
