"""The date-range picker (`fireflyer/date_range.py`): two text fields, a zone,
quick options, and a calendar for each end."""

import json
import re
from datetime import datetime, timezone
from html import unescape

import pytest

from fireflyer import date_range, when

# Wednesday 2026-06-17, 09:30 UTC: 12:30 in Kyiv.
AT = datetime(2026, 6, 17, 9, 30, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def kyiv():
    with when.viewing("Europe/Kyiv", AT):
        yield


def _field(html, name):
    return re.search(rf'name="{name}" value="([^"]*)"', html).group(1)


def _days(month_html):
    return {
        int(n): cls.split()
        for cls, n in re.findall(r'class="ff-cal-day ?([^"]*)"[^>]*>(\d+)</button>', month_html)
    }


def _months(html):
    return html.split('class="ff-cal-month"')[1:]


def test_a_day_alone_is_its_first_or_last_minute_in_the_zone():
    assert date_range.complete("2026-06-03", "Europe/Kyiv", False) == "2026-06-03 00:00+03:00"
    assert date_range.complete("2026/06/03", "Europe/Kyiv", True) == "2026-06-03 23:59+03:00"
    assert date_range.complete("day-6d", "Europe/Kyiv", False) == "day-6d"


def test_the_left_calendar_sets_the_start_and_the_right_one_the_end():
    html = date_range.respond({"filter_zone": "Europe/Kyiv", "pick_from": "2026-06-03"})
    assert _field(html, "filter_from") == "2026-06-03 00:00+03:00"
    html = date_range.respond({"filter_from": "2026-06-03 00:00+03:00", "filter_zone": "Europe/Kyiv",
                               "pick_to": "2026-06-05"})
    assert _field(html, "filter_to") == "2026-06-05 23:59+03:00"
    # It stays open: only the row's ✓ applies the filter.
    assert "<details class=\"ff-range is-complete\" open>" in html


def test_the_range_runs_forward():
    """An end before the start moves the start to that day, and a start after
    the end moves the end."""
    state = {"filter_from": "2026-06-10 00:00+03:00", "filter_to": "2026-06-12 23:59+03:00",
             "filter_zone": "Europe/Kyiv"}
    html = date_range.respond({**state, "pick_to": "2026-06-04"})
    assert (_field(html, "filter_from"), _field(html, "filter_to")) == (
        "2026-06-04 00:00+03:00", "2026-06-04 23:59+03:00")
    html = date_range.respond({**state, "pick_from": "2026-06-20"})
    assert (_field(html, "filter_from"), _field(html, "filter_to")) == (
        "2026-06-20 00:00+03:00", "2026-06-20 23:59+03:00")


def test_the_range_is_marked_and_labelled():
    html = date_range.render("2026-06-03 00:00+03:00", "2026-06-05 23:59+03:00", "Europe/Kyiv")
    june = _days(_months(html)[0])
    assert "is-start" in june[3] and "in-range" in june[4] and "is-end" in june[5]
    assert "in-range" not in june[2] and "in-range" not in june[6]
    assert '<span class="ff-range-label">Jun 3 – Jun 5, 2026</span>' in html
    assert "is-today" in june[17]


def test_a_quick_option_writes_a_relative_range_and_shows_its_name():
    html = date_range.respond({"filter_zone": "Europe/Kyiv", "preset": "Last 7 days"})
    assert (_field(html, "filter_from"), _field(html, "filter_to")) == ("day-6d", "now")
    assert '<span class="ff-range-label">Last 7 days</span>' in html
    assert re.search(r'class="ff-cal-preset is-active"[^>]*>Last 7 days<', html)
    june = _days(_months(html)[0])
    assert "is-start" in june[11] and "is-end" in june[17]


def test_each_calendar_moves_alone_and_has_month_and_year_selects():
    html = date_range.render("2026-06-03 00:00+03:00", "2026-08-05 23:59+03:00", "Europe/Kyiv")
    left, right = _months(html)
    assert re.search(r'name="left_month".*?<option value="6" selected>Jun', left, re.S)
    assert re.search(r'name="right_month".*?<option value="8" selected>Aug', right, re.S)
    html = date_range.respond({"filter_from": "2026-06-03 00:00+03:00", "filter_zone": "Europe/Kyiv",
                               "left_month": "6", "left_year": "2026", "right_month": "8",
                               "right_year": "2026", "step": "left:-1"})
    left, right = _months(html)
    assert re.search(r'<option value="5" selected>May', left)
    assert re.search(r'<option value="8" selected>Aug', right)
    assert re.search(r'name="right_year".*?<option value="2026" selected>2026', right, re.S)


def test_it_opens_on_the_start_or_the_anchor():
    html = date_range.render(anchor="2025-12-31")
    assert re.search(r'<option value="12" selected>Dec', _months(html)[0])
    assert re.search(r'<option value="1" selected>Jan', _months(html)[1])


def test_a_new_zone_keeps_the_days():
    """A day picked in Kyiv is the same day in New York: the wall time stays,
    the offset changes. A relative value has no offset to change."""
    html = date_range.respond({"filter_from": "2026-06-03 00:00+03:00", "filter_to": "now",
                               "filter_zone": "America/New_York", "rezone": "Europe/Kyiv"})
    assert _field(html, "filter_from") == "2026-06-03 00:00-04:00"
    assert _field(html, "filter_to") == "now"
    assert _field(html, "filter_zone") == "America/New_York"


def test_typing_redraws_the_calendars_alone():
    body = date_range.respond({"filter_from": "day-1d", "filter_to": "now", "filter_zone": "Europe/Kyiv",
                               "part": "body"})
    assert body.startswith('<div class="ff-cal-body">') and "filter_from" not in body
    assert "is-start" in _days(_months(body)[0])[16]


def test_every_control_carries_the_picker_and_its_own_action():
    """A GET that carries the picker's fields — never the panel's form, or the
    dashboard's hidden inputs."""
    html = date_range.render("2026-06-03 00:00+03:00", required=True)
    cal = re.search(r'<div class="ff-cal"[^>]*>', html).group(0)
    assert 'hx-include="closest .ff-range"' in cal and 'hx-params="not open_filter"' in cal
    assert json.loads(unescape(re.search(r"hx-vals='([^']*)'", cal).group(1))) == {"required": "1"}
    day = re.search(r'<button type="button" class="ff-cal-day[^"]*"[^>]*>', html).group(0)
    assert json.loads(unescape(re.search(r"hx-vals='([^']*)'", day).group(1))) == {"pick_from": "2026-06-01"}
    # The selects are not part of the panel's form: only the fields are.
    assert all('form="ff-none"' in s for s in re.findall(r"<select[^>]*>", html))
    assert re.search(r'<input class="ff-input ff-cal-typed" name="filter_from"[^>]*required', html)


def test_the_zone_field_uses_the_pages_list_with_the_browsers_zone_first():
    html = date_range.render()
    assert 'list="ff-zones"' in html and "<option" not in re.search(
        r'<input[^>]*name="filter_zone"[^>]*>', html).group(0)
    with when.viewing("America/New_York"):
        token = when.set_zone("America/New_York", "Asia/Tokyo")
        try:
            zones = date_range.zone_list()
        finally:
            when.reset(token)
    assert zones[:2] == ["Asia/Tokyo", "America/New_York"] and "Europe/Kyiv" in zones
