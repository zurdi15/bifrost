# Kubernetes integration (phase 5 — design)

Multi-cluster is first class: today one k3s on a minipc, tomorrow another cluster on any
node — with no manual configuration.

## Autodiscovery

The agent checks its node for cluster markers using its read-only host rootfs mount:
kubeconfigs at `/etc/rancher/k3s/k3s.yaml` (k3s), `/etc/kubernetes/admin.conf` (kubeadm),
`/var/lib/k0s/pki/admin.conf` (k0s), plus port 6443 listening. It reports `k8s_detected`
with distro, version, API endpoint and — when readable — the kubeconfig content.

The hub then creates the cluster as *discovered*: if a kubeconfig arrived, it rewrites
`server: https://127.0.0.1:6443` to an address it can actually reach and starts watching
immediately. The candidates, best first: the node's name as the hub resolves it (a
DNS/MagicDNS route survives address changes), the host IPv4 addresses the agent reports in
`k8s_detected` (read from the host network namespace under `HOST_PROC`), and last the
WebSocket peer address — which, when the hub's published port goes through Docker's
userland proxy, is the hub's own bridge gateway and reachable from nowhere else. The whole
list is kept on the cluster (`api_candidates`); if the API stops connecting, the sync loop
re-resolves the name, probes the other candidates and switches to the first that answers.
`PATCH /api/v1/k8s/clusters/{id}` with `api_url` is the manual override.

While a cluster has not synced for a couple of minutes its cards degrade to **unknown**
(grey) and the dashboard says so — the last replica counts are a snapshot from before the
outage, not health. Otherwise the UI shows "cluster detected on <node> — add credentials". If TLS verification fails because the reachable IP is not in
the API server cert SANs (typical with Tailscale IPs), the UI explains k3s `tls-san` and
offers a per-cluster `insecure_skip_verify` toggle.

## Watching

The hub — never the agents — watches each cluster: a thin httpx client using streaming
`?watch=true` with `resourceVersion` resume and a full relist every 5min
(`hub/app/k8s/informer.py`), so a card moves about a second after its workload. One watcher
per cluster; clusters with no agent can be added manually (mounted kubeconfig or
url + token + ca). A token that may list but not watch is polled every 30 s instead.

Deploys and failing workloads are still judged every 30 s, not on every change: those
rules count syncs to tell a hiccup from a failure (docs/notifications.md). The same tick
asks for `/version`, which is how a watch over a dead connection is noticed, and for the
cpu and memory of each pod (metrics-server cannot be watched).

Watched resources: pods, services; apps/: deployments,
daemonsets, statefulsets; argoproj.io/: applications; batch/: **cronjobs, jobs** (Job completions are recorded as
`k8s_job_runs` — success, duration, failure reason — which is exactly the backup-cronjob
monitoring case); networking.k8s.io/: ingresses.

## Ingress checks

The hub probes every hostname the clusters' Ingresses serve once a minute, through the
gateway like a user, next to the Docker routes: latency and uptime history, both in the
Gateway view. A cluster's services come and go for good reasons, so one is announced as
down (`endpoint.status`) only when nothing else explains it:

- three failed probes in a row, of a host that had answered before;
- its workload is ready. One that is not is `k8s.workload.failing`'s to tell; one scaled
  to zero is *paused*: not probed, not down, a gap in its history (a backup that stops
  everything while it copies is silent);
- the cluster is in sync. When it is not, that is `k8s.stale`;
- every service of a cluster at once is a single notification.

Certificates are read off the same connection, and one that serves many hosts warns once.

## RBAC

Two roles, pick per cluster. The viewer is enough for everything the dashboard
shows; the operator adds exactly the ephemeral verbs the control plane needs
([examples/k8s/rbac-operator.yaml](../examples/k8s/rbac-operator.yaml):
`pods: delete`, `pods/log`, `pods/exec`, `jobs: create`, ArgoCD `applications:
patch`) and deliberately nothing that Git already governs — images and replicas
live in the repo, and selfHeal would revert them anyway.

[examples/k8s/rbac.yaml](../examples/k8s/rbac.yaml): `ServiceAccount bifrost-viewer` +
ClusterRole with `get,list,watch` only, and a long-lived token Secret. No write verbs.
