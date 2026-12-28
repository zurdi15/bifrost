# Home Assistant OS

A HAOS box joins Bifrost at three levels, from least to most:

1. **Monitored endpoint**: a `kind='endpoint'` node with a ping and/or HTTP check (e.g.
   `http://haos:8123/manifest.json`). Up/down and latency, nothing installed on the box.
2. **Home Assistant widget**: `url` + long-lived access token; the hub polls `/api/states`
   for the chosen entities.
3. **The agent as a Home Assistant app** (what used to be called an add-on): a full node,
   with metrics, disks and containers.

The app replaces the endpoint: the hub probes the node's own web (port 8123) through its
gateway route, so an outage of Home Assistant still warns.

## Installing the app

1. Settings → Apps → App store → ⋮ → Repositories: add `https://github.com/zurdi15/bifrost`.
2. Install **Bifrost Agent** and fill in the hub URL and the enroll token in *Configuration*.
3. Turn **Protection mode** off in *Info*, and start it.

With protection off the app has full access to the machine, as any agent with the Docker
socket has. With it on, the agent refuses to start and its log says why: it would report its
own container as the host, under a new identity on every start.

| Option | Env var |
|---|---|
| `hub_url` | `BIFROST_AGENT_HUB_URL` |
| `enroll_token` | `BIFROST_AGENT_ENROLL_TOKEN` |
| `node_name` | `BIFROST_AGENT_NODE_NAME` |
| `ui_url` | `BIFROST_AGENT_UI_URL` (empty: port 8123 of the node) |
| `control` | `BIFROST_AGENT_CONTROL` |

## How it works

- **Same image** as everywhere else (`ghcr.io/zurdi15/bifrost-agent`). `haos/config.yaml` sets
  `BIFROST_AGENT_HAOS=true`, which makes the agent read its settings from `/data/options.json`.
- **The host through PID 1.** The Supervisor offers no mount of `/`, so `HOST_ROOT` is
  `/proc/1/root`: that is what `host_pid`, `SYS_PTRACE` and `apparmor: false` are for.
  `full_access`, `SYS_RAWIO` and `SYS_ADMIN` are for SMART.
- **One row per partition.** HAOS binds its data and overlay partitions in some twenty places;
  each device is reported once.
- **The Supervisor's containers stay out of the way.** They are parts of the machine: hidden on
  the dashboard, without a gateway route and out of Updates, which Home Assistant handles
  itself. Any of them can be shown from its card (Dashboard → show hidden). Home Assistant run
  as a plain container is an ordinary service.
- **No reboot from the hub** (`host.control`): use Home Assistant, which stops its apps first.
- **Versions.** On a `v*` tag, the release workflow writes the version into
  `haos/config.yaml` on `main` after publishing the image; that is what makes Home Assistant
  offer the update.
