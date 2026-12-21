# bifrost-notify

Notifications for coding agents and scripts through a [Bifrost](../README.md) hub. When a long
task finishes, a deploy fails or an agent needs a decision, it sends **one** self-contained
notification: it lands in the hub's inbox and, through the hub's alert rules, on the phones
running the Bifrost app. It speaks `POST /api/v1/notify`
([docs/notifications.md, F18](../docs/notifications.md#f18--producer-ingest-and-the-operator-key-removed)).

| | For | Needs |
| --- | --- | --- |
| `bifrost-notify` CLI | any agent or script with a shell | `python3` (stdlib only) |
| `bifrost-notify-mcp` server | any MCP client: Claude Code, Cursor, Codex, Gemini CLI… | `uv` |
| Claude Code skill | Claude Code, so it knows when and how to notify | the CLI on PATH |

[GUIDELINES.md](bifrost_notify/GUIDELINES.md) says what a good notification looks like; the
skill and the MCP tool carry the same rules.

## Install on a machine

1. A producer token for this machine: *Settings → Access → Tokens → Producer* in the dashboard,
   or on the hub `python -m app.cli token create --kind producer --name agents@<machine>`. One
   per machine: revoking it silences that machine only.
2. Install and configure:

   ```sh
   uv tool install "bifrost-notify[mcp] @ git+https://github.com/zurdi15/bifrost#subdirectory=notify"
   bifrost-notify-setup --url https://hub.example --token bfp_… --test
   claude mcp add --scope user bifrost-notify -- bifrost-notify-mcp
   ```

   `bifrost-notify-setup` writes `~/.config/bifrost-notify/notify.env` (mode 600) and installs
   the skill in `~/.claude/skills/bifrost-notify/`. Without `uv`, `cli.py` alone works with the
   system `python3`, reading the same file or `BIFROST_URL` / `BIFROST_NOTIFY_TOKEN`.

3. Make sure a rule sends these to the phones: producer notifications are the `notify.external`
   topic (`ok`/`info` are info, `warn`/`fail`/`ask` are warnings). A rule `notify.external`,
   min severity info, notifier push, target `*` sends every one of them.

## Use

```sh
bifrost-notify -s ok -t "turtletrips 1.7.0 desplegado" -H ginnugagap "Imagen … desplegada. HTTP 200."
printf '%s\n' "línea 1" "línea 2" | bifrost-notify -s fail -t "Tests rotos en bifrost"
bifrost-notify --dry-run -t "x" "y"     # the JSON, not sent
```

## Tests

```sh
cd notify && python3 -m unittest discover -s tests
```
