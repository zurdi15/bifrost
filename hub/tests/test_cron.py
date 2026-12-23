from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from app.k8s.cron import next_run, parse

MADRID = "Europe/Madrid"


def at(text: str, tz: str = MADRID) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=ZoneInfo(tz))


def test_monthly_backup_schedule_in_madrid():
    # The reference backup CronJob: days 5, 15, 25 at 03:00 Madrid time.
    got = next_run("0 3 5,15,25 * *", at("2026-08-25T10:00"), MADRID)
    assert got == at("2026-09-05T03:00")
    # Exactly at fire time → the next one, never the same minute.
    assert next_run("0 3 5,15,25 * *", at("2026-09-05T03:00"), MADRID) == at("2026-09-15T03:00")
    # The answer carries the schedule's zone, whatever zone `after` used.
    got = next_run("0 3 5,15,25 * *", datetime(2026, 9, 14, 23, 30, tzinfo=UTC), MADRID)
    assert got == at("2026-09-15T03:00")


def test_steps_ranges_names_and_macros():
    assert next_run("*/15 * * * *", at("2026-01-01T10:07"), MADRID) == at("2026-01-01T10:15")
    # Friday → Monday.
    assert next_run("0 3 * * 1-5", at("2026-08-28T12:00"), MADRID) == at("2026-08-31T03:00")
    assert next_run("0 0 1 jan *", at("2026-02-01T00:00"), MADRID) == at("2027-01-01T00:00")
    assert next_run("@hourly", at("2026-01-01T10:07"), MADRID) == at("2026-01-01T11:00")
    assert next_run("30 4 * * sun", at("2026-08-25T00:00"), MADRID) == at("2026-08-30T04:30")


def test_dom_and_dow_fire_on_either():
    # Vixie semantics: both restricted → either matches. Friday the 11th of
    # September 2026 comes before the 13th.
    assert next_run("0 0 13 * fri", at("2026-09-10T12:00"), MADRID) == at("2026-09-11T00:00")


def test_spring_forward_gap_is_skipped():
    # 02:30 does not exist on 2026-03-29 in Madrid (clocks jump 02:00 → 03:00).
    got = next_run("30 2 * * *", at("2026-03-28T12:00"), MADRID)
    assert got == at("2026-03-30T02:30")


def test_utc_default_and_bad_expressions():
    got = next_run("0 12 * * *", datetime(2026, 1, 1, 13, 0, tzinfo=UTC), None)
    assert got == datetime(2026, 1, 2, 12, 0, tzinfo=UTC)
    # Unknown zones fall back to UTC instead of blowing up the widget.
    assert next_run("0 12 * * *", datetime(2026, 1, 1, 13, 0, tzinfo=UTC), "Mars/Olympus")
    with pytest.raises(ValueError):
        parse("0 3 * *")
    with pytest.raises(ValueError):
        parse("61 * * * *")
    assert next_run("0 0 31 2 *", at("2026-01-01T00:00"), MADRID) is None


def test_prev_run_mirrors_next_run():
    from app.k8s.cron import prev_run

    now = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
    for expr in ("0 3 5,15,25 * *", "*/7 4 * * 1-5", "30 2 1 1 *", "@hourly", "0 0 13 * 5"):
        last = prev_run(expr, now, "Europe/Madrid")
        assert last <= now
        # Nothing fires between the last one and now…
        assert next_run(expr, last, "Europe/Madrid") > now
        # …and a fire time is its own last run.
        assert prev_run(expr, last, "Europe/Madrid") == last
    assert prev_run("0 0 30 2 *", now) is None
