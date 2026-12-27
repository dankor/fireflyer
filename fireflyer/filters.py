"""Filter primitives shared by every chart.

A filter is a small declarative shape: `{column, op, values}` where `op` is
`in`, `ni` (not-in) or `between`. Filters AND together; an empty list passes
every row. The same shape powers the Python `filters=...` argument, the YAML
`filters:` block, and dashboard crossfilters — see architecture.md, "Filters".

`between` takes exactly two values, and **both ends are in**: a price from 10
to 20 takes 20; June 1 00:00 to June 30 23:59 takes all of June 30. On a date
column it works **to the minute** (a row's seconds are cut), and its bounds are
instants: a fixed value with a time and an offset (`2026-06-01 00:00+02:00`),
or a relative one (`day-6d`, `now`) — see `when.py`. A filter's optional
`zone` is where its relative values count; without one, the viewer's zone.

A value `null` (None) matches a row with no value: `in [a, null]` keeps the
rows that are `a` or empty, `ni [null]` the rows that have one. A chart shows
the group of rows with no value as one item, **Unknown** (`label_of`) — on a
column of a dictionary's ids, an id the dictionary doesn't have is one of them
(see `dictionaries.py`). In a form or a click token, where everything is text,
null travels as `NULL` (`key_of`).

A chart reads a dictionary's item as its **key**: the name, `KEY_SEP`, the id
(`Sales\ue0007`), so two items with one name are two groups. `label_of` shows
the name only, and `id_of` gives the id for a tooltip.

On a **list** column (text read by `to_list()`) `in` means the list **contains**
one of the values, `ni` that it contains none of them — an empty list contains
none, and so does a missing one; `between` means nothing there. A `null` value
there selects a list that is empty, or has an item with no value.
"""

import base64
import json
import zlib
from dataclasses import dataclass
from datetime import datetime
from collections.abc import Mapping
from typing import Any, Iterable

import polars as pl

from fireflyer import period, when

OPS = ("in", "ni", "between")
OP_WORDS = {"in": "=", "ni": "≠", "between": "between"}
# How a null value travels where everything is text: a form's checkbox, a click
# token. `normalize` and the token reader turn it back into None.
NULL = "\u2205"
# Between the name and the id of a dictionary's item, in the key a chart
# reads (`dictionaries.py`): no name or id holds it (`dictionaries.check`). A
# private-use character, not a control one: a click carries the key in JSON
# (`hx-vals`), which refuses control characters.
KEY_SEP = "\ue000"
# What a chart shows for the group of rows with no value.
UNKNOWN = "Unknown"
# `between` is a range, so it needs exactly a low and a high bound.
_BETWEEN_ARITY = 2


def key_of(value) -> str:
    """A chart's group, as its click token and its key carry it: null as
    `NULL`, so a click on the Unknown group selects the rows with no value;
    an instant as its minute in the viewer's zone (`2026-06-01 03:00+03:00`),
    which a click takes as a range of that minute (`value_part`)."""
    if value is None:
        return NULL
    if isinstance(value, datetime):
        return when.text(value)
    return str(value)


def label_of(key: str) -> tuple[str, bool]:
    """`(text, is_unknown)` a chart shows for the group `key` — a
    dictionary's item by its name only; an instant as its day, with its time
    when that is not 00:00."""
    if key == NULL:
        return UNKNOWN, True
    text = str(key)
    if when.is_fixed(text):
        return (text[:10] if text[11:16] == "00:00" else text[:16]), False
    return text.partition(KEY_SEP)[0], False


def id_of(key) -> str:
    """The id of a dictionary's item in the group `key`, for a tooltip; ""
    for any other value."""
    return "" if key is None else str(key).partition(KEY_SEP)[2]


def text_of(value):
    """`value` as a person reads it: a dictionary's item by its name — a
    list of them too. Any other value as it is."""
    if isinstance(value, str):
        return value.partition(KEY_SEP)[0]
    if isinstance(value, list):
        return [text_of(v) for v in value]
    return value


class FilterError(ValueError):
    """Raised when a filter declaration is malformed."""


@dataclass(frozen=True)
class Filter:
    column: str
    op: str
    values: tuple[Any, ...]
    # Where a relative value counts (`Europe/Kyiv`); "" = the viewer's zone.
    zone: str = ""

    def as_dict(self) -> dict:
        out = {"column": self.column, "op": self.op, "values": list(self.values)}
        if self.zone:
            out["zone"] = self.zone
        return out

    @property
    def is_dates(self) -> bool:
        """A range of instants: both bounds fixed or relative values."""
        return self.op == "between" and all(
            when.is_fixed(v) or when.is_relative(v) for v in map(str, self.values))

    @property
    def shown_zone(self) -> str:
        """The zone a date range shows in: its own, else the viewer's."""
        return self.zone or when.zone()

    @property
    def is_relative(self) -> bool:
        """A date range that moves with the clock: a bound is relative."""
        return self.is_dates and any(when.is_relative(str(v)) for v in self.values)

    @property
    def written_text(self) -> str:
        """A date range as written: a relative bound as it is (`day-6d`), a
        fixed one in `shown_zone`, to the minute."""
        return " – ".join(
            str(v) if when.is_relative(str(v)) else when.text(when.resolve(str(v)), self.shown_zone)[:16]
            for v in self.values)

    @property
    def values_text(self) -> str:
        """The values as the filter panel shows them. A date range reads in
        `shown_zone`, as days when it runs from 00:00 to 23:59
        (`2026-12-12 – 2026-12-18`), else with its times."""
        if self.op != "between":
            return ", ".join(NULL if v is None else str(v) for v in self.values)
        if not self.is_dates:
            return "–".join(str(v) for v in self.values)
        zone = self.shown_zone
        low, high = (when.text(when.resolve(v, self.zone), zone) for v in self.values)
        whole = low[11:16] == "00:00" and high[11:16] == "23:59"
        low, high = (low[:10], high[:10]) if whole else (low[:16], high[:16])
        return low if low == high else f"{low} – {high}"


def normalize(raw) -> list[Filter]:
    """Validate `[{column, op, values}, ...]` and return Filter objects."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise FilterError(f"filters must be a list, got {type(raw).__name__}")
    out = []
    for i, f in enumerate(raw):
        if isinstance(f, Filter):
            out.append(f)
            continue
        if not isinstance(f, dict):
            raise FilterError(f"filter #{i}: must be a mapping")
        missing = [k for k in ("column", "op", "values") if k not in f]
        if missing:
            raise FilterError(f"filter #{i}: missing key(s) {missing}")
        column, op, values = f["column"], f["op"], f["values"]
        if not isinstance(column, str) or not column:
            raise FilterError(f"filter #{i}: column must be a non-empty string")
        if op not in OPS:
            raise FilterError(
                f"filter #{i}: op must be one of {list(OPS)}, got {op!r}"
            )
        if not isinstance(values, (list, tuple)) or not values:
            raise FilterError(f"filter #{i}: values must be a non-empty list")
        if op == "between" and len(values) != _BETWEEN_ARITY:
            raise FilterError(
                f"filter #{i}: `between` takes exactly two values "
                f"(low, high), got {len(values)}"
            )
        values = tuple(None if v == NULL else v for v in values)
        if op == "between":
            for v in values:
                problem = when.check(v)
                if problem:
                    raise FilterError(f"filter #{i} on {column!r}: {problem}")
        zone = f.get("zone") or ""
        if zone and when.zone_info(zone) is None:
            raise FilterError(f"filter #{i} on {column!r}: no time zone {zone!r} (write one such as Europe/Kyiv)")
        out.append(Filter(column=column, op=op, values=values, zone=zone))
    return out


def apply(df: pl.DataFrame, filters: Iterable[Filter]) -> pl.DataFrame:
    """AND-apply each filter to `df`. Filters on absent columns are skipped.

    Skipping (rather than erroring) is required for crossfilters: a click in
    one chart emits a filter that other charts may not be able to apply if
    their dataset lacks that column. The architecture spec calls this out.
    """
    preds = predicates(filters, df.schema)
    return df.filter(*preds) if preds else df


def predicates(filters: Iterable[Filter], columns: Iterable[str]) -> list[pl.Expr]:
    """Polars filter expressions for the filters whose column exists in
    `columns` — the lazy-scan counterpart to `apply`, so charts can push
    predicates down into `scan_parquet`. Absent-column filters are skipped
    (crossfilter contract). Passing an empty list to `.filter(*[])` is a no-op.

    `columns` is the frame's schema (names alone do, but then a list column
    can't be told apart): a filter on a list column tests what it contains.
    """
    have = set(columns)
    dtypes = columns if isinstance(columns, Mapping) else {}
    exprs: list[pl.Expr] = []
    for f in filters:
        if f.column not in have:
            continue
        found = period.parts(dtypes.get(f.column))
        if found:
            exprs.append(_overlap(f, found, dtypes))
            continue
        targets = [_text(v) for v in f.values if v is not None]
        if isinstance(dtypes.get(f.column), pl.List):
            exprs.append(_contains(f, targets))
            continue
        # Stringify both sides — crossfilter values arrive as strings (URL form
        # data); declared filters can be any literal in YAML/Python.
        col = pl.col(f.column).cast(pl.String, strict=False)
        if f.op == "between":
            exprs.append(_between(f, col, dtypes.get(f.column)))
            continue
        dtype = dtypes.get(f.column)
        if dtype is not None and dtype.is_temporal():
            raise FilterError(f"filter on {f.column!r}: a date takes a range (between), not {OP_WORDS[f.op]}")
        hit = col.is_in(targets)
        if None in f.values:                       # null: a row with no value
            hit = hit.fill_null(False) | pl.col(f.column).is_null()
        exprs.append(hit if f.op == "in" else ~hit)
    return exprs


def _overlap(f: Filter, found: tuple[str, str], schema) -> pl.Expr:
    """A period (`period.py`): `between` keeps a row whose period overlaps the
    filter's dates. It takes nothing else, as a date takes nothing else."""
    if f.op != "between":
        raise FilterError(f"filter on {f.column!r}: a period takes a range (between), not {OP_WORDS[f.op]}")
    low, high = (when.resolve(v, f.zone) for v in f.values)
    if low is None or high is None:
        raise FilterError(f"filter on {f.column!r}: a period takes two dates, not {list(f.values)}")
    return period.overlap(f.column, found, low, high, schema)


def _text(value) -> str:
    """A filter value as the column's text cast reads it: a YAML `true` is
    Polars' `true`, not Python's `True`."""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _contains(f: Filter, targets: list[str]) -> pl.Expr:
    """A list column: `in` keeps a row whose list holds any of `targets`, `ni`
    one whose list holds none — an empty list, and a missing one (a list from
    a file rather than `to_list()`, which makes none), hold none. One
    vectorised pass over the items (`is_in` inside `list.eval`), which stays
    flat as the values grow — testing each value with `list.contains` was
    10–20x slower at thirty of them."""
    if f.op == "between":
        raise FilterError(f"filter on {f.column!r}: a list column takes = or ≠, not a range")
    items = pl.element().cast(pl.String, strict=False)
    hit = pl.col(f.column).list.eval(items.is_in(targets)).list.any().fill_null(False)
    if None in f.values:
        # Unknown: a row that lists nothing, or an item with no value — an id
        # a tree column's dictionary doesn't have (`dictionaries.with_names`).
        empty = pl.col(f.column).list.len().fill_null(0) == 0
        hit = hit | empty | pl.col(f.column).list.eval(pl.element().is_null()).list.any().fill_null(False)
    return hit if f.op == "in" else ~hit


def as_text(column: str, dtype=None) -> pl.Expr:
    """`column` as text, as a person reads it: a list's items joined by `, `
    (a list won't cast to text), a period its start and end, anything else
    Polars' own string cast."""
    if period.is_period(dtype):
        return period.as_text(column)
    if isinstance(dtype, pl.List):
        return pl.col(column).list.eval(pl.element().cast(pl.String, strict=False)).list.join(", ")
    return pl.col(column).cast(pl.String, strict=False)


def _between(f: Filter, as_text: pl.Expr, dtype=None) -> pl.Expr:
    """`low <= v <= high`: both ends in.

    A date column compares **instants, to the minute**: the row's time cut to
    its minute, against the bounds as `when.resolve` gives them — so the zone
    the column is shown in does not matter. Dates kept as text compare as
    UTC wall times. Numbers compare as numbers. Any other text compares as
    text (`"10" < "9"` there, so numbers opt out)."""
    low, high = (str(v) for v in f.values)
    if dtype is not None and dtype.is_temporal() and f.is_dates:
        lo, hi = (when.micros(when.resolve(v, f.zone)) for v in (low, high))
        column = pl.col(f.column)
        if dtype == pl.Date:
            column = column.cast(pl.Datetime("us"))
        minute = 60_000_000
        at = column.dt.epoch("us") // minute * minute
        return (at >= lo) & (at <= hi)
    if f.is_dates:
        # Dates kept as text (no `str2dt()`): read as UTC wall times to the
        # minute, `2026-06-01` as its 00:00, against the bounds in UTC.
        lo, hi = (when.text(when.resolve(v, f.zone), when.UTC)[:16] for v in (low, high))
        cut = as_text.str.replace("T", " ").str.slice(0, 16)
        at = pl.when(cut.str.len_chars() == 10).then(cut + " 00:00").otherwise(cut)
        return (at >= lo) & (at <= hi)
    if _is_number(low) and _is_number(high):
        as_number = pl.col(f.column).cast(pl.Float64, strict=False)
        return (as_number >= float(low)) & (as_number <= float(high))
    return (as_text >= low) & (as_text <= high)


def _is_number(value: str) -> bool:
    try:
        float(value)
    except ValueError:
        return False
    return True


def merged(found: Iterable[Filter], column: str) -> tuple[str, tuple] | None:
    """The filters on `column` as one — what `filter_value()` and
    `filter_operator()` read (`calcs.py`): `(op, values)`, or None when no
    filter names the column. All of them narrow the rows, so:

    - ranges meet: the latest start, the earliest end — instants for a date
      range (`when.resolve`), else the values as text, compared as numbers
      when they are numbers. A range comes before a value list;
    - value lists: `in` the values that each `in` names and no `ni` names;
      with no `in`, `ni` the values that any `ni` names.

    A dictionary's key (`KEY_SEP`) gives its id, as the YAML writes it."""
    mine = [f for f in found if f.column == column]
    if not mine:
        return None
    ranges = [f for f in mine if f.op == "between"]
    if ranges:
        return "between", _meeting(ranges)
    lists = [tuple(_plain(v) for v in f.values) for f in mine if f.op == "in"]
    out = list(dict.fromkeys(_plain(v) for f in mine if f.op == "ni" for v in f.values))
    if not lists:
        return "ni", tuple(out)
    kept = [v for v in lists[0] if all(v in other for other in lists[1:]) and v not in out]
    return "in", tuple(dict.fromkeys(kept))


def _meeting(ranges: list[Filter]) -> tuple:
    """Where the ranges meet: `(latest start, earliest end)`."""
    if all(f.is_dates for f in ranges):
        bounds = [tuple(when.resolve(str(v), f.zone) for v in f.values) for f in ranges]
    else:
        bounds = [tuple(str(v) for v in f.values) for f in ranges]
    numbers = all(_is_number(v) for b in bounds for v in b if isinstance(v, str))
    order = float if numbers and isinstance(bounds[0][0], str) else None
    return max((b[0] for b in bounds), key=order), min((b[1] for b in bounds), key=order)


def _plain(value):
    """A filter's value as the YAML writes it: a dictionary's key as its id,
    any other value as text (null stays null)."""
    if value is None:
        return None
    text = _text(value)
    return text.partition(KEY_SEP)[2] if KEY_SEP in text else text


# --- Crossfilter URL tokens ----------------------------------------------------
#
# A crossfilter travels between client and server as a flat list of strings:
#
#     token := emitter "|" part ("|" part)*
#     part  := column "=" value              # an `in` filter
#            | column "~" low "~" high       # a half-open `between` filter
#
# The emitter is the dashboard id of the chart that produced the click — needed
# so the source chart can be exempted from its own crossfilter at render time.
#
# **One token is one selection.** A click that means "this bucket *and* this
# series" (a bar segment) carries both parts, so it toggles as a unit: clicking
# the same segment again clears both halves, never half of one. Parts of
# different tokens still group by column into a single `in` filter, so separate
# clicks accumulate as before.
#
# A part is an `in` filter when it contains `=`, since the `between` parts we
# generate are dates and never do. That order matters: a *value* may contain
# `~` (`status=a~b`), so `=` has to be tested first.
#
# **Global quick filters** ride the same channel under the reserved emitter `*`,
# which no chart id can be. Their part is the whole filter as JSON instead:
# they are typed, not clicked, so they need `ni` and arbitrary value text that
# the click syntax can't carry. A global filter is never exempted from any
# chart (no chart is its emitter), and it is never merged into another
# source's `in` filter — it ANDs with them, as a filter you typed should.

_IN_SEP = "="
_RANGE_SEP = "~"
GLOBAL = "*"


def _parts(token: str, emitter_filter=None) -> list[tuple[str, str, tuple, str]]:
    """`(column, op, values, zone)` for each part of a token, or [] when the token is
    malformed or its emitter is filtered out. `emitter_filter(emitter)` returns
    True to keep."""
    if "|" not in token:
        return []
    emitter, _, rest = token.partition("|")
    if emitter_filter is not None and not emitter_filter(emitter):
        return []
    if emitter == GLOBAL:
        return _global_parts(rest)
    out = []
    for part in rest.split("|"):
        if _IN_SEP in part:
            column, _, value = part.partition(_IN_SEP)
            if column:
                out.append((column, "in", (None if value == NULL else value,), ""))
        elif _RANGE_SEP in part:
            column, _, bounds = part.partition(_RANGE_SEP)
            low, sep, high = bounds.partition(_RANGE_SEP)
            # A bucket of a link from before dates had a time and an offset
            # is dropped, as a cut link is.
            if column and sep and not (when.check(low) or when.check(high)):
                out.append((column, "between", (low, high), ""))
    return out


def _global_parts(payload: str) -> list[tuple[str, str, tuple, str]]:
    """The one filter a global token carries, or [] when it doesn't parse — a
    hand-edited URL must not take the dashboard down."""
    try:
        (f,) = normalize([json.loads(payload)])
    except (ValueError, FilterError):
        return []
    return [(f.column, f.op, f.values, f.zone)]


def _collect(tokens: Iterable[str], emitter_filter) -> list[Filter]:
    """Parts → Filters. Clicked `in` parts on one column merge into a single
    multi-value filter (so separate clicks accumulate); `between` parts stay
    separate, since two ranges are an OR the model can't express and shouldn't
    silently fake. Global filters stay separate too (see the token notes)."""
    merged: dict[str, list[str]] = {}
    separate: list[Filter] = []
    for token in tokens:
        is_global = token.partition("|")[0] == GLOBAL
        for column, op, values, zone in _parts(token, emitter_filter):
            if op == "in" and not is_global:
                merged.setdefault(column, []).extend(values)
            else:
                separate.append(Filter(column=column, op=op, values=values, zone=zone))
    return [
        Filter(column=c, op="in", values=tuple(vs)) for c, vs in merged.items()
    ] + separate


def decode_tokens(tokens: Iterable[str], exclude_emitter: str | None = None) -> list[Filter]:
    """Tokens → Filter list. Drops tokens emitted by `exclude_emitter`."""
    return _collect(tokens, lambda e: e != exclude_emitter)


def global_token(column: str, op: str, values, zone: str = "") -> str:
    """The token for a global quick filter typed into a filter panel — or a
    dashboard's default (`Dashboard.default_tokens`)."""
    payload = {"column": column, "op": op, "values": [NULL if v is None else str(v) for v in values]}
    if zone:
        payload["zone"] = zone
    return GLOBAL + "|" + json.dumps(payload, separators=(",", ":"))


def global_filters(tokens: Iterable[str]) -> list[tuple[str, Filter]]:
    """`(token, filter)` for each global quick filter. The token comes along
    because removing one means toggling exactly that token off."""
    out = []
    for token in tokens:
        if token.partition("|")[0] == GLOBAL:
            out += [(token, Filter(c, op, vs, z)) for c, op, vs, z in _parts(token)]
    return out


def by_emitter(tokens: Iterable[str]) -> list[tuple[str, Filter]]:
    """`(emitter, filter)` pairs — who set each filter, not just what it says.

    `decode_tokens` throws the emitter away, which is right for *applying* a
    filter (the chart doesn't care where it came from) and wrong for showing
    one: a viewer looking at a narrowed chart needs to know which chart to click
    to undo it. Grouped per emitter first, so one chart's repeated clicks on a
    column still merge into a single multi-value filter.
    """
    groups: dict[str, list[str]] = {}
    for token in tokens:
        groups.setdefault(token.partition("|")[0], []).append(token)
    return [
        (emitter, f)
        for emitter, group in groups.items()
        for f in _collect(group, lambda _: True)
    ]


def tokens_behind(tokens: Iterable[str], emitter: str, f: Filter) -> list[str]:
    """The tokens that make up `f` as `by_emitter` reported it — what removing
    that filter has to drop. Clicked `in` values on a column merge across
    clicks, so that is every token of `emitter` with an `in` part on the
    column; anything else (a range, a global filter) is one exact part. A
    multi-part token goes whole: it is one selection, the same unit a second
    click on it would clear."""
    def builds(column, op, values, zone):
        if column != f.column or op != f.op:
            return False
        merged = op == "in" and emitter != GLOBAL
        return merged or values == f.values

    return [
        t for t in tokens
        if t.partition("|")[0] == emitter and any(builds(*p) for p in _parts(t))
    ]


def emitted_by(tokens: Iterable[str], emitter: str) -> list[Filter]:
    """Filters tagged with `emitter` — used to surface a chart's own selection
    as a "this chart is filtering others" indicator (red state in the UI)."""
    return _collect(tokens, lambda e: e == emitter)


def active_values_for(
    tokens: Iterable[str], emitter: str, column: str
) -> set[str]:
    """Values currently selected by `emitter` on `column` — drives visual state.
    A `between` part reports its low bound, which is the bucket a bar segment
    was clicked on, so the segment lights up again on re-render."""
    out: set[str] = set()
    for token in tokens:
        for col, _, values, _ in _parts(token, lambda e: e == emitter):
            if col == column:
                out.add(values[0])
    return out


def tokens_for(tokens: Iterable[str], emitter: str) -> set[str]:
    """The raw tokens this chart emitted. A chart highlights its own selection by
    matching whole tokens, not values: a multi-part token means "this bucket AND
    this series", so comparing values alone would light every bucket of that
    series."""
    return {t for t in tokens if t.partition("|")[0] == emitter and "|" in t}


def toggle_token(tokens: list[str], token: str) -> list[str]:
    """Add `token` if absent, remove if present. Click-to-toggle semantics — and
    because a token holds a whole selection, a multi-part one toggles as a unit."""
    if token in tokens:
        return [t for t in tokens if t != token]
    return [*tokens, token]


def range_part(column: str, low, high) -> str:
    """A `between` token part. Kept here so charts don't hand-build token
    syntax."""
    return f"{column}{_RANGE_SEP}{low}{_RANGE_SEP}{high}"


def value_part(column: str, value) -> str:
    """An `in` token part. A null value travels as `NULL`. An instant — a
    date column takes `between` only — is the range of its minute. A period
    (a row's dict) is its own start and end: the rows that overlap it. An
    empty end is the other end, so a period still open is the moment it
    started; one with neither is now."""
    if isinstance(value, dict):
        start, end = period.ends(value)
        low, high = start or end, end or start
        return range_part(column, key_of(low) if low else "now", key_of(high) if high else "now")
    key = key_of(value)
    if when.is_fixed(key):
        return range_part(column, key, key)
    return f"{column}{_IN_SEP}{key}"


def map_values(token: str, change) -> str:
    """`token` with the value of each of its `in` parts as `change(column,
    value)` gives it (null as None) — how a dictionary's name in a click
    becomes its id. A global token and a range part stay as they are."""
    emitter, sep, rest = token.partition("|")
    if not sep or emitter == GLOBAL:
        return token
    parts = []
    for part in rest.split("|"):
        column, is_in, value = part.partition(_IN_SEP)
        if is_in and column:
            part = value_part(column, change(column, None if value == NULL else value))
        parts.append(part)
    return f"{emitter}|{'|'.join(parts)}"


# --- URL state -------------------------------------------------------------------
#
# Every token in play — crossfilter clicks and global filters alike — rides in the
# page URL as one `f` query parameter, so a reload or a shared link reopens the
# same view. A global filter's JSON quoted into a URL grows fast, and browsers and
# proxies cut long URLs off, so the list is always compressed: JSON → zlib →
# base64url. One format, reversible, no length threshold to get wrong.


# The `f` of a link whose viewer removed every filter of a dashboard that has
# defaults: no `f` at all would open with the defaults again.
NO_FILTERS = "-"


def encode_state(tokens: Iterable[str]) -> str:
    """The `f` parameter for `tokens`; "" when there are none."""
    tokens = list(tokens)
    if not tokens:
        return ""
    packed = zlib.compress(json.dumps(tokens, separators=(",", ":")).encode(), 9)
    return base64.urlsafe_b64encode(packed).decode().rstrip("=")


def decode_state(text: str) -> list[str]:
    """Tokens from an `f` parameter. Anything that doesn't decode is an empty
    state — a truncated or hand-edited link opens the dashboard unfiltered
    rather than not at all."""
    if not text:
        return []
    try:
        packed = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
        tokens = json.loads(zlib.decompress(packed))
    except (ValueError, zlib.error):
        return []
    if not isinstance(tokens, list):
        return []
    return [t for t in tokens if isinstance(t, str)]
