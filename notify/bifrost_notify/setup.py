"""bifrost-notify-setup — gets the notifier ready on this machine.

    bifrost-notify-setup --url https://hub.example --token bfp_…   # saves them
    bifrost-notify-setup --test                                     # sends a test notification

Writes ~/.config/bifrost-notify/notify.env (readable by the user only),
installs the Claude Code skill in ~/.claude/skills/bifrost-notify/ and shows
how to register the MCP server. Never prints the token. Create the token in
the dashboard (Settings → Access → Tokens → Producer) or on the hub:
`python -m app.cli token create --kind producer --name agents@<machine>`.
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

from .cli import CONFIG_FILE, NotifyError, build, load_config, parse_env_file, send

SOURCE = "git+https://github.com/zurdi15/bifrost#subdirectory=notify"
SKILL_DIR = Path("~/.claude/skills/bifrost-notify").expanduser()


def write_config(url: str, token: str, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = parse_env_file(path) if path.is_file() else {}
    existing.update({"BIFROST_URL": url.rstrip("/"), "BIFROST_NOTIFY_TOKEN": token})
    path.write_text("".join(f"{k}={v}\n" for k, v in existing.items()), encoding="utf-8")
    os.chmod(path, 0o600)


def install_skill() -> Path:
    SKILL_DIR.mkdir(parents=True, exist_ok=True)
    for name in ("SKILL.md", "GUIDELINES.md"):
        shutil.copyfile(Path(__file__).with_name(name), SKILL_DIR / name)
    return SKILL_DIR / "SKILL.md"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="bifrost-notify-setup", description=(__doc__ or "").split("\n\n")[0]
    )
    parser.add_argument("--url", help="the hub's address (https://…)")
    parser.add_argument("--token", help="a producer token (bfp_…) from the hub")
    parser.add_argument("--config", default=CONFIG_FILE, help=f"default {CONFIG_FILE}")
    parser.add_argument("--no-skill", action="store_true", help="do not install the skill")
    parser.add_argument("--test", action="store_true", help="send a test notification at the end")
    args = parser.parse_args(argv)

    config = Path(args.config).expanduser()
    if args.url or args.token:
        if not (args.url and args.token):
            parser.error("--url and --token go together")
        write_config(args.url, args.token, config)
        print(f"Saved in {config} (mode 600).")
    else:
        try:
            load_config()
        except NotifyError as exc:
            print(f"bifrost-notify-setup: {exc}", file=sys.stderr)
            return 1
        print("Hub and token already configured.")

    if not args.no_skill:
        print(f"Claude Code skill installed in {install_skill()}")

    print(
        "\nMCP server (optional, so the agent notifies by itself):\n"
        "  claude mcp add --scope user bifrost-notify -- bifrost-notify-mcp\n"
        f'  (any MCP client: command uvx, args --from "bifrost-notify[mcp] @ {SOURCE}" '
        "bifrost-notify-mcp)"
    )

    if args.test:
        try:
            hub_url, token = load_config()
            send(
                hub_url,
                token,
                build(
                    "If you read this, bifrost-notify works on this machine.",
                    status="info",
                    title="bifrost-notify test",
                    project="bifrost-notify",
                ),
            )
        except NotifyError as exc:
            print(f"bifrost-notify-setup: {exc}", file=sys.stderr)
            return 1
        print("Test notification sent.")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
