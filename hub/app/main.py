import asyncio
import contextlib
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from app.actions import declarative as declarative_actions
from app.actions import docker as docker_actions
from app.actions import exec as exec_actions
from app.actions import fileedit as file_actions
from app.actions import gitops as gitops_actions
from app.actions import host as host_actions
from app.actions import k8s as k8s_actions
from app.actions.runner import ActionRunner
from app.agent_rpc import AgentRpc
from app.alerts.engine import alerts_engine
from app.alerts.thresholds import threshold_watch
from app.api import actions as actions_api
from app.api import alerts as alerts_api
from app.api import auth as auth_api
from app.api import bookmarks as bookmarks_api
from app.api import containers as containers_api
from app.api import devices as devices_api
from app.api import diff as diff_api
from app.api import disks as disks_api
from app.api import events as events_api
from app.api import gateway as gateway_api
from app.api import gitops as gitops_api
from app.api import health, nodes
from app.api import icons as icons_api
from app.api import k8s as k8s_api
from app.api import metrics as metrics_api
from app.api import notifications as notifications_api
from app.api import notify_ingest as notify_ingest_api
from app.api import tailnet as tailnet_api
from app.api import thresholds as thresholds_api
from app.api import tokens as tokens_api
from app.api import updates as updates_api
from app.api import widgets as widgets_api
from app.auth.deps import require_member
from app.bookmarks_file import bookmarks_file_watcher
from app.bus import EventBus
from app.checks.runner import checks_runner
from app.checks.services import service_checks
from app.config import settings
from app.control import router as control_router
from app.db import init_engine
from app.events import events_recorder
from app.events import retention_loop as events_retention
from app.gitops.worker import Gitops
from app.k8s.backups import backups_watch
from app.k8s.live import drift_watch
from app.k8s.watcher import K8sManager
from app.metrics.store import MetricsStore
from app.notify import inbox as notify_inbox
from app.notify.delivery import DeliveryWorker
from app.notify.dismiss import dismiss_subscriber
from app.notify.heartbeat import heartbeat_loop
from app.notify.version import check_upgrade
from app.registry.sweep import registry_watch
from app.tailnet.poller import tailnet_poll
from app.ws import action_ws, agent_ws, exec_ws, logs_ws, ui_ws
from app.ws.registry import AgentRegistry

logger = logging.getLogger("bifrost")


def run_migrations() -> None:
    from alembic.config import Config

    from alembic import command

    ini_path = Path(__file__).resolve().parent.parent / "alembic.ini"
    cfg = Config(str(ini_path))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{settings.state_db_path}")
    cfg.attributes["configure_logger"] = False
    command.upgrade(cfg, "head")


def create_app() -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        init_engine()
        run_migrations()
        if settings.operator_key:
            logger.error(
                "BIFROST_OPERATOR_KEY is no longer read and is ignored: log in with OIDC, "
                "and give scripts a service token "
                "(python -m app.cli token create --kind service --name NAME)"
            )
        if settings.control_mode == "oidc" and not settings.public_base:
            logger.error("BIFROST_OIDC_ISSUER is set without BIFROST_PUBLIC_URL: login will fail")

        app.state.bus = EventBus()
        app.state.agent_registry = AgentRegistry()
        app.state.metrics = MetricsStore(
            settings.metrics_db_path,
            retention={
                "raw": settings.retention_raw_h * 3600,
                "1m": settings.retention_1m_d * 86400,
                "1h": settings.retention_1h_d * 86400,
            },
        )
        await app.state.metrics.start()

        app.state.k8s_manager = K8sManager(app.state.bus)
        await app.state.k8s_manager.start()

        from app.gitops import worker as gitops_worker

        app.state.gitops = Gitops(app.state.bus)
        gitops_worker.current = app.state.gitops
        await app.state.gitops.start()

        from app import registry

        registry.load()

        app.state.agent_rpc = AgentRpc()
        app.state.actions = ActionRunner(app.state)
        docker_actions.register(app.state.actions)
        k8s_actions.register(app.state.actions)
        gitops_actions.register(app.state.actions)
        declarative_actions.register(app.state.actions)
        exec_actions.register(app.state.actions)
        file_actions.register(app.state.actions)
        host_actions.register(app.state.actions)
        # A result for an action the runner no longer awaits (hub restarted
        # mid-flight) still closes its row.
        app.state.agent_rpc.on_orphan_result = app.state.actions.adopt_result
        await app.state.actions.start()

        from app.gitops import clones as gitops_clones

        app.state.clones = gitops_clones.CloneHealth(app.state)
        gitops_clones.current = app.state.clones
        await app.state.clones.start()

        app.state.delivery = DeliveryWorker(app.state.bus)
        await app.state.delivery.start()

        # Subscribed here, not inside the tasks: an event published before a
        # task first runs (hub.upgraded, just below) must still reach it.
        recorder_queue = app.state.bus.subscribe()
        alerts_queue = app.state.bus.subscribe()
        dismiss_queue = app.state.bus.subscribe()
        thresholds_queue = app.state.bus.subscribe()
        tasks = [
            asyncio.create_task(
                events_recorder(app.state.bus, recorder_queue), name="events-recorder"
            ),
            asyncio.create_task(agent_ws.heartbeat_monitor(app.state), name="heartbeat-monitor"),
            asyncio.create_task(checks_runner(app.state), name="checks-runner"),
            asyncio.create_task(
                alerts_engine(app.state.bus, app.state.delivery.kick, alerts_queue),
                name="alerts-engine",
            ),
            asyncio.create_task(
                dismiss_subscriber(app.state.bus, app.state.delivery.kick, dismiss_queue),
                name="notify-dismiss",
            ),
            asyncio.create_task(
                threshold_watch(app.state.bus, thresholds_queue), name="thresholds"
            ),
            asyncio.create_task(
                service_checks(app.state.bus, app.state.metrics), name="service-checks"
            ),
            asyncio.create_task(registry_watch(app.state.bus), name="registry-watch"),
            asyncio.create_task(tailnet_poll(app.state.bus), name="tailnet-poll"),
            asyncio.create_task(bookmarks_file_watcher(app.state.bus), name="bookmarks-file"),
            asyncio.create_task(backups_watch(app.state.bus), name="backups-watch"),
            asyncio.create_task(drift_watch(app.state.bus), name="drift-watch"),
            asyncio.create_task(notify_inbox.retention_loop(), name="notify-retention"),
            asyncio.create_task(events_retention(), name="events-retention"),
            asyncio.create_task(heartbeat_loop(), name="heartbeat"),
        ]
        try:
            check_upgrade(app.state.bus)
        except Exception:
            logger.exception("hub version check failed")
        logger.info("bifrost hub up — data dir %s", settings.data_dir)
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            for task in tasks:
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            await app.state.delivery.stop()
            await app.state.clones.stop()
            await app.state.actions.stop()
            await app.state.gitops.stop()
            await app.state.k8s_manager.stop()
            await app.state.metrics.stop()

    app = FastAPI(title="bifrost-hub", lifespan=lifespan)
    # Only the OIDC dance (state, nonce, PKCE verifier, where to go back)
    # lives in this signed cookie, for ten minutes, on the auth paths.
    app.add_middleware(
        SessionMiddleware,
        secret_key=auth_api.session_secret(),
        session_cookie=auth_api.DANCE_COOKIE,
        max_age=600,
        path="/api/v1/auth",
        same_site="lax",
        https_only=auth_api.secure_cookies(),
    )

    api_prefix = "/api/v1"
    # Everything behind the login once OIDC is on (require_member); open:
    # health, the control mode, the login itself, producer ingest (its own
    # token check) and the agents' socket (enroll tokens).
    member = {"prefix": api_prefix, "dependencies": [Depends(require_member)]}
    app.include_router(health.router, prefix=api_prefix)
    app.include_router(nodes.router, **member)
    app.include_router(containers_api.router, **member)
    app.include_router(disks_api.router, **member)
    app.include_router(k8s_api.router, **member)
    app.include_router(gateway_api.router, **member)
    app.include_router(widgets_api.router, **member)
    app.include_router(icons_api.router, **member)
    app.include_router(bookmarks_api.router, **member)
    app.include_router(alerts_api.router, **member)
    app.include_router(metrics_api.router, **member)
    app.include_router(tailnet_api.router, **member)
    app.include_router(events_api.router, **member)
    app.include_router(control_router, prefix=api_prefix)
    app.include_router(auth_api.router, prefix=api_prefix)
    app.include_router(tokens_api.router, **member)
    app.include_router(devices_api.router, **member)
    app.include_router(thresholds_api.router, **member)
    app.include_router(devices_api.open_router, prefix=api_prefix)
    app.include_router(notify_ingest_api.router, prefix=api_prefix)
    app.include_router(actions_api.router, **member)
    app.include_router(updates_api.router, **member)
    app.include_router(gitops_api.router, **member)
    app.include_router(diff_api.router, **member)
    app.include_router(notifications_api.router, **member)
    if settings.dev:
        from app.api import dev as dev_api

        app.include_router(dev_api.router, prefix=api_prefix)
    app.include_router(agent_ws.router)
    app.include_router(ui_ws.router)
    app.include_router(action_ws.router)
    app.include_router(logs_ws.router)
    app.include_router(exec_ws.router)

    dist = settings.frontend_dist
    if dist.is_dir() and (dist / "index.html").is_file():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str) -> FileResponse:
            candidate = (dist / path).resolve()
            if path and candidate.is_file() and candidate.is_relative_to(dist):
                return FileResponse(candidate)
            return FileResponse(dist / "index.html")

    return app
