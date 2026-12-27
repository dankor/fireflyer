"""A period: a column with a start and an end — a stay, a contract, a sprint.

`to_period(<start>, <end>)` names two date-and-time columns, its **parts**. A
period is a Polars `Struct` whose two fields are named after its parts, in
that order, so the frame's schema carries what it is made of. Parquet has no
period type, and a filter on a Struct's fields can't use the row groups'
statistics, so the data stays in the two parts:

- the build writes the period into `data.parquet` as a **marker**: the Struct
  with no values, which costs nothing (`marker`);
- each scan builds it again from its parts (`rebuild`), after the dates are in
  the viewer's zone;
- a filter on it (`between`, which means "overlaps" here) is a test on the
  parts (`overlap`).

A part marked `service: true` is in `data.parquet` under a hidden name,
`.check_in` (`hidden`): a dot can't start a column's name, so it is never
another column, and nothing people pick lists it (`shown`).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import polars as pl

KIND = "period"
# A hidden part's name starts with it.
HIDDEN = "."
_MINUTE = timedelta(minutes=1)
# How a period reads: its start, the separator, its end — `…` when it has none.
SEPARATOR, OPEN = " – ", "…"


def parts(dtype) -> tuple[str, str] | None:
    """`(start, end)`, the names of a period's parts, when `dtype` is a
    period's; else None."""
    if not isinstance(dtype, pl.Struct) or len(dtype.fields) != 2:
        return None
    if not all(isinstance(f.dtype, pl.Datetime) for f in dtype.fields):
        return None
    return dtype.fields[0].name, dtype.fields[1].name


def is_period(dtype) -> bool:
    return parts(dtype) is not None


def hidden(name: str) -> str:
    """The name a service part has in `data.parquet`."""
    return HIDDEN + name


def is_hidden(name: str) -> bool:
    return name.startswith(HIDDEN)


def shown(names) -> list[str]:
    """`names` without the hidden parts: what people may pick."""
    return [n for n in names if not is_hidden(n)]


def build(start: pl.Series, end: pl.Series, start_name: str, end_name: str) -> pl.Series:
    """The period of two built parts, with the fields named as the parts are
    in the frame it goes in."""
    return pl.DataFrame({start_name: start, end_name: end}).select(
        pl.struct(start_name, end_name)).to_series()


def marker(name: str, dtype, height: int) -> pl.Series:
    """`height` rows of the period `dtype` with no values: what
    `data.parquet` keeps in the period's place."""
    return pl.Series(name, [None] * height, dtype=dtype)


def rebuild(lf: pl.LazyFrame) -> pl.LazyFrame:
    """`lf` with each period built again from its parts — the marker of the
    Parquet, or a column calc built before the dates went into the viewer's
    zone. A period whose parts the frame lacks stays as it is."""
    schema = lf.collect_schema()
    changed = []
    for name, dtype in schema.items():
        found = parts(dtype)
        if found and all(p in schema for p in found):
            changed.append(pl.struct(*found).alias(name))
    return lf.with_columns(changed) if changed else lf


def overlap(column: str, found: tuple[str, str], low: datetime, high: datetime, schema) -> pl.Expr:
    """Rows whose period overlaps `low`..`high`, both ends in, to the minute:
    `start <= high and end >= low`. An empty part is open: no start is from
    always, no end is still open. A row that ends before it starts matches
    nothing. A part the frame has is read as a column, so Polars reads only
    the row groups that can match; else it is read from the period."""
    start, end = (pl.col(p) if p in schema else pl.col(column).struct.field(p) for p in found)
    zone = _zone(schema, column, found)
    low = literal(low.replace(second=0, microsecond=0), zone)
    after_high = literal(high.replace(second=0, microsecond=0) + _MINUTE, zone)
    starts = (start < after_high) | start.is_null()
    ends = (end >= low) | end.is_null()
    ordered = (start <= end) | start.is_null() | end.is_null()
    return starts & ends & ordered


def _zone(schema, column: str, found: tuple[str, str]) -> str | None:
    """The zone the parts are shown in (the start's)."""
    dtype = schema[found[0]] if found[0] in schema else schema[column].fields[0].dtype
    return dtype.time_zone


def literal(at: datetime | None, zone: str | None) -> pl.Expr:
    """`at` as a literal in the parts' zone: a comparison across zones is an
    error in Polars. A part with no zone is read as UTC, as the scan does.
    None is a null of that type (`calcs.py`'s `filter_value()` with no
    filter)."""
    if at is None:
        return pl.lit(None, dtype=pl.Datetime("us", zone))
    naive = at.astimezone(timezone.utc).replace(tzinfo=None) if at.tzinfo else at
    utc = pl.lit(naive, dtype=pl.Datetime("us")).dt.replace_time_zone("UTC")
    return utc.dt.convert_time_zone(zone) if zone else utc.dt.replace_time_zone(None)


def as_text(column: str) -> pl.Expr:
    """A period as a person reads it: `2026-06-08 14:00 – 2026-06-11 11:00`,
    an empty part `…`."""
    def end(i: int) -> pl.Expr:
        return pl.col(column).struct[i].dt.strftime("%Y-%m-%d %H:%M").fill_null(OPEN)
    return pl.concat_str([end(0), pl.lit(SEPARATOR), end(1)]).alias(column)


def text(value: dict | None, moment) -> str:
    """A period's value (a row's dict) as a table cell shows it: each end as
    `moment` writes it, an empty one `…`."""
    start, end = ends(value)
    return SEPARATOR.join(OPEN if v is None else moment(v) for v in (start, end))


def ends(value: dict | None) -> tuple:
    """A period's value (a row's dict) as `(start, end)`."""
    if not value:
        return None, None
    start, end = list(value.values())[:2]
    return start, end
