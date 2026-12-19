"""A date-range picker: one field shows the range, a click opens it.

What it holds is two text fields, the start and the end, and a zone:

- a field takes a fixed value (`2026-12-01 00:00+02:00`, or a date alone,
  which becomes 00:00 for the start and 23:59 for the end) or a relative one
  (`day-6d`, `now`) — see `when.py`;
- the **left calendar sets the start** (00:00), the **right one the end**
  (23:59); each has its own ‹ › and a month and a year select;
- the **quick options** write a relative range (`Last 7 days` = `day-6d` to
  `now`), which moves with the clock;
- the **zone**: the days are this zone's. Empty is **Auto**, the viewer's
  zone (the link's `z`, the dashboard's `zone:`, the browser's), which the
  picker carries as `auto_zone` and `auto_source`. A dropdown with a search:
  Auto first, then every zone (`zone_list`). The list loads when the
  dropdown opens (`part=zones`), and its search narrows it on the server
  (`zone_q`). A zone picked (`pick_zone`) stays with the filter (`zone:`).

The picker stays open until the filter is applied (the row's ✓ or +).

No JavaScript: a checkbox and its label open it, and every control is an htmx GET
to `/filter/range` that carries the picker's fields (`hx-include` of the
picker), which the server applies and answers with the picker re-rendered.
Typing in a field re-renders the calendars alone, so the field keeps focus.
Being a GET that carries its own state, it never drags a surrounding form
along: one control serves the dashboard's filter panel and the chart builder.

The fields it submits — `filter_from`, `filter_to`, `filter_zone` — are what
`params.parse_filters` reads.
"""

from __future__ import annotations

import calendar
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path

import jinja2

from fireflyer import when

RANGE_ENDPOINT = "/filter/range"
# The zone list's first entry: no zone of the filter's own, the viewer's.
AUTO = "Auto"

_TEMPLATE = jinja2.Template(
    (Path(__file__).parent / "date_range.html").read_text(), autoescape=True
)
# The zone dropdown's list: what opening it, or its search, loads.
_ZONES_TEMPLATE = jinja2.Template(
    (Path(__file__).parent / "date_range_zones.html").read_text(), autoescape=True
)
# Weeks start on Monday (ISO 8601).
_WEEKDAYS = ("Mo", "Tu", "We", "Th", "Fr", "Sa", "Su")
_CALENDAR = calendar.Calendar(firstweekday=0)
_MONTHS = tuple(calendar.month_abbr)[1:]
# The quick options: a name and the relative range it writes.
PRESETS = (
    ("Today", "day", "now"),
    ("Yesterday", "day-1d", "day-1min"),
    ("Last 7 days", "day-6d", "now"),
    ("This month", "month", "now"),
    ("Last month", "month-1m", "month-1min"),
    ("This year", "year", "now"),
)


def _day(text) -> date | None:
    try:
        return date.fromisoformat(str(text)[:10])
    except ValueError:
        return None


def _month(year, month) -> date | None:
    try:
        return date(int(year), int(month), 1)
    except (TypeError, ValueError):
        return None


def _shift(month: date, by: int) -> date:
    index = month.year * 12 + month.month - 1 + by
    return date(index // 12, index % 12 + 1, 1)


def _instant(value: str, zone: str) -> datetime | None:
    """A field's value as an instant, or None while it is not one."""
    return when.resolve(value, zone) if value else None


def complete(value: str, zone: str, end: bool) -> str:
    """A typed date alone (`2026-12-01`, or with `/` or `.`) as the fixed
    value it means: its first minute for the start, its last for the end, in
    `zone`. Anything else as it is."""
    value = value.strip()
    day = _day(value.replace("/", "-").replace(".", "-")) if len(value) == 10 else None
    if day is None:
        return value
    wall = datetime(day.year, day.month, day.day, 23 if end else 0, 59 if end else 0)
    return when.text(when.localize(wall, zone), zone)


def _in_zone(value: str, old: str, new: str) -> str:
    """A fixed value picked as a day of zone `old`, as the same wall time in
    zone `new`: the days stay the days. A relative value as it is."""
    if not when.is_fixed(value) or old == new:
        return value
    wall = when.parse_fixed(value).replace(tzinfo=None)
    return when.text(when.localize(wall, new), new)


def _label(low: str, high: str, zone: str) -> str:
    """What the closed field shows: a range that moves with the clock as
    written (`month – now`, a quick option's too), as the filter panel shows
    it — its dates are the title (`_dates`); else the dates."""
    if low and high and (when.is_relative(low) or when.is_relative(high)):
        return f"{low} – {high}"
    return _dates(low, high, zone)


def _now_is(value: str, zone: str) -> str:
    """A relative value's instant now, in `zone`, to the minute
    (`2026-12-17 00:00`): shown faint in its field. "" for any other value."""
    if not when.is_relative(value):
        return ""
    return when.text(when.resolve(value, zone), zone)[:16]


def _dates(low: str, high: str, zone: str) -> str:
    """The days `low`–`high` are now, in `zone`: `Dec 11 – Dec 17, 2026`, with
    times when they are not whole days."""
    start, end = _instant(low, zone), _instant(high, zone)
    if start is None or end is None:
        return ""
    tz = when.zone_info(zone)
    start, end = start.astimezone(tz), end.astimezone(tz)
    whole = (start.hour, start.minute, end.hour, end.minute) == (0, 0, 23, 59)

    def one(moment, year):
        text = f"{moment:%b} {moment.day}" + (f", {moment.year}" if year else "")
        return text if whole else f"{text} {moment:%H:%M}"

    if whole and start.date() == end.date():
        return one(start, True)
    return f"{one(start, start.year != end.year)} – {one(end, True)}"


def _grid(month: date, side: str, start, end, today: date, zone: str) -> dict:
    """One calendar: a click on a day of the left one sets the start, of the
    right one the end."""
    days = []
    for day in _CALENDAR.itermonthdates(month.year, month.month):
        if day.month != month.month:
            days.append(None)                  # padding before the 1st / after the end
            continue
        classes = [
            name for name, on in (
                ("is-start", day == start),
                ("is-end", day == end),
                ("in-range", start and end and start < day < end),
                ("is-today", day == today),
            ) if on
        ]
        days.append({
            "num": day.day,
            "label": f"{day:%A}, {day:%B} {day.day}, {day.year}",
            "classes": " ".join(classes),
            "pick": day.isoformat(),
        })
    years = range(min(month.year, today.year) - 10, max(month.year, today.year) + 2)
    return {
        "side": side,
        "month": month.month,
        "year": month.year,
        "months": list(enumerate(_MONTHS, 1)),
        "years": list(years),
        "days": days,
    }


def zone_list(query: str = "") -> list[str]:
    """The zones the picker offers, Auto first; with `query`, those whose name
    holds it (any case, a space for `_`: `new york`)."""
    words = query.strip().lower().replace("_", " ")
    zones = [z for z in when.zones() if words in z.lower().replace("_", " ")]
    return ([AUTO] if not words or words in AUTO.lower() else []) + zones


def auto_label(zone: str, source: str) -> str:
    """What Auto is, beside it in the list: `Europe/Kyiv · browser time zone`."""
    return f"{zone} · {source} time zone" if source else zone


def picked_zone(value: str) -> str:
    """The zone field's value as the filter's zone: "" for Auto (or empty, or
    a zone that does not exist)."""
    value = (value or "").strip()
    return value if value.lower() != AUTO.lower() and when.zone_info(value) else ""


def render(low="", high="", zone="", left=None, right=None, anchor="", is_open=False,
           required=False, part="", auto="", auto_source="", uid="") -> str:
    """The picker. `low` / `high` are the field values ("" when unset), `zone`
    the zone picked ("" for Auto: `auto`, else the viewer's). The calendars show `left` and
    `right` (first days of months); without them the left one opens on the
    start's month — else `anchor`, the latest day in the data, so a picker
    over last year's orders doesn't open on an empty today — and the right one
    on the end's month, else the month after. `part="body"`: the calendars
    and the quick options alone, for a field being typed in."""
    picked = picked_zone(zone)
    if not when.zone_info(auto):
        auto, auto_source = when.zone(), when.zone_source()
    zone = picked or auto
    tz = when.zone_info(zone)
    start, end = _instant(low, zone), _instant(high, zone)
    start_day = start.astimezone(tz).date() if start else None
    end_day = end.astimezone(tz).date() if end else None
    today = when.now().astimezone(tz).date()
    left = left or (start_day and start_day.replace(day=1)) or (
        _day(anchor) and _day(anchor).replace(day=1)) or today.replace(day=1)
    right = right or (end_day and end_day.replace(day=1)) or _shift(left, 1)
    return _TEMPLATE.render(
        part=part,
        # The checkbox its label opens; a redraw of the body keeps it.
        uid=uid or f"ff-range-{uuid.uuid4().hex[:8]}",
        low_at=_now_is(low, zone),
        high_at=_now_is(high, zone),
        oob=False,
        low=low,
        high=high,
        zone=zone,
        picked=picked,
        auto=auto,
        auto_source=auto_source,
        label=_label(low, high, zone),
        dates=_dates(low, high, zone),
        complete=bool(start and end),
        is_open=is_open,
        required=required,
        weekdays=_WEEKDAYS,
        months=[_grid(left, "left", start_day, end_day, today, zone),
                _grid(right, "right", start_day, end_day, today, zone)],
        presets=[{"name": name, "active": (a, b) == (low, high)} for name, a, b in PRESETS],
        req="1" if required else "",
        endpoint=RANGE_ENDPOINT,
    )


def respond(query) -> str:
    """The `/filter/range` answer to one control: a day of the left calendar
    (`pick_from`) or the right one (`pick_to`), a quick option (`preset`), a
    month arrow (`step`: `left:-1`, `right:1`), a month or year select, a
    zone picked (`pick_zone`; `Auto` for none), a field typed in
    (`part=body`), or the zone list, opened or searched (`part=zones`,
    `zone_q`).
    `query` holds the picker's fields."""
    low, high = query.get("filter_from", "").strip(), query.get("filter_to", "").strip()
    picked = picked_zone(query.get("filter_zone", ""))
    auto, auto_source = query.get("auto_zone", ""), query.get("auto_source", "")
    if not when.zone_info(auto):
        auto, auto_source = when.zone(), when.zone_source()
    if query.get("part") == "zones":
        return _ZONES_TEMPLATE.render(zones=zone_list(query.get("zone_q", "")), auto=AUTO, picked=picked,
                                      auto_label=auto_label(auto, auto_source), endpoint=RANGE_ENDPOINT)
    zone = picked or auto
    left = _month(query.get("left_year"), query.get("left_month"))
    right = _month(query.get("right_year"), query.get("right_month"))
    required = bool(query.get("required"))
    if query.get("part") == "body":
        return render(low, high, picked, left, right, is_open=True, required=required, part="body",
                      auto=auto, auto_source=auto_source, uid=query.get("uid", ""))
    if "pick_zone" in query:
        old, picked = zone, picked_zone(query["pick_zone"])
        zone = picked or auto
        low, high = _in_zone(low, old, zone), _in_zone(high, old, zone)
    step = query.get("step", "")
    if step:
        side, _, by = step.partition(":")
        if side == "left" and left:
            left = _shift(left, int(by or 0))
        elif side == "right" and right:
            right = _shift(right, int(by or 0))
    preset = query.get("preset", "")
    found = next(((a, b) for name, a, b in PRESETS if name == preset), None)
    if found:
        low, high = found
        left = right = None                       # open on where the range is
    for key, end in (("pick_from", False), ("pick_to", True)):
        day = _day(query.get(key, ""))
        if day is None:
            continue
        picked = complete(day.isoformat(), zone, end)
        if end:
            high = picked
        else:
            low = picked
        # The range runs forward: a start after the end moves the end to the
        # start's day, and an end before the start the start to its day.
        start, stop = _instant(low, zone), _instant(high, zone)
        if start and stop and start > stop:
            other = when.text(start if not end else stop, zone)[:10]
            if end:
                low = complete(other, zone, False)
            else:
                high = complete(other, zone, True)
    return render(low, high, picked, left, right, is_open=True, required=required,
                  auto=auto, auto_source=auto_source)
