"""bifrost-notify — notifications for agents and scripts through a Bifrost hub.

- `bifrost_notify.cli`: the notifier (stdlib only; the file works on its own).
- `bifrost_notify.mcp_server`: an MCP server (stdio) with one tool, `notify`.
- `bifrost_notify.setup`: saves the hub URL and token, installs the Claude Code skill.
"""

from .cli import build, load_config, send

__all__ = ["build", "load_config", "send"]
