# GitOps repo conventions

Bifrost's control plane ([docs/control-plane.md](../../docs/control-plane.md))
commits to your GitOps repo instead of changing clusters and hosts behind its
back. It needs very little from the repo, and everything it assumes is
configurable.

## Kubernetes

- **One Kustomize folder per app**, with the workload manifests inside
  (`deployment.yaml`, `service.yaml`, `ingress.yaml`, …). Default layout
  `k8s/{namespace}/{app}` (`BIFROST_GITOPS_K8S_LAYOUT`) — but Bifrost finds
  manifests through the ArgoCD `Application`'s `spec.source.path` first, then
  by scanning `k8s/**/*.yaml`, so any layout works for existing apps.
- **ArgoCD with auto-sync.** Bifrost reads sync/health per `Application`,
  triggers refreshes and syncs, and follows a commit until the app is Healthy.
- **App-of-apps** (one root `Application` over the folder that holds the
  others, `directory.recurse: true`): then creating or removing an app is a
  commit. See [root-application.yaml](root-application.yaml).
- **Secrets with SOPS + age** (optional): with a `.sops.yaml` at the repo root
  Bifrost can write *encrypted* secrets for new apps (it only ever holds the
  public recipient).

## Docker hosts

- Each host **clones the repo** and runs `docker compose up -d` from a folder
  inside the clone. Compose stamps every container with its project path, and
  the agent reports which clone that path belongs to — Bifrost maps the
  container to its compose file with no configuration.
- A deploy from Bifrost is `git pull --ff-only && docker compose up -d`
  executed on the host by a throwaway helper container the agent starts. It
  refuses to pull over a dirty working tree and says so.
- Images are **pinned by tag** in the compose file; an update is a commit that
  changes the tag.

## Hub side

```
BIFROST_GITOPS_REPO=https://github.com/you/homelab   # or git@github.com:you/homelab.git
BIFROST_GITOPS_TOKEN=…                                # or BIFROST_GITOPS_SSH_KEY=/data/deploy-key
BIFROST_GITOPS_BRANCH=main
```

Commits are authored as `BIFROST_GITOPS_AUTHOR`, carry the action id and the
requester's IP in the body, and land on the deploy branch directly (rollback
is a revert, one click away).
