from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="BIFROST_", extra="ignore")

    enroll_token: str = "change-me"
    auto_approve: bool = True

    data_dir: Path = Path("/data")

    # Declarative bookmarks (YAML, synced on start and on file change).
    # Defaults to <data_dir>/bookmarks.yml or .yaml, whichever exists.
    bookmarks_file: Path | None = None

    host: str = "0.0.0.0"
    port: int = 8000

    # Agent defaults, pushed on hello_ack and changeable live from the UI later.
    metrics_interval_s: int = 10
    fs_interval_s: int = 60
    smart_interval_s: int = 1800

    # Heartbeat cadence agents must honor; misses drive degraded/offline states.
    heartbeat_interval_s: int = 15

    # Telegram bot token for the 'telegram' alert notifier (rule target = chat id).
    telegram_bot_token: str = ""

    # Gateway domain: when set, label-less Docker services with an unambiguous
    # port get https://<container>.<domain> as card URL and gateway route.
    # Empty (the default) disables all URL derivation.
    service_domain: str = ""

    # How long an agent node may stay offline before the gateway drops its
    # routes. Covers a hub restart or an agent self-deploy: the node reads as
    # offline for the few seconds until it reconnects, and pulling its routes
    # then would make the gateway 404 services that never went down.
    gateway_offline_grace_s: int = 300

    # Tailscale admin-API access token; setting it switches the Tailnet
    # section on. "-" (the API convention) targets the token's own tailnet.
    tailscale_api_key: str = ""
    tailscale_tailnet: str = "-"
    # Canned {"devices": [...], "policy": {...}} document served instead of
    # the admin API — dev stack, demos and tests get a tailnet for free.
    tailnet_fixture: Path | None = None

    # Metric history retention per resolution.
    retention_raw_h: int = 24
    retention_1m_d: int = 14
    retention_1h_d: int = 730

    # Control plane (docs/control-plane.md). The operator key gates every
    # write action (sent as X-Bifrost-Operator); control="open" allows writes
    # with no key at all. Neither set → the control plane does not exist and
    # every control endpoint answers 404.
    operator_key: str = ""
    control: str = ""  # "" | "open"

    # Identity (docs/notifications.md, F17). An OIDC issuer switches the
    # control mode to 'oidc': writes need a signed-in user (or a machine
    # token); reading stays open. The operator key keeps working, with a
    # warning, until F18 removes it.
    oidc_issuer: str = ""
    oidc_client_id: str = ""
    oidc_client_secret: str = ""
    oidc_scopes: str = "openid profile groups"
    oidc_groups_claim: str = "groups"
    oidc_operator_groups: str = ""  # comma list; empty = any authenticated user
    oidc_logout_url: str = ""
    session_ttl_d: int = 30
    device_idle_d: int = 90
    session_secret: str = ""  # signs the OIDC dance cookie; generated when empty
    # With OIDC the whole hub is behind the login, like any other service:
    # reading too. true keeps the dashboard readable without signing in
    # (writes still need it) — for a hub already behind network-layer auth.
    public_read: bool = False

    # Web Push (F19): the JWT `sub` push services may use to reach you. The
    # VAPID key lives in <data>/vapid.pem — back it up with the data dir, a
    # new key invalidates every phone's subscription.
    vapid_subject: str = "mailto:bifrost@localhost"

    # GitOps repo the declarative layer commits to (docs/control-plane.md,
    # F10). https URL + token, or ssh URL + private key file. Unset → only
    # the ephemeral layer exists; cards show no drift, no versions.
    gitops_repo: str = ""
    gitops_branch: str = "main"
    gitops_token: str = ""
    gitops_ssh_key: Path | None = None
    gitops_author: str = "bifrost <bifrost@localhost>"
    # Where an app's kustomize folder and its ArgoCD Application live, as
    # templates over {namespace} and {app}. Compose files need no layout:
    # agents report the clone path of every compose project they run.
    gitops_k8s_layout: str = "k8s/{namespace}/{app}"
    gitops_argo_layout: str = "k8s/admin/argocd/applications/{namespace}/{app}.yaml"
    # How often the clone is fetched to compute drift (seconds).
    gitops_fetch_interval_s: int = 300
    # Scaffold conventions (F12): where a new app's hostPath volumes go, how
    # its Ingress is classed and annotated, what repoURL its ArgoCD
    # Application names (defaults to the gitops repo without credentials),
    # and where template overrides are read from.
    gitops_volumes_base: str = "/srv/volumes/{namespace}/{app}"
    gitops_ingress_class: str = "traefik"
    gitops_ingress_annotations: str = (
        "traefik.ingress.kubernetes.io/router.entrypoints: web,websecure"
    )
    gitops_argo_repo_url: str = ""
    gitops_templates_dir: Path | None = None

    # Notifications (docs/notifications.md, F16). Locale of rendered text
    # (es | en), days rows are kept, external base URL for links, and an
    # optional dead-man's switch pinged every heartbeat_ping_interval_s (not the agents'
    # heartbeat_interval_s above: that one drives degraded/offline).
    notify_locale: str = "en"
    notify_retention_d: int = 90
    public_url: str = ""
    heartbeat_url: str = ""
    heartbeat_ping_interval_s: int = 60

    # Baked into the image at build time (Dockerfile ARG VERSION); "dev"
    # locally. A leading "v" (the release passes the tag name) is ignored.
    version: str = "dev"

    # Dev-only endpoints (POST /api/v1/dev/publish). Never set in production.
    dev: bool = False

    # Path to the built SPA; served when present.
    frontend_dist: Path = Path(__file__).resolve().parent.parent / "static"

    @property
    def gitops_dir(self) -> Path:
        return self.data_dir / "gitops"

    @property
    def gitops_templates_path(self) -> Path:
        return self.gitops_templates_dir or self.gitops_dir / "templates"

    @property
    def control_mode(self) -> str:
        """'oidc' with an issuer, 'key' with an operator key, 'open' when
        explicitly unlocked, else 'off'."""
        if self.oidc_issuer.strip():
            return "oidc"
        if self.operator_key:
            return "key"
        return "open" if self.control.strip().lower() == "open" else "off"

    @property
    def operator_groups(self) -> list[str]:
        return [g.strip() for g in self.oidc_operator_groups.split(",") if g.strip()]

    @property
    def hub_version(self) -> str:
        version = self.version.strip()
        return version[1:] if version[:1] in ("v", "V") and version[1:2].isdigit() else version

    @property
    def public_base(self) -> str:
        return self.public_url.strip().rstrip("/")

    @property
    def state_db_path(self) -> Path:
        return self.data_dir / "bifrost.db"

    @property
    def metrics_db_path(self) -> Path:
        return self.data_dir / "metrics.db"


settings = Settings()
