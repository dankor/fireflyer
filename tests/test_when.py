"""Time for filters (`fireflyer/when.py`): fixed and relative values, zones."""

from datetime import datetime, timezone

import pytest

from fireflyer import when

# Thursday 2026-12-17 14:30:45 UTC: 16:30 in Kyiv.
AT = datetime(2026, 12, 17, 14, 30, 45, tzinfo=timezone.utc)


@pytest.mark.parametrize("value, expected", [
    ("now", "2026-12-17 16:30+02:00"),              # this minute, seconds cut
    ("day", "2026-12-17 00:00+02:00"),
    ("day-6d", "2026-12-11 00:00+02:00"),
    ("week", "2026-12-14 00:00+02:00"),             # Monday
    ("month", "2026-12-01 00:00+02:00"),
    ("month-1m", "2026-11-01 00:00+02:00"),
    ("month-1min", "2026-11-30 23:59+02:00"),
    ("year", "2026-01-01 00:00+02:00"),
    ("year-1y", "2025-01-01 00:00+02:00"),
    ("sunday", "2026-12-13 00:00+02:00"),           # the last one, on or before today
    ("thursday", "2026-12-17 00:00+02:00"),
    ("now-24h", "2026-12-16 16:30+02:00"),
    ("now-30min", "2026-12-17 16:00+02:00"),
    ("day-1d+9h", "2026-12-16 09:00+02:00"),
    ("2026-12-01 00:00+05:00", "2026-11-30 21:00+02:00"),
    ("2026-12-01T00:00Z", "2026-12-01 02:00+02:00"),
])
def test_resolve(value, expected):
    with when.viewing("Europe/Kyiv", AT):
        assert when.text(when.resolve(value)) == expected


def test_a_month_step_keeps_to_the_last_day():
    march_31 = datetime(2026, 3, 31, 12, 0, tzinfo=timezone.utc)
    with when.viewing("UTC", march_31):
        assert when.text(when.resolve("day-1m")) == "2026-02-28 00:00+00:00"


def test_calendar_steps_and_exact_steps_differ_over_a_change_of_the_clocks():
    """On 2027-03-28 Kyiv's day has 23 hours: `day-1d` is yesterday's 00:00,
    `now-24h` an hour more than a day back on the wall clock."""
    at = datetime(2027, 3, 28, 12, 0, tzinfo=timezone.utc)       # 15:00 in Kyiv, summer time
    with when.viewing("Europe/Kyiv", at):
        assert when.text(when.resolve("day-1d")) == "2027-03-27 00:00+02:00"
        assert when.text(when.resolve("now-24h")) == "2027-03-27 14:00+02:00"


def test_a_skipped_time_moves_on_and_a_doubled_one_takes_the_earlier():
    skipped = when.localize(datetime(2027, 3, 28, 3, 30), "Europe/Kyiv")
    assert when.text(skipped, "Europe/Kyiv") == "2027-03-28 04:30+03:00"
    doubled = when.localize(datetime(2026, 10, 25, 3, 30), "Europe/Kyiv")
    assert when.text(doubled, "Europe/Kyiv") == "2026-10-25 03:30+03:00"


def test_a_relative_value_counts_in_the_zone_given():
    with when.viewing("Europe/Kyiv", AT):
        assert when.text(when.resolve("day", "America/New_York"), "America/New_York") == "2026-12-17 00:00-05:00"


@pytest.mark.parametrize("value, problem", [
    ("2026-06-01", True), ("2026-06-01 10:00", True), ("2026-06-01 10:00:30+00:00", True),
    ("2026-06-01 10:00+00:00", False), ("day-6d", False), ("12", False), ("north", False),
])
def test_check(value, problem):
    assert bool(when.check(value)) == problem


def test_a_zone_that_does_not_exist_is_utc():
    tokens = when.set_zone("Mars/Base")
    try:
        assert when.zone() == "UTC" and when.browser_zone() == "UTC"
    finally:
        when.reset(tokens)
    assert "Europe/Kyiv" in when.zones() and "US/Eastern" not in when.zones()


def test_the_zone_is_the_links_then_the_dashboards_then_the_browsers():
    tokens = when.set_zone("", "Asia/Tokyo")
    try:
        assert when.zone() == "Asia/Tokyo"
        dashboard = when.set_dashboard_zone("Europe/Kyiv")
        assert when.zone() == "Europe/Kyiv" and when.browser_zone() == "Asia/Tokyo"
        link = when.set_zone("America/New_York", "Asia/Tokyo")
        assert when.zone() == "America/New_York"
        when.reset(link)
        when._DASHBOARD.reset(dashboard)
    finally:
        when.reset(tokens)
    assert when.zone() == "UTC"
