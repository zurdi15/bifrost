"""Telegram: the bot token is hub config, the rule target is the chat id.
Text keeps the `telegram-notify` shape so readers see no difference."""

from app.config import settings
from app.notify import channels

ICONS = {"ok": "✅", "fail": "❌", "warn": "⚠️", "info": "ℹ️", "ask": "❓"}  # noqa: RUF001
LIMIT = 4096


def text_of(view: dict) -> str:
    head = f"{ICONS.get(view.get('status') or 'info', 'ℹ️')} {view['title']}"  # noqa: RUF001
    context = " · ".join(
        part
        for part in (
            f"📁 {view['project']}" if view.get("project") else "",
            f"🖥️ {view['host']}" if view.get("host") else "",
        )
        if part
    )
    text = head + (f"\n{context}" if context else "")
    if view.get("body"):
        text += f"\n\n{view['body']}"
    return text[:LIMIT]


async def send(target: str, view: dict) -> None:
    token = settings.telegram_bot_token
    if not token:
        raise RuntimeError("BIFROST_TELEGRAM_BOT_TOKEN is not set")
    async with channels.client() as client:
        response = await client.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": target, "text": text_of(view), "disable_web_page_preview": True},
        )
        response.raise_for_status()
