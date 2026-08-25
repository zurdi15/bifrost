import pytest

from app.config import settings
from app.gitops import files, scaffold, sops
from tests.test_gitops_actions import gitops, gitops_origin  # noqa: F401 — fixtures


def k8s_body(**overrides):
    body = {
        "kind": "k8s",
        "cluster_id": 1,
        "namespace": "apps",
        "name": "paperless",
        "image": "ghcr.io/paperless-ngx/paperless-ngx:2.14.7",
        "port": 8000,
        "host": "paperless.example.net",
        "volumes": [{"name": "data", "mount": "/usr/src/paperless/data", "path": ""}],
        "env": {"PAPERLESS_URL": "https://paperless.example.net"},
        "secrets": {},
        "resources": "M",
        "meta": {"group": "apps", "icon": "", "hide": False},
        "replicas": 1,
    }
    body.update(overrides)
    return body


def test_k8s_preview_renders_the_ginnungagap_shape(gitops):  # noqa: F811
    facade, _ = gitops
    out = scaffold.preview(facade.repo, k8s_body())
    paths = sorted(out["files"])
    assert paths == [
        "k8s/admin/argocd/applications/apps/paperless.yaml",
        "k8s/apps/paperless/configmap.yaml",
        "k8s/apps/paperless/deployment.yaml",
        "k8s/apps/paperless/ingress.yaml",
        "k8s/apps/paperless/kustomization.yaml",
        "k8s/apps/paperless/service.yaml",
    ]
    deployment = out["files"]["k8s/apps/paperless/deployment.yaml"]
    assert "    bifrost.group: apps" in deployment
    assert "bifrost.icon" not in deployment and "bifrost.hide" not in deployment
    assert "        image: ghcr.io/paperless-ngx/paperless-ngx:2.14.7" in deployment
    assert "          path: /srv/volumes/apps/paperless/data" in deployment
    assert "          mountPath: /usr/src/paperless/data" in deployment
    assert "            cpu: 100m" in deployment and "            memory: 512Mi" in deployment
    assert "        - configMapRef:\n            name: paperless-config" in deployment
    assert "secretRef" not in deployment
    assert "\x00" not in deployment and "\n\n\n" not in deployment
    # Every manifest parses as the kind it claims.
    docs = files.parse_manifests(deployment)
    assert docs[0].kind == "Deployment" and docs[0].name == "paperless"
    ingress = out["files"]["k8s/apps/paperless/ingress.yaml"]
    assert "    traefik.ingress.kubernetes.io/router.entrypoints: web,websecure" in ingress
    assert "  ingressClassName: traefik" in ingress
    assert ingress.count("paperless.example.net") == 2
    configmap = out["files"]["k8s/apps/paperless/configmap.yaml"]
    assert '  PAPERLESS_URL: "https://paperless.example.net"' in configmap
    kustomization = out["files"]["k8s/apps/paperless/kustomization.yaml"]
    assert "  - configmap.yaml\n  - deployment.yaml\n  - service.yaml\n  - ingress.yaml" in (
        kustomization
    )
    assert "generators" not in kustomization
    application = out["files"]["k8s/admin/argocd/applications/apps/paperless.yaml"]
    assert "    path: k8s/apps/paperless" in application
    assert "    repoURL: file://" in application
    assert "    targetRevision: main" in application
    assert "    - resources-finalizer.argocd.argoproj.io" in application
    assert out["warnings"] == []


def test_k8s_preview_without_host_or_env_skips_files(gitops):  # noqa: F811
    facade, _ = gitops
    out = scaffold.preview(facade.repo, k8s_body(host="", env={}, volumes=[], meta={}))
    assert "k8s/apps/paperless/ingress.yaml" not in out["files"]
    assert "k8s/apps/paperless/configmap.yaml" not in out["files"]
    deployment = out["files"]["k8s/apps/paperless/deployment.yaml"]
    assert "envFrom" not in deployment and "volumes:" not in deployment
    assert "annotations" not in deployment


def test_secrets_need_sops_and_a_rule(gitops, monkeypatch):  # noqa: F811
    facade, origin = gitops
    body = k8s_body(secrets={"PAPERLESS_SECRET_KEY": "hunter2"})
    monkeypatch.setattr(sops, "binary", None)
    monkeypatch.setattr("shutil.which", lambda _name: None)
    out = scaffold.preview(facade.repo, body)
    assert any("sops is not installed" in w for w in out["warnings"])
    assert "k8s/apps/paperless/secret.yaml" not in out["files"]

    # sops "installed" but the repo has no .sops.yaml rule.
    monkeypatch.setattr(sops, "binary", "/usr/bin/true")
    out = scaffold.preview(facade.repo, body)
    assert any("no .sops.yaml rule" in w for w in out["warnings"])

    # With a matching rule: placeholder content, generator wired up, and
    # the plaintext never in the preview.
    (facade.repo.path / ".sops.yaml").write_text(
        "creation_rules:\n  - path_regex: k8s/.*secret.*\\.yaml$\n    age: age1testrecipient\n"
    )
    out = scaffold.preview(facade.repo, body)
    assert out["files"]["k8s/apps/paperless/secret.yaml"] == scaffold.ENCRYPTED_PLACEHOLDER
    assert "k8s/apps/paperless/secret-generator.yaml" in out["files"]
    assert "hunter2" not in "".join(out["files"].values())
    assert (
        "generators:\n  - secret-generator.yaml"
        in (out["files"]["k8s/apps/paperless/kustomization.yaml"])
    )
    assert (
        "        - secretRef:\n            name: paperless-secrets"
        in (out["files"]["k8s/apps/paperless/deployment.yaml"])
    )
    assert any("write-only" in w for w in out["warnings"])
    assert out["secret"]["plaintext"].count("hunter2") == 1


def test_docker_preview_inserts_into_existing_compose(gitops):  # noqa: F811
    facade, _ = gitops
    out = scaffold.preview(
        facade.repo,
        {
            "kind": "docker",
            "node_uuid": "n1",
            "project_dir": "docker/bifrost",
            "compose_file": "docker-compose.hub.yml",
            "name": "pihole",
            "image": "pihole/pihole:2024.07.0",
            "port": 8053,
            "env": {"TZ": "Europe/Madrid"},
            "volumes": [{"path": "/srv/pihole", "mount": "/etc/pihole"}],
            "labels": {"bifrost.group": "network"},
        },
    )
    text = out["files"]["docker/bifrost/docker-compose.hub.yml"]
    assert text.startswith(
        "services:\n  bifrost-hub:\n    image: ghcr.io/zurdi15/bifrost-hub:0.33.1\n"
    )
    assert "  pihole:\n    container_name: pihole\n    image: pihole/pihole:2024.07.0\n" in text
    assert "    restart: unless-stopped\n" in text
    assert '      bifrost.group: "network"' in text
    assert '      TZ: "Europe/Madrid"' in text
    assert '      - "8053:8053"' in text
    assert "      - /srv/pihole:/etc/pihole" in text
    assert set(files.compose_services(text)) == {"bifrost-hub", "pihole"}


def test_docker_preview_creates_a_new_compose_file(gitops):  # noqa: F811
    facade, _ = gitops
    out = scaffold.preview(
        facade.repo,
        {
            "kind": "docker",
            "node_uuid": "n1",
            "project_dir": "docker/pihole",
            "name": "pihole",
            "image": "pihole/pihole:2024.07.0",
        },
    )
    text = out["files"]["docker/pihole/docker-compose.yml"]
    assert text == (
        "services:\n  pihole:\n    container_name: pihole\n"
        "    image: pihole/pihole:2024.07.0\n    restart: unless-stopped\n"
    )


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"name": "Paper_less"}, "DNS label"),
        ({"port": 70000}, "port"),
        ({"image": "ghcr.io/paperless-ngx/paperless-ngx"}, "explicit tag"),
        ({"resources": "XL"}, "resources"),
        ({"env": {"1BAD": "x"}}, "variable name"),
        ({"name": "romm"}, "app already exists"),
    ],
)
def test_k8s_validation_errors(gitops, overrides, message):  # noqa: F811
    facade, _ = gitops
    with pytest.raises(ValueError, match=message):
        scaffold.preview(facade.repo, k8s_body(**overrides))


def test_docker_validation_errors(gitops):  # noqa: F811
    facade, _ = gitops
    base = {
        "kind": "docker",
        "node_uuid": "n1",
        "project_dir": "docker/bifrost",
        "compose_file": "docker-compose.hub.yml",
        "name": "bifrost-hub",
        "image": "ghcr.io/zurdi15/bifrost-hub:0.34.0",
    }
    with pytest.raises(ValueError, match="app already exists"):
        scaffold.preview(facade.repo, base)
    with pytest.raises(ValueError, match="project_dir"):
        scaffold.preview(facade.repo, {**base, "project_dir": "../etc"})
    with pytest.raises(ValueError, match="restart"):
        scaffold.preview(facade.repo, {**base, "name": "x", "restart": "sometimes"})


def test_template_override_wins(gitops, tmp_path, monkeypatch):  # noqa: F811
    facade, _ = gitops
    override = tmp_path / "templates" / "k8s"
    override.mkdir(parents=True)
    (override / "service.yaml").write_text("kind: Service\nmetadata:\n  name: $name\n# custom\n")
    monkeypatch.setattr(settings, "gitops_templates_dir", tmp_path / "templates")
    out = scaffold.preview(facade.repo, k8s_body())
    assert out["files"]["k8s/apps/paperless/service.yaml"].endswith("# custom\n")
    # Other templates still come from the shipped set.
    assert "kind: Deployment" in out["files"]["k8s/apps/paperless/deployment.yaml"]


def test_text_edits_for_mapping_and_compose_and_kustomization():
    configmap = (
        "apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: romm-config\n"
        'data:\n  DB_HOST: "romm-db"\n  OLD: "1"\n'
    )
    doc = files.parse_manifests(configmap)[0]
    edited = files.set_mapping_entries(
        configmap, doc, "data", {"DB_HOST": "db2", "OLD": None, "NEW": "yes"}
    )
    assert edited == (
        "apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: romm-config\n"
        'data:\n  DB_HOST: "db2"\n  NEW: "yes"\n'
    )
    assert files.mapping_entries(edited, files.parse_manifests(edited)[0], "data") == {
        "DB_HOST": "db2",
        "NEW": "yes",
    }
    # No data block yet: it is created.
    bare = "apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: x\n"
    created = files.set_mapping_entries(bare, files.parse_manifests(bare)[0], "data", {"A": "1"})
    assert created.endswith('data:\n  A: "1"\n')

    compose = (
        "services:\n  a:\n    image: a:1\n\n  b:\n    image: b:1\n    ports:\n      - 1:1\n"
        "networks:\n  default: {}\n"
    )
    assert files.compose_services(compose) == {"a": (2, 3), "b": (5, 8)}
    without_b = files.remove_compose_service(compose, "b")
    assert without_b == "services:\n  a:\n    image: a:1\n\nnetworks:\n  default: {}\n"
    only = files.remove_compose_service("services:\n  a:\n    image: a:1\n", "a")
    assert only == "services: {}\n"
    with pytest.raises(ValueError):
        files.remove_compose_service(compose, "zzz")

    kustomization = "resources:\n  - deployment.yaml\n\nlabels:\n  - pairs:\n      app: x\n"
    added = files.kustomization_add(kustomization, "resources", "configmap.yaml")
    assert added.startswith("resources:\n  - deployment.yaml\n  - configmap.yaml\n\nlabels:")
    assert files.kustomization_add(added, "resources", "configmap.yaml") == added
    with_generators = files.kustomization_add(added, "generators", "secret-generator.yaml")
    assert with_generators.endswith("\ngenerators:\n  - secret-generator.yaml\n")


def test_sops_recipient_and_key_names(tmp_path):
    (tmp_path / ".sops.yaml").write_text(
        "creation_rules:\n"
        "  - path_regex: k8s/.*secret.*\\.yaml$\n"
        "    age: age1first,age1second\n"
        "  - age: age1fallback\n"
    )
    assert sops.recipient_for(tmp_path, "k8s/apps/x/secret.yaml") == "age1first"
    assert sops.recipient_for(tmp_path, "docker/x/.env") == "age1fallback"
    assert sops.recipient_for(tmp_path / "nowhere", "k8s/apps/x/secret.yaml") is None
    encrypted = (
        "apiVersion: v1\nkind: Secret\nmetadata:\n  name: x\nstringData:\n"
        "  DB_PASSWD: ENC[AES256_GCM,data:abc,iv:def,tag:ghi,type:str]\n"
        "  API_KEY: ENC[AES256_GCM,data:abc,iv:def,tag:ghi,type:str]\n"
        "sops:\n  age:\n    - recipient: age1x\n  version: 3.9.4\n"
    )
    assert sops.key_names(encrypted) == ["DB_PASSWD", "API_KEY"]


def test_add_env_from_inserts_appends_and_dedupes():
    deployment = (
        "apiVersion: apps/v1\nkind: Deployment\nmetadata:\n  name: kavita\nspec:\n"
        "  template:\n    spec:\n      containers:\n      - name: kavita\n"
        "        image: kizaing/kavita:0.8.0\n        ports:\n        - containerPort: 5000\n"
        "      - name: sidecar\n        image: busybox:1\n"
    )
    doc = files.parse_manifests(deployment)[0]
    wired = files.add_env_from(deployment, doc, "configMapRef", "kavita-config")
    assert (
        "        image: kizaing/kavita:0.8.0\n        envFrom:\n        - configMapRef:\n"
        "            name: kavita-config\n        ports:\n"
    ) in wired
    assert wired.count("busybox:1") == 1 and "sidecar\n        envFrom" not in wired
    # Already wired: unchanged. Another ref: appended to the same list.
    doc = files.parse_manifests(wired)[0]
    assert files.add_env_from(wired, doc, "configMapRef", "kavita-config") == wired
    both = files.add_env_from(wired, doc, "secretRef", "kavita-secrets")
    assert (
        "        envFrom:\n        - configMapRef:\n            name: kavita-config\n"
        "        - secretRef:\n            name: kavita-secrets\n        ports:\n"
    ) in both
    # The ginnugagap style (list items indented under the key) is followed.
    styled = (
        "kind: Deployment\nmetadata:\n  name: x\nspec:\n  template:\n    spec:\n"
        "      containers:\n        - name: x\n          image: a:1\n          envFrom:\n"
        "            - secretRef:\n                name: x-secrets\n"
    )
    doc = files.parse_manifests(styled)[0]
    assert files.add_env_from(styled, doc, "configMapRef", "x-config").endswith(
        "            - secretRef:\n                name: x-secrets\n"
        "            - configMapRef:\n                name: x-config\n"
    )
