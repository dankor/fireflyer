"""How a chart reads its data — a lazy Parquet scan.

`dataset` is a dataset *name* in the dashboard/portal flow; a `resolve` callable
(set by the dashboard or a chart route) maps it to the stored Parquet's
`(uri, storage_options)`. Without a resolver, `dataset` is taken as a Parquet
path/URI directly (standalone use and tests). Scanning is lazy so Polars can
push projection + predicates down and read only the columns/row-groups a chart
needs — never the whole file.

`calcs` (the dataset's `CalcSet`, set on the chart by the dashboard) adds its
**column calcs** to the frame here, so a chart sees them as ordinary columns.
A column of a dictionary's ids (`chart._dicts`, set by the dashboard) is read
as the names, so a chart sees an ordinary text column there too — and a tree
column as the list of the units of its first level.

A chart reads through `scan_chart`, never `scan` itself: it hands the chart only
the columns its params declare (`params.columns_read`), so using one it didn't
declare fails at once — and the dataset page's per-column Dashboards can trust the
declarations. (tests/test_chart_columns.py holds every chart to it.)

**Time.** Every date and time a chart reads is an instant in the viewer's zone
(`when.zone()`): a Date is 00:00 UTC, a Datetime with no zone is UTC (both how
Parquet built before 0.38.0 holds them), and each is then shown in the zone —
so a bar buckets by the viewer's days, and a table shows their times.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar

import polars as pl

from fireflyer import filters as filters_mod
from fireflyer import period


# The Parquet files opened in this render (`one_render`), by uri and options.
_opened: ContextVar[dict | None] = ContextVar("opened", default=None)


@contextmanager
def one_render():
    """Inside it (also as a decorator), `scan` opens each Parquet file once.
    A new scan reads the file's schema again — on S3 a request, some 40 ms —
    while the scans made from one open file share it. Only for one render: a
    build writes a new file under the same name."""
    token = _opened.set({})
    try:
        yield
    finally:
        _opened.reset(token)


def _parquet(uri, storage_options) -> pl.LazyFrame:
    opened = _opened.get()
    if opened is None:
        return pl.scan_parquet(uri, storage_options=storage_options)
    key = (str(uri), repr(sorted((storage_options or {}).items())))
    if key not in opened:
        opened[key] = pl.scan_parquet(uri, storage_options=storage_options)
    return opened[key]


class NoAccess(Exception):
    """The reader may not see this dataset — a resolver says so, and a
    dashboard shows a lock in place of the chart. Its text says what access
    is missing ("no access to the dictionary common:zones"): the lock shows
    it."""


def scan(dataset: str, resolve=None, calcs=None) -> pl.LazyFrame:
    """A resolver may hand back a third item: the rows the reader may see, as
    filters (a role's, in portal mode). They're applied here, first, so every
    read — a chart, a filter's value list, a column's type — sees only those
    rows. One on a column the data lacks can't be applied, so nothing is read."""
    resolved = resolve(dataset) if resolve else (dataset, None)
    uri, storage_options = resolved[:2]
    lf = _parquet(uri, storage_options)
    if len(resolved) > 2:
        lf = narrow(lf, resolved[2])
    # A period is built from its parts once they are in the viewer's zone —
    # before the column calcs, which may read it (`stay[0]`), and again after
    # them, for theirs.
    lf = period.rebuild(in_zone(lf))
    if calcs is None:
        return lf
    return period.rebuild(in_zone(calcs.attach(lf)))


def in_zone(lf: pl.LazyFrame, zone: str = "") -> pl.LazyFrame:
    """`lf` with each date and time column as an instant shown in `zone`
    (else the viewer's)."""
    from fireflyer import when

    zone = zone or when.zone()
    changed = []
    for name, dtype in lf.collect_schema().items():
        column = pl.col(name)
        if dtype == pl.Date:
            column = column.cast(pl.Datetime("us")).dt.replace_time_zone(when.UTC)
        elif isinstance(dtype, pl.Datetime) and dtype.time_zone is None:
            column = column.dt.replace_time_zone(when.UTC)
        elif not isinstance(dtype, pl.Datetime) or dtype.time_zone == zone:
            continue
        changed.append(column.dt.convert_time_zone(zone).alias(name))
    return lf.with_columns(changed) if changed else lf


def missing_column_text(column: str) -> str:
    """Why a role with a filter on a column the data lacks sees a lock: the
    filter would be skipped, and the role would see every row."""
    return f"a permission filters on the column {column}, which the dataset does not have"


def narrow(lf: pl.LazyFrame, rows: list[dict]) -> pl.LazyFrame:
    from fireflyer import filters as filters_mod

    wanted = filters_mod.normalize(rows)
    schema = lf.collect_schema()
    missing = [f.column for f in wanted if f.column not in schema]
    if missing:
        raise NoAccess(missing_column_text(missing[0]))
    preds = filters_mod.predicates(wanted, schema)
    return lf.filter(*preds) if preds else lf


class ColumnError(ValueError):
    """A chart names a column its dataset does not have."""


def _missing_message(name: str, dataset, have) -> str:
    base, dot, level = name.partition(".")
    if dot and base in have:
        return f"{base!r} has no dictionary, so {name!r} is not one of its levels"
    return f"the dataset {dataset!r} has no column {name!r}"


def _dimensions(chart, values: dict) -> list[str]:
    """The columns `chart` groups by or shows: its params that read one
    column, or a list of them."""
    names = []
    for p in chart.PARAMS:
        value = values.get(p.name)
        if p.reads == "column" and value:
            names.append(str(value))
        elif p.reads == "columns" and value:
            names += [str(v) for v in value]
    return names


def scan_chart(chart) -> pl.LazyFrame:
    """`chart`'s dataset, cut to the columns its params say it reads. A
    column it groups by or shows that the dataset lacks — a level of a
    column with no dictionary too — is an error (`ColumnError`), not left
    out."""
    from fireflyer.params import columns_read

    # The rows a reader may see (a role's, from the resolver), and the
    # chart's own filters, are what its calcs' `filter_value()` reads.
    resolved = chart._resolve(chart.dataset) if chart._resolve else (chart.dataset, None)
    if chart._calcs is not None:
        rows = filters_mod.normalize(list(resolved[2])) if len(resolved) > 2 else []
        chart._calcs = chart._calcs.seen_with(rows + list(getattr(chart, "filters", ())))
    lf = scan(chart.dataset, lambda _: resolved, chart._calcs)
    values = {p.name: getattr(chart, p.name, None) for p in chart.PARAMS}
    # A column of a dictionary's ids (set by the dashboard): the chart reads
    # their names, and an id with no item as null (`dictionaries.py`). A
    # level it groups by (`product.group_name`) is a column of its own, read
    # from the ids first.
    dicts = getattr(chart, "_dicts", None) or {}
    levels = [name for name in _dimensions(chart, values) if "." in name]
    if dicts:
        from fireflyer.dictionaries import with_levels, with_names

        lf = with_names(with_levels(lf, dicts, levels), dicts)
    have = lf.collect_schema()
    missing = [name for name in _dimensions(chart, values) if name not in have]
    if missing:
        raise ColumnError(_missing_message(missing[0], chart.dataset, have))
    # A period is one chart's axis, slice or group only where the chart takes
    # one: a raw table's column. A chart that groups can't put a row in one
    # group by it.
    if not getattr(chart, "takes_periods", False):
        grouped = [name for name in _dimensions(chart, values) if period.is_period(have.get(name))]
        if grouped:
            raise ColumnError(f"{grouped[0]!r} is a period: a {type(chart).__name__.lower()} can't group by it")
    used = columns_read(chart.PARAMS, values, chart._calcs)
    if used is not None:
        # A period is read from its parts, its filters too.
        used = used | set(levels) | {p for name in used for p in (period.parts(have.get(name)) or ())}
        kept = [c for c in lf.collect_schema().names() if c in used]
        # A chart that reads no column — a bare count — still needs the rows: a
        # frame of no columns has none. One column keeps them, the cheapest kept.
        lf = lf.select(kept) if kept else lf.select(pl.first())
    # A tree column a chart groups by (an `x`, a `column`): the chart reads
    # each row as the units of its first level, a list it groups by item by
    # item (`calcs.aggregate`). Only there: a filter elsewhere, a calc's own
    # among them, asks the whole list. The table draws the tree itself, so it
    # reads the whole list (`TREE`).
    groups_by = {getattr(chart, p.name, None) for p in chart.PARAMS if p.reads == "column"}
    trees = [c for c, d in dicts.items() if d.tree and c in groups_by and c in lf.collect_schema()]
    if trees and not getattr(chart, "TREE", False):
        from fireflyer.dictionaries import first_level

        for column in trees:
            lf = first_level(lf, column, getattr(chart, "filters", ()))
    return lf
