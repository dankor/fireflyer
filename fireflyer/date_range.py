"""A date-range picker: one field shows the range, a click opens it.

What it holds is two text fields, the start and the end, and a zone:

- a field takes a fixed value (`2026-12-01 00:00+02:00`, or a date alone,
  which becomes 00:00 for the start and 23:59 for the end) or a relative one
  (`day-6d`, `now`) — see `when.py`;
- the **left calendar sets the start** (00:00), the **right one the end**
  (23:59); each has its own ‹ › and a month and a year select;
- the **quick options** write a relative range (`Last 7 days` = `day-6d` to
  `now`), which moves with the clock;
- the **zone**: the days are this zone's. It opens on the viewer's zone; its
  list (`zone_list`, the browser's zone first) is in the page once, as the
  `<datalist id="ff-zones">` the dashboard carries. A relative range keeps a zone that is
  not the viewer's (`zone:` on the filter).

The picker stays open until the filter is applied (the row's ✓ or +).

No JavaScript: the popover is a `<details>`, and every control is an htmx GET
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
from datetime import date, datetime, timedelta
from pathlib import Path

import jinja2

from fireflyer import when

RANGE_ENDPOINT = "/filter/range"

_TEMPLATE = jinja2.Template(
    (Path(__file__).parent / "date_range.html").read_text(), autoescape=True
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


def preset_of(low: str, high: str) -> str:
    """The name of the quick option `low`–`high` is, or ""."""
    return next((name for name, a, b in PRESETS if (a, b) == (low, high)), "")


def _label(low: str, high: str, zone: str) -> str:
    """What the closed field shows: a quick option's name, else the dates in
    `zone` — `Dec 11 – Dec 17, 2026`, with times when they are not whole days."""
    name = preset_of(low, high)
    if name:
        return name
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


def zone_list() -> list[str]:
    """Every zone the picker offers, the browser's first, then the viewer's
    when it is another (a link's). The page holds it once (`#ff-zones`)."""
    first = list(dict.fromkeys([when.browser_zone(), when.zone()]))
    return first + [z for z in when.zones() if z not in first]


def render(low="", high="", zone="", left=None, right=None, anchor="", is_open=False,
           required=False, part="") -> str:
    """The picker. `low` / `high` are the field values ("" when unset), `zone`
    the picker's zone (else the viewer's). The calendars show `left` and
    `right` (first days of months); without them the left one opens on the
    start's month — else `anchor`, the latest day in the data, so a picker
    over last year's orders doesn't open on an empty today — and the right one
    on the end's month, else the month after. `part="body"`: the calendars
    and the quick options alone, for a field being typed in."""
    zone = zone if when.zone_info(zone) else when.zone()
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
        low=low,
        high=high,
        zone=zone,
        label=_label(low, high, zone),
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
    month arrow (`step`: `left:-1`, `right:1`), a month or year select, the
    zone select (`rezone`: the old zone), or a field typed in (`part=body`).
    `query` holds the picker's fields."""
    low, high = query.get("filter_from", "").strip(), query.get("filter_to", "").strip()
    zone = query.get("filter_zone", "") or when.zone()
    zone = zone if when.zone_info(zone) else when.zone()
    left = _month(query.get("left_year"), query.get("left_month"))
    right = _month(query.get("right_year"), query.get("right_month"))
    required = bool(query.get("required"))
    if query.get("part") == "body":
        return render(low, high, zone, left, right, is_open=True, required=required, part="body")
    if "rezone" in query:
        old = query.get("rezone") or zone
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
    return render(low, high, zone, left, right, is_open=True, required=required)
