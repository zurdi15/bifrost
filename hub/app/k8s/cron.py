"""Next and last fire times of a Kubernetes CronJob schedule.

Five-field Vixie cron (minute hour day-of-month month day-of-week) with `*`,
lists, ranges, steps, month/weekday names and the `@hourly`-style macros,
evaluated on the CronJob's wall clock (`spec.timeZone`, UTC when absent). The
walk is in local wall time so a schedule reads the way it is written; wall
times that do not exist (the spring-forward hour) are skipped, ambiguous ones
fire once.
"""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

MACROS = {
    "@yearly": "0 0 1 1 *",
    "@annually": "0 0 1 1 *",
    "@monthly": "0 0 1 * *",
    "@weekly": "0 0 * * 0",
    "@daily": "0 0 * * *",
    "@midnight": "0 0 * * *",
    "@hourly": "0 * * * *",
}
MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}  # fmt: skip
DAYS = {"sun": 0, "mon": 1, "tue": 2, "wed": 3, "thu": 4, "fri": 5, "sat": 6}
FIELDS = (
    ("minute", 0, 59, {}),
    ("hour", 0, 23, {}),
    ("dom", 1, 31, {}),
    ("month", 1, 12, MONTHS),
    ("dow", 0, 7, DAYS),
)
HORIZON = timedelta(days=366)


def _atom(token: str, names: dict[str, int]) -> int:
    token = token.lower()
    if token in names:
        return names[token]
    return int(token)


def _field(spec: str, low: int, high: int, names: dict[str, int]) -> set[int] | None:
    """The values a field allows; None for an unrestricted `*`."""
    if spec == "*":
        return None
    values: set[int] = set()
    for part in spec.split(","):
        part, _, step_text = part.partition("/")
        step = int(step_text) if step_text else 1
        if step < 1:
            raise ValueError(f"bad step in {spec!r}")
        if part == "*":
            start, end = low, high
        elif "-" in part:
            a, b = part.split("-", 1)
            start, end = _atom(a, names), _atom(b, names)
        else:
            start = end = _atom(part, names)
            if step_text:
                end = high
        if not (low <= start <= high and low <= end <= high) or start > end:
            raise ValueError(f"value out of range in {spec!r}")
        values.update(range(start, end + 1, step))
    return values


def parse(expr: str) -> list[set[int] | None]:
    expr = MACROS.get(expr.strip().lower(), expr.strip())
    parts = expr.split()
    if len(parts) != 5:
        raise ValueError(f"cron expression needs 5 fields: {expr!r}")
    parsed = [
        _field(spec, low, high, names)
        for spec, (_, low, high, names) in zip(parts, FIELDS, strict=True)
    ]
    dow = parsed[4]
    if dow is not None and 7 in dow:
        dow.discard(7)
        dow.add(0)
    return parsed


def _zone(tz: str | None):  # noqa: ANN202
    if not tz:
        return UTC
    try:
        return ZoneInfo(tz)
    except ZoneInfoNotFoundError:
        return UTC


def _day_matches(local: datetime, dom: set[int] | None, dow: set[int] | None) -> bool:
    # Vixie cron: when both are restricted, either one matching fires.
    weekday = (local.weekday() + 1) % 7  # Monday=0 → Sunday=0
    if dom is None and dow is None:
        return True
    if dom is None:
        return weekday in dow
    if dow is None:
        return local.day in dom
    return local.day in dom or weekday in dow


def _exists(local: datetime, zone) -> bool:  # noqa: ANN001
    """A wall time the zone actually has (spring-forward gaps do not)."""
    aware = local.replace(tzinfo=zone)
    return aware.astimezone(UTC).astimezone(zone).replace(tzinfo=None) == local


def next_run(expr: str, after: datetime, tz: str | None = None) -> datetime | None:
    """First fire time strictly after `after` (aware), in the schedule's
    zone; None when nothing fires within a year."""
    minute, hour, dom, month, dow = parse(expr)
    zone = _zone(tz)
    start = after.astimezone(zone).replace(second=0, microsecond=0, tzinfo=None)
    local = start + timedelta(minutes=1)
    limit = start + HORIZON
    while local <= limit:
        if month is not None and local.month not in month:
            if local.month == 12:
                local = local.replace(year=local.year + 1, month=1, day=1, hour=0, minute=0)
            else:
                local = local.replace(month=local.month + 1, day=1, hour=0, minute=0)
            continue
        if not _day_matches(local, dom, dow):
            local = (local + timedelta(days=1)).replace(hour=0, minute=0)
            continue
        if hour is not None and local.hour not in hour:
            local = (local + timedelta(hours=1)).replace(minute=0)
            continue
        if minute is not None and local.minute not in minute:
            local += timedelta(minutes=1)
            continue
        if _exists(local, zone):
            return local.replace(tzinfo=zone)
        local += timedelta(minutes=1)
    return None


def prev_run(expr: str, at: datetime, tz: str | None = None) -> datetime | None:
    """Last fire time at or before `at` (aware), in the schedule's zone; None
    when nothing fired within a year."""
    minute, hour, dom, month, dow = parse(expr)
    zone = _zone(tz)
    local = at.astimezone(zone).replace(second=0, microsecond=0, tzinfo=None)
    limit = local - HORIZON
    a_minute = timedelta(minutes=1)
    while local >= limit:
        if month is not None and local.month not in month:
            local = local.replace(day=1, hour=0, minute=0) - a_minute
            continue
        if not _day_matches(local, dom, dow):
            local = local.replace(hour=0, minute=0) - a_minute
            continue
        if hour is not None and local.hour not in hour:
            local = local.replace(minute=0) - a_minute
            continue
        if (minute is None or local.minute in minute) and _exists(local, zone):
            return local.replace(tzinfo=zone)
        local -= a_minute
    return None
