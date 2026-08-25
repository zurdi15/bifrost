"""Update policies: what the registry may propose for a service. A row per
target, `*` for the default, a built-in default under that. Cached in
memory — the serializers ask on every card."""

import re
import time

from sqlalchemy import select

from app.db import session_scope
from app.models import UpdatePolicy

TRACKS = ("pinned", "patch", "minor", "major", "digest")
DEFAULT_TRACK = "major"
DEFAULT_IGNORE_RE = r"(?i)(rc|beta|alpha|dev|nightly|preview)"

_cache: dict[str, dict] = {}


def load() -> None:
    with session_scope() as session:
        rows = session.scalars(select(UpdatePolicy)).all()
        _cache.clear()
        _cache.update(
            {row.subject: {"track": row.track, "ignore_re": row.ignore_re} for row in rows}
        )


def resolve(target: str) -> dict:
    """{track, ignore_re, inherited}: the target's own row, else `*`, else
    the built-in default."""
    own = _cache.get(target)
    if own is not None:
        return {**own, "inherited": False}
    default = _cache.get("*")
    if default is not None:
        return {**default, "inherited": True}
    return {"track": DEFAULT_TRACK, "ignore_re": DEFAULT_IGNORE_RE, "inherited": True}


def validate(track: str, ignore_re: str | None) -> None:
    if track not in TRACKS:
        raise ValueError(f"track must be one of {', '.join(TRACKS)}")
    if ignore_re:
        try:
            re.compile(ignore_re)
        except re.error as exc:
            raise ValueError(f"ignore_re is not a valid regex: {exc}") from exc


def put(subject: str, track: str, ignore_re: str | None) -> dict:
    validate(track, ignore_re)
    with session_scope() as session:
        row = session.scalar(select(UpdatePolicy).where(UpdatePolicy.subject == subject))
        if row is None:
            row = UpdatePolicy(subject=subject)
            session.add(row)
        row.track = track
        row.ignore_re = ignore_re or (
            DEFAULT_IGNORE_RE if subject == "*" else resolve("*")["ignore_re"]
        )
        row.updated_at = int(time.time())
    load()
    return {"subject": subject, **resolve(subject)}


def delete(subject: str) -> bool:
    with session_scope() as session:
        row = session.scalar(select(UpdatePolicy).where(UpdatePolicy.subject == subject))
        if row is None:
            return False
        session.delete(row)
    load()
    return True


def all_rows() -> list[dict]:
    return [{"subject": subject, **policy} for subject, policy in sorted(_cache.items())]
