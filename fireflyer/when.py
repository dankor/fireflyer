"""Time for filters: the viewer's zone, the clock, fixed and relative values.

**One type.** Every date and time is an instant, kept in UTC
(`scan.py` reads a Date as 00:00 UTC), and shown in the **viewer's zone**:
the editor page sends the browser's (`X-FF-Zone`, the URL's `z`), and the app
sets it for the request (`viewing`). No zone — `to_html()`, a test — is UTC.

**A fixed value** in a filter has a date, a time and an offset, always:
`2026-12-01 00:00+02:00`. So it is one instant for every viewer. Seconds are
not written: a filter works to the minute.

**A relative value** is an anchor and steps: `day-6d`, `month-1m`, `now-30min`.

    anchor  now | day | week | month | year | monday … sunday
    step    ±N y | m | w | d | h | min

- `now` is this minute; `day` today's 00:00; `week` this Monday's; `month` the
  1st; `year` January 1st; a weekday the last such day, on or before today.
- `y m w d` are **calendar steps** in the zone: `day-1d` is yesterday's 00:00,
  also on a day of 23 hours. `h min` are **exact**: `now-24h` is 24 hours ago.
  The calendar steps go first, then the exact ones, whatever their order.
- A local time that does not exist (03:30 when the clocks go 03:00 → 04:00)
  moves forward by the gap; one that is there twice takes the earlier
  (RFC 5545, `java.time`).

A relative value is resolved in the filter's own `zone:` when it has one, else
in the viewer's.
"""

from __future__ import annotations

import re
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

UTC = "UTC"
# The zone and the clock of this request. The clock is None but in tests.
_ZONE: ContextVar[str] = ContextVar("ff_zone", default=UTC)
_NOW: ContextVar[datetime | None] = ContextVar("ff_now", default=None)
# The browser's own zone, which the date picker lists first: the viewer's zone
# can be another one, from a link.
_BROWSER: ContextVar[str] = ContextVar("ff_browser_zone", default=UTC)

_ANCHORS = ("now", "day", "week", "month", "year")
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_UNITS = ("min", "y", "m", "w", "d", "h")         # `min` first: it starts with `m`
_STEP = r"[+-]\d+(?:min|[ymwdh])"
RELATIVE_PATTERN = rf"^\s*({'|'.join(_ANCHORS + WEEKDAYS)})((?:{_STEP})*)\s*$"
_RELATIVE_RE = re.compile(RELATIVE_PATTERN)
_STEP_RE = re.compile(r"([+-]\d+)(min|[ymwdh])")
_FIXED_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2})(Z|[+-]\d{2}:?\d{2})$")
# What a fixed value looks like before it is checked: a date first.
_DATE_START_RE = re.compile(r"^\d{4}-\d{2}-\d{2}")

FIXED_FORM = "2026-12-01 00:00+02:00"


# --- the zone and the clock ------------------------------------------------------


@lru_cache(maxsize=None)
def zone_info(name: str) -> ZoneInfo | None:
    """The zone `name` (IANA: `Europe/Kyiv`), or None when there is none."""
    if not name or "/" not in name and name != UTC:
        return None
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return None


@lru_cache(maxsize=1)
def zones() -> list[str]:
    """Every zone a person picks from: the `Area/City` names, sorted, and UTC.
    The old aliases (`US/Eastern`, `Etc/GMT+2`) are left out."""
    areas = ("Africa/", "America/", "Antarctica/", "Asia/", "Atlantic/", "Australia/",
             "Europe/", "Indian/", "Pacific/")
    return [UTC] + sorted(z for z in available_timezones() if z.startswith(areas))


def zone() -> str:
    """The viewer's zone for this request."""
    return _ZONE.get()


def browser_zone() -> str:
    """The zone of the viewer's browser."""
    return _BROWSER.get()


def now() -> datetime:
    """This minute, in UTC."""
    moment = _NOW.get() or datetime.now(timezone.utc)
    return moment.astimezone(timezone.utc).replace(second=0, microsecond=0)


def set_zone(name: str, browser: str = ""):
    """Use `name` as the viewer's zone for the rest of this request, and
    `browser` (else `name`) as the browser's — a zone that does not exist is
    UTC. Returns what `reset` takes."""
    name = name if zone_info(name) else UTC
    browser = browser if zone_info(browser) else name
    return _ZONE.set(name), _BROWSER.set(browser)


def reset(tokens) -> None:
    zone_token, browser_token = tokens
    _BROWSER.reset(browser_token)
    _ZONE.reset(zone_token)


@contextmanager
def viewing(name: str = UTC, at: datetime | None = None):
    """Code in the block sees the zone `name` and, if given, the clock stopped
    at `at` — how a test gets a "now" that does not move."""
    tokens = set_zone(name)
    now_token = _NOW.set(at)
    try:
        yield
    finally:
        _NOW.reset(now_token)
        reset(tokens)


def localize(wall: datetime, name: str) -> datetime:
    """The wall-clock time `wall` (no zone) in the zone `name`, as an instant.
    A time the clocks skip moves forward by the gap; one they pass twice
    takes the earlier. Both are what `fold=0` means (PEP 495): the offset
    from before the change, so 03:30 in a gap of an hour is 04:30."""
    tz = zone_info(name) or timezone.utc
    # Through UTC: a skipped time reads as the one after the gap.
    return wall.replace(tzinfo=tz, fold=0).astimezone(timezone.utc).astimezone(tz)


# --- fixed and relative values ---------------------------------------------------


def is_relative(value) -> bool:
    return isinstance(value, str) and bool(_RELATIVE_RE.match(value.strip()))


def is_fixed(value) -> bool:
    return isinstance(value, str) and bool(_FIXED_RE.match(value.strip()))


def looks_like_date(value) -> bool:
    """True for text that starts as a date does: it must then be a whole fixed
    value (`check`)."""
    return isinstance(value, str) and bool(_DATE_START_RE.match(value.strip()))


def check(value) -> str | None:
    """Why `value` can't be a bound of a date range, or None when it can (or
    when it is no date at all: a number, a word)."""
    # A YAML date or time (`2026-05-01` unquoted) arrives as one: as text.
    value = str(value)
    if is_relative(value) or is_fixed(value) or not looks_like_date(value):
        return None
    return f"a date in a filter needs a time and an offset: {FIXED_FORM}, not {value}"


def parse_fixed(value: str) -> datetime:
    day, clock, offset = _FIXED_RE.match(value.strip()).groups()
    if offset == "Z":
        offset = "+00:00"
    elif ":" not in offset:
        offset = offset[:3] + ":" + offset[3:]
    return datetime.fromisoformat(f"{day}T{clock}{offset}")


def _anchor(name: str, wall_now: datetime) -> datetime:
    today = wall_now.replace(hour=0, minute=0)
    if name == "now":
        return wall_now
    if name == "day":
        return today
    if name == "week":
        return today - timedelta(days=today.weekday())
    if name == "month":
        return today.replace(day=1)
    if name == "year":
        return today.replace(month=1, day=1)
    back = (today.weekday() - WEEKDAYS.index(name)) % 7
    return today - timedelta(days=back)


def _add_months(wall: datetime, months: int) -> datetime:
    index = wall.year * 12 + wall.month - 1 + months
    year, month = divmod(index, 12)
    month += 1
    last = (date(year + month // 12, month % 12 + 1, 1) - timedelta(days=1)).day
    return wall.replace(year=year, month=month, day=min(wall.day, last))


def resolve(value, zone_name: str = "", at: datetime | None = None) -> datetime | None:
    """The instant a fixed or relative `value` names, or None for anything
    else. A relative one counts in `zone_name`, else the viewer's zone, from
    `at` (else now) — code that runs in another thread, where this request's
    clock is not set, passes the one it read."""
    value = str(value).strip()
    if is_fixed(value):
        return parse_fixed(value)
    match = _RELATIVE_RE.match(value)
    if not match:
        return None
    name = zone_name if zone_info(zone_name) else zone()
    tz = zone_info(name) or timezone.utc
    moment = (at or now()).astimezone(timezone.utc).replace(second=0, microsecond=0)
    wall = _anchor(match.group(1), moment.astimezone(tz).replace(tzinfo=None))
    exact = timedelta()
    for amount, unit in _STEP_RE.findall(match.group(2)):
        n = int(amount)
        if unit == "y":
            wall = _add_months(wall, 12 * n)
        elif unit == "m":
            wall = _add_months(wall, n)
        elif unit == "w":
            wall += timedelta(weeks=n)
        elif unit == "d":
            wall += timedelta(days=n)
        elif unit == "h":
            exact += timedelta(hours=n)
        else:
            exact += timedelta(minutes=n)
    return localize(wall, name).astimezone(timezone.utc) + exact


def text(moment: datetime, zone_name: str = "") -> str:
    """`moment` as a fixed value, in `zone_name` (else the viewer's zone):
    `2026-12-01 00:00+02:00`."""
    tz = zone_info(zone_name or zone()) or timezone.utc
    local = moment.astimezone(tz)
    offset = local.strftime("%z")
    return f"{local:%Y-%m-%d %H:%M}{offset[:3]}:{offset[3:]}"


def micros(moment: datetime) -> int:
    """`moment` as microseconds since 1970 (UTC), as Polars' `dt.epoch("us")`."""
    return int((moment - datetime(1970, 1, 1, tzinfo=timezone.utc)) / timedelta(microseconds=1))
