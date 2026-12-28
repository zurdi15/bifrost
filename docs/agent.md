# Agent deployment

The agent ships only as a Docker image (`ghcr.io/zurdi15/bifrost-agent`, amd64 + arm64). On
Home Assistant OS that image installs as an app: [haos.md](haos.md).
See [examples/docker-compose.agent.yml](../examples/docker-compose.agent.yml).

## Required configuration

| Env var | Meaning |
|---|---|
| `BIFROST_AGENT_HUB_URL` | Hub base URL reachable from the node (`http://` or `https://`) |
| `BIFROST_AGENT_ENROLL_TOKEN` | Must match the hub's `BIFROST_ENROLL_TOKEN` |
| `BIFROST_AGENT_NODE_NAME` | Optional friendly name (default: the host's hostname, read from `HOST_ROOT/etc/hostname`, else `os.Hostname()` — correct under `uts: host`) |
| `BIFROST_AGENT_METRICS_INTERVAL` | Seconds between metric batches (default 10) |
| `BIFROST_AGENT_HOST_CONTROL` | `true` lets the hub reboot / shut down this host (`nsenter` into pid 1 → `systemctl reboot\|poweroff`); needs `pid: host` + `privileged: true`. Capability `host.control`. |
| `BIFROST_AGENT_DEPLOY_IMAGE` | Helper image for Docker deploys (`git pull --ff-only && docker compose up -d` in a throwaway container with the project's mounts and the clone owner's git credentials). Defaults to `ghcr.io/zurdi15/bifrost-deploy:<agent version>`. |
| `BIFROST_AGENT_CONTROL` | `true` lets the hub run Docker actions on this node (restart, logs, pull, deploy…) — advertised as the `docker.control` capability. Off by default. Note that `:ro` on the socket bind mount does not prevent writes: connecting to a unix socket never consults the mount flag, so this switch is the real guard. |

## Container permissions, least → most

Base (system metrics — always):

```yaml
pid: host
uts: host   # host hostname; without it the node shows up as a container id
volumes:
  - /proc:/host/proc:ro
  - /sys:/host/sys:ro
  - /:/host/rootfs:ro
  - /etc/machine-id:/etc/machine-id:ro
environment:
  HOST_PROC: /host/proc
  HOST_SYS: /host/sys
  HOST_ROOT: /host/rootfs
```

Docker discovery (phase 2): add `- /var/run/docker.sock:/var/run/docker.sock:ro`.

When the socket is mounted but the daemon does not answer yet (a host still starting its
containers after a boot), the agent waits up to 30 s for it. If the daemon is still silent it
starts without Docker, keeps probing every 30 s, and exits with status 1 once the daemon answers:
capabilities are fixed for the life of the process, so the container's restart policy
(`unless-stopped` in the example) brings it back with Docker enabled. Without a restart policy
that exit is final.

SMART (phase 4): add

```yaml
cap_add: [SYS_RAWIO, SYS_ADMIN]
devices: ["/dev/sda", "/dev/sdb", "/dev/nvme0"]
```

On NAS UIs (TerraMaster TOS, Synology…) where mapping devices one by one is painful,
`privileged: true` is the documented fallback.

## Odd boxes

On NAS/ARM machines whose data filesystem cannot host overlayfs (docker pull
fails mounting image layers with `invalid argument`), set
`"storage-driver": "vfs"` in `/etc/docker/daemon.json` and restart the
daemon. vfs skips copy-on-write — slower and hungrier on disk, but perfectly
fine for the single agent container.

## Identity

`fingerprint = sha256(/etc/machine-id)` (fallback: hostname + sorted MACs). The agent keeps
no state on disk: recreate the container freely, the hub reconciles by fingerprint.
