---
name: bifrost-notify
description: Send the user a notification through their Bifrost hub (inbox + the Bifrost app on their phone) from any project. Use when a long-running task finishes, a build/deploy/test run fails, or you need the user's decision while they may be away from the terminal. Triggers - "avísame", "notify me", "ping me when done", "mándame un aviso cuando termines", "manda verificación".
allowed-tools: Bash(bifrost-notify:*)
---

# Bifrost notify

Sends one notification to the user's Bifrost hub: it lands in the inbox and, through the hub's
alert rules, on their phone. The hub URL and a producer token are already on the machine
(`~/.config/bifrost-notify/notify.env` or `BIFROST_URL`/`BIFROST_NOTIFY_TOKEN`): never ask for
them, never print them.

## Usage

If the `bifrost-notify` MCP server is available, its `notify` tool does it without a shell.
Otherwise:

```bash
bifrost-notify -s ok -t "<project version verb>" "<body>"
printf '%s\n' "<multi-line body>" | bifrost-notify -s ok -t "<title>"   # body from stdin
```

Not on PATH: `uvx --from "git+https://github.com/zurdi15/bifrost#subdirectory=notify" bifrost-notify …`.

| Flag | Meaning |
|---|---|
| `-s, --status` | `ok` · `fail` · `warn` · `info` · `ask`. Default `ok`. `fail`/`warn`/`ask` are alerts. |
| `-t, --title` | One-line headline. |
| `-p, --project` | Project (default: the git repo or the cwd name). |
| `-H, --host` | Host (default: this machine). Pass the deploy target when that is what matters. |
| `-u, --url` | Optional link (release, PR, CI run). |
| `--tag` | Optional thread id (`deploy:app:1.2.0`). |
| `-c, --category` | `agent` (default) · `deploy` · `system`. |
| `-k, --key` | Idempotency key: the same key twice sends once (retries). |
| `--dry-run` | Print the JSON instead of sending it. |

## Message guidelines (full text: GUIDELINES.md next to this file)

- **Title**: `project version verb`, past tense, no full stop, no icon (the status draws it).
- **Body**, in order: what was done (with image, tag, commit); how it was verified (Argo state,
  HTTP code, tests green — say it if something could not be verified); on a release,
  `Novedades X.Y.Z:` with one `- ` line per change written for the app's user; the next step or,
  with `ask`, the exact question.
- In the user's language. Plain text: no Markdown, no code blocks.
- Self-contained and short: it is read on a phone without the terminal.
- **One** notification per task, when it is actually finished or blocked. No progress pings
  unless asked.
- No secrets, tokens or whole files. `fail` carries the exact error and where.
- Exit `0` = delivered. Non-zero prints the reason on stderr: tell the user in the terminal, do
  not retry in a loop.
