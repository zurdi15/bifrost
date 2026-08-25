"""The "new service" scaffold (docs/control-plane.md, F12): renders the files
a person would write by hand for a new app — kustomize folder + ArgoCD
Application, or a compose service block — from string.Template files that a
deployment can override. Nothing here touches Git; the action commits what
preview() returns."""

import posixpath
import re
from pathlib import Path
from string import Template

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.config import settings
from app.gitops import files, sops
from app.gitops.mapping import redact_url
from app.gitops.repo import GitRepo

SHIPPED = Path(__file__).resolve().parent / "templates"
NAME_RE = re.compile(r"^[a-z0-9]([-a-z0-9]*[a-z0-9])?$")
ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]*$")
# Lines a template placeholder leaves behind when its block is empty.
EMPTY = "\x00"

RESOURCES = {
    "S": ("50m", "64Mi", "300m", "256Mi"),
    "M": ("100m", "128Mi", "500m", "512Mi"),
    "L": ("250m", "256Mi", "2000m", "2Gi"),
}

ENCRYPTED_PLACEHOLDER = "<encrypted with sops on commit>\n"


class Volume(BaseModel):
    model_config = ConfigDict(extra="ignore")
    name: str = ""
    mount: str
    path: str = ""


class Meta(BaseModel):
    model_config = ConfigDict(extra="ignore")
    group: str = ""
    icon: str = ""
    hide: bool = False


class K8sSpec(BaseModel):
    model_config = ConfigDict(extra="ignore")
    kind: str = "k8s"
    cluster_id: int
    namespace: str
    name: str
    image: str
    port: int = Field(ge=1, le=65535)
    host: str = ""
    volumes: list[Volume] = []
    env: dict[str, str] = {}
    secrets: dict[str, str] = {}
    resources: str = "M"
    meta: Meta = Meta()
    replicas: int = Field(default=1, ge=0)


class DockerSpec(BaseModel):
    model_config = ConfigDict(extra="ignore")
    kind: str = "docker"
    node_uuid: str
    project_dir: str
    compose_file: str = "docker-compose.yml"
    name: str
    image: str
    port: int | None = Field(default=None, ge=1, le=65535)
    env: dict[str, str] = {}
    volumes: list[Volume] = []
    restart: str = "unless-stopped"
    labels: dict[str, str] = {}


Spec = K8sSpec | DockerSpec


def parse_spec(body: dict) -> Spec:
    """A validated spec, or ValueError with a compact reason."""
    kind = str(body.get("kind") or "k8s")
    model = DockerSpec if kind == "docker" else K8sSpec
    try:
        spec = model.model_validate(body)
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(p) for p in first.get("loc", ()))
        raise ValueError(f"{where or 'spec'}: {first.get('msg', 'invalid')}") from exc
    _check_common(spec)
    if isinstance(spec, K8sSpec):
        if not NAME_RE.match(spec.namespace):
            raise ValueError("namespace must be a DNS label (lower-case letters, digits, dashes)")
        if spec.resources not in RESOURCES:
            raise ValueError(f"resources must be one of {', '.join(RESOURCES)}")
        for volume in spec.volumes:
            if not volume.name or not NAME_RE.match(volume.name):
                raise ValueError("every volume needs a DNS-label name")
            if not volume.mount.startswith("/"):
                raise ValueError(f"volume {volume.name}: mount must be an absolute path")
        for key in list(spec.env) + list(spec.secrets):
            if not ENV_KEY_RE.match(key):
                raise ValueError(f"{key!r} is not a valid variable name")
    else:
        spec.project_dir = spec.project_dir.strip("/")
        if not spec.project_dir or ".." in spec.project_dir.split("/"):
            raise ValueError("project_dir must be a folder inside the repo")
        if "/" in spec.compose_file or not spec.compose_file.endswith((".yml", ".yaml")):
            raise ValueError("compose_file must be a .yml/.yaml file name")
        for volume in spec.volumes:
            if not volume.path or not volume.mount.startswith("/"):
                raise ValueError("docker volumes need a host path and an absolute mount")
        if spec.restart not in ("no", "always", "on-failure", "unless-stopped"):
            raise ValueError("restart must be no, always, on-failure or unless-stopped")
    return spec


def _check_common(spec: Spec) -> None:
    if not NAME_RE.match(spec.name):
        raise ValueError("name must be a DNS label (lower-case letters, digits, dashes)")
    name, tag, digest = files.parse_ref(spec.image.strip())
    if not name or " " in spec.image:
        raise ValueError("image must be an image reference")
    if not tag and not digest:
        raise ValueError("image needs an explicit tag — services are pinned, never :latest")


# ── templates ─────────────────────────────────────────────────────────────────


def template(rel: str) -> Template:
    """`k8s/deployment.yaml` etc.: the override under the templates dir wins
    over the shipped file."""
    for root in (settings.gitops_templates_path, SHIPPED):
        candidate = root / rel
        if candidate.is_file():
            return Template(candidate.read_text())
    raise LookupError(f"template {rel} not found")


def render(rel: str, **values: str) -> str:
    try:
        text = template(rel).substitute(values)
    except KeyError as exc:
        raise ValueError(f"template {rel} uses an unknown placeholder {exc}") from exc
    lines = [line for line in text.splitlines() if line != EMPTY]
    return "\n".join(lines).rstrip("\n") + "\n"


def block(lines: list[str]) -> str:
    return "\n".join(lines) if lines else EMPTY


# ── kubernetes ────────────────────────────────────────────────────────────────


def k8s_paths(spec: K8sSpec) -> tuple[str, str]:
    """(app folder, Application file) from the configured layouts."""
    folder = settings.gitops_k8s_layout.format(namespace=spec.namespace, app=spec.name).strip("/")
    app_file = settings.gitops_argo_layout.format(namespace=spec.namespace, app=spec.name).strip(
        "/"
    )
    return folder, app_file


def _ingress_annotations() -> str:
    raw = settings.gitops_ingress_annotations.strip()
    if not raw:
        return EMPTY
    try:
        parsed = yaml.safe_load(raw)
    except yaml.YAMLError:
        parsed = None
    if not isinstance(parsed, dict) or not parsed:
        raise ValueError("BIFROST_GITOPS_INGRESS_ANNOTATIONS must be a YAML map")
    return block(["  annotations:"] + [f"    {k}: {v}" for k, v in parsed.items()])


def _argo_repo_url() -> str:
    return settings.gitops_argo_repo_url or redact_url(settings.gitops_repo)


def _secrets_plan(repo: GitRepo | None, secret_path: str, secrets: dict) -> tuple[bool, list[str]]:
    """Whether secrets can be written, and the warnings explaining why not."""
    if not secrets:
        return False, []
    if not sops.available():
        return False, ["secrets skipped: sops is not installed on the hub"]
    if repo is None or sops.recipient_for(repo.path, secret_path) is None:
        return False, [f"secrets skipped: no .sops.yaml rule matches {secret_path}"]
    return True, []


def preview_k8s(repo: GitRepo | None, spec: K8sSpec) -> dict:
    folder, app_file = k8s_paths(spec)
    if repo is not None and (repo.exists(folder) or repo.exists(app_file)):
        raise ValueError(f"app already exists ({folder})")
    secret_path = f"{folder}/secret.yaml"
    with_secrets, warnings = _secrets_plan(repo, secret_path, spec.secrets)
    requests_cpu, requests_mem, limits_cpu, limits_mem = RESOURCES[spec.resources]

    annotations = []
    if spec.meta.group:
        annotations.append(f"    bifrost.group: {spec.meta.group}")
    if spec.meta.icon:
        annotations.append(f"    bifrost.icon: {spec.meta.icon}")
    if spec.meta.hide:
        annotations.append('    bifrost.hide: "true"')
    env_from = []
    if spec.env:
        env_from += ["        - configMapRef:", f"            name: {spec.name}-config"]
    if with_secrets:
        env_from += ["        - secretRef:", f"            name: {spec.name}-secrets"]
    mounts, volumes = [], []
    base = settings.gitops_volumes_base.format(namespace=spec.namespace, app=spec.name)
    for volume in spec.volumes:
        mounts += [f"        - name: {volume.name}", f"          mountPath: {volume.mount}"]
        host_path = volume.path or posixpath.join(base, volume.name)
        volumes += [
            f"      - name: {volume.name}",
            "        hostPath:",
            f"          path: {host_path}",
            "          type: DirectoryOrCreate",
        ]
    values = {
        "name": spec.name,
        "namespace": spec.namespace,
        "image": spec.image.strip(),
        "port": str(spec.port),
        "host": spec.host,
        "replicas": str(spec.replicas),
        "repo_url": _argo_repo_url(),
        "branch": settings.gitops_branch,
        "app_path": folder,
        "annotations_block": block(["  annotations:"] + annotations) if annotations else EMPTY,
        "env_from_block": block(["        envFrom:"] + env_from) if env_from else EMPTY,
        "resources_block": block(
            [
                "        resources:",
                "          requests:",
                f"            cpu: {requests_cpu}",
                f"            memory: {requests_mem}",
                "          limits:",
                f"            cpu: {limits_cpu}",
                f"            memory: {limits_mem}",
            ]
        ),
        "volume_mounts_block": block(["        volumeMounts:"] + mounts) if mounts else EMPTY,
        "volumes_block": block(["      volumes:"] + volumes) if volumes else EMPTY,
        "ingress_annotations_block": _ingress_annotations(),
        "ingress_class": settings.gitops_ingress_class,
        "configmap_data_block": block([f"  {k}: {files.quote(v)}" for k, v in spec.env.items()]),
        "secret_data_block": block([f"  {k}: {files.quote(v)}" for k, v in spec.secrets.items()]),
        "generators_block": block(["", "generators:", "  - secret-generator.yaml"])
        if with_secrets
        else EMPTY,
    }
    out: dict[str, str] = {}
    resources = ["deployment.yaml", "service.yaml"]
    out[f"{folder}/deployment.yaml"] = render("k8s/deployment.yaml", **values)
    out[f"{folder}/service.yaml"] = render("k8s/service.yaml", **values)
    if spec.host:
        out[f"{folder}/ingress.yaml"] = render("k8s/ingress.yaml", **values)
        resources.append("ingress.yaml")
    if spec.env:
        out[f"{folder}/configmap.yaml"] = render("k8s/configmap.yaml", **values)
        resources.insert(0, "configmap.yaml")
    secret_plaintext: str | None = None
    if with_secrets:
        secret_plaintext = render("k8s/secret.yaml", **values)
        out[secret_path] = ENCRYPTED_PLACEHOLDER
        out[f"{folder}/secret-generator.yaml"] = render("k8s/secret-generator.yaml", **values)
        warnings.append(
            f"secret.yaml will hold {len(spec.secrets)} key(s) "
            f"({', '.join(spec.secrets)}), encrypted with sops — values are write-only"
        )
    values["resources_list"] = block([f"  - {r}" for r in resources])
    out[f"{folder}/kustomization.yaml"] = render("k8s/kustomization.yaml", **values)
    out[app_file] = render("k8s/application.yaml", **values)
    return {
        "files": out,
        "warnings": warnings,
        "folder": folder,
        "application": app_file,
        "secret": {"path": secret_path, "plaintext": secret_plaintext} if with_secrets else None,
    }


# ── docker ────────────────────────────────────────────────────────────────────


def docker_paths(spec: DockerSpec) -> str:
    return f"{spec.project_dir}/{spec.compose_file}"


def render_docker_block(spec: DockerSpec) -> str:
    values = {
        "name": spec.name,
        "image": spec.image.strip(),
        "restart": spec.restart,
        "labels_block": block(
            ["    labels:"] + [f"      {k}: {files.quote(v)}" for k, v in spec.labels.items()]
        )
        if spec.labels
        else EMPTY,
        "env_block": block(
            ["    environment:"] + [f"      {k}: {files.quote(v)}" for k, v in spec.env.items()]
        )
        if spec.env
        else EMPTY,
        "ports_lines": block(["    ports:", f'      - "{spec.port}:{spec.port}"'])
        if spec.port
        else EMPTY,
        "volumes_lines": block(
            ["    volumes:"] + [f"      - {v.path}:{v.mount}" for v in spec.volumes]
        )
        if spec.volumes
        else EMPTY,
    }
    return render("docker/service.yml", **values)


def preview_docker(repo: GitRepo | None, spec: DockerSpec) -> dict:
    compose_path = docker_paths(spec)
    existing = repo.read(compose_path) if repo is not None and repo.exists(compose_path) else ""
    if existing and spec.name in files.compose_services(existing):
        raise ValueError(f"app already exists ({compose_path})")
    text = files.insert_compose_service(existing, render_docker_block(spec))
    return {"files": {compose_path: text}, "warnings": [], "compose_file": compose_path}


def preview(repo: GitRepo | None, body: dict) -> dict:
    """{files, warnings} for the API; the action reads the extra keys."""
    spec = parse_spec(body)
    if isinstance(spec, K8sSpec):
        return preview_k8s(repo, spec)
    return preview_docker(repo, spec)
