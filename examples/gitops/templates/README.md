# Scaffold templates

What the "new service" wizard writes (docs/control-plane.md, F12). The hub
ships these under `hub/app/gitops/templates/`; drop files with the same names
into `/data/gitops/templates/` on the hub to override any of them.

Placeholders are Python `string.Template` (`$name`, `${name}`; a literal `$`
is `$$`). Scalars come straight from the wizard; the `*_block` placeholders
are pre-rendered by the hub because YAML has no conditionals — each is either
empty or a fully indented fragment:

| Placeholder | Value |
|---|---|
| `$name`, `$namespace`, `$image`, `$port`, `$host`, `$replicas` | wizard fields |
| `$repo_url`, `$branch`, `$app_path` | GitOps repo, deploy branch, the app folder |
| `$annotations_block` | `bifrost.group` / `bifrost.icon` / `bifrost.hide` annotation lines (metadata level, 4 spaces) |
| `$env_from_block` | `envFrom:` with `configMapRef` and/or `secretRef` (8 spaces) |
| `$resources_block` | requests/limits for the chosen size (8 spaces) |
| `$volume_mounts_block`, `$volumes_block` | one entry per volume (8 / 6 spaces) |
| `$resources_list`, `$generators_block` | kustomization entries |
| `$ingress_annotations_block` | from `BIFROST_GITOPS_INGRESS_ANNOTATIONS` |
| `$ingress_class` | `BIFROST_GITOPS_INGRESS_CLASS` |
| `$configmap_data_block`, `$secret_data_block` | `KEY: "value"` lines (2 spaces) |
| `$labels_block`, `$env_block`, `$volumes_lines`, `$ports_lines` | compose fragments (6 spaces) |
