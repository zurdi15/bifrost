"""bifrost-notify-mcp — an MCP server (stdio) with one tool: `notify`.

For any MCP client (Claude Code, Cursor, Codex, Gemini CLI…):

    uvx --from "bifrost-notify[mcp] @ git+https://github.com/zurdi15/bifrost#subdirectory=notify" bifrost-notify-mcp

The hub URL and token come from the environment (BIFROST_URL /
BIFROST_NOTIFY_TOKEN) or ~/.config/bifrost-notify/notify.env; the server never
shows them.
"""

from __future__ import annotations

import sys

from .cli import CATEGORIES, STATUSES, NotifyError, build, load_config, send

INSTRUCTIONS = (
    "Notify the user through their Bifrost hub with `notify` (it reaches the hub's inbox and "
    "the Bifrost app on their phone) when a long task finishes, a build/deploy/test fails, or "
    "you need their decision and they may be away from the terminal. ONE notification per "
    "task, when it is done or blocked; no progress pings. Write it in the user's language, "
    "plain text (no Markdown), self-contained and short: title `project version verb`; the "
    "body says what was done with its identifiers (image, tag, commit), how it was verified "
    "and, on a release, `Novedades X.Y.Z:` (or `What's new in X.Y.Z:`) with one line per "
    "change told for the app's user. Never include secrets. The hub URL and token are "
    "already configured: do not ask for them."
)


def _server():
    try:
        try:  # mcp 2.x renamed FastMCP → MCPServer; 1.x keeps FastMCP
            from mcp.server.mcpserver import MCPServer as Server
        except ImportError:
            from mcp.server.fastmcp import FastMCP as Server
    except ImportError as exc:  # pragma: no cover
        raise SystemExit(
            "bifrost-notify-mcp: the `mcp` package is missing. Install the extra: "
            'uv tool install "bifrost-notify[mcp] @ '
            'git+https://github.com/zurdi15/bifrost#subdirectory=notify"'
        ) from exc

    mcp = Server("bifrost-notify", instructions=INSTRUCTIONS)

    @mcp.tool()
    def notify(
        title: str,
        body: str,
        status: str = "ok",
        project: str | None = None,
        host: str | None = None,
        url: str | None = None,
        tag: str | None = None,
        category: str = "agent",
        dry_run: bool = False,
    ) -> str:
        """Send the user a notification through their Bifrost hub (a task finished or blocked).

        title: one-line headline `project version verb` (e.g. "turtletrips 1.7.0 desplegado").
        body: what was done (image/tag/commit), how it was verified and, on a release, what is new, one "- " line per change. Plain text in the user's language, no Markdown, no secrets.
        status: ok | fail | warn | info | ask (fail/warn/ask are alerts; ask = you need an answer).
        project: project shown with it (default: the git repo of the cwd).
        host: host shown with it (default: this machine; pass the deploy target when that matters).
        url: optional http(s) link to open from the notification (a release, a PR, a run).
        tag: optional thread id for notifications about the same thing (e.g. deploy:app:1.2.0).
        category: agent (default) | deploy | system.
        dry_run: return the JSON without sending it.
        """
        try:
            payload = build(
                body,
                status=status,
                title=title,
                project=project,
                host=host,
                url=url,
                tag=tag,
                category=category if category in CATEGORIES else "agent",
            )
            if dry_run:
                return str(payload)
            hub_url, token = load_config()
            answer = send(hub_url, token, payload)
        except NotifyError as exc:
            return f"error: {exc} (statuses: {', '.join(STATUSES)})"
        return f"sent: {answer.get('url') or answer.get('id', '')}"

    return mcp


def main() -> None:
    _server().run()


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
