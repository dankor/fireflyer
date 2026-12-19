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

import polars as pl


class NoAccess(Exception):
    """The reader may not see this dataset — a resolver says so, and a
    dashboard shows a lock in place of the chart."""


def scan(dataset: str, resolve=None, calcs=None) -> pl.LazyFrame:
    """A resolver may hand back a third item: the rows the reader may see, as
    filters (a role's, in portal mode). They're applied here, first, so every
    read — a chart, a filter's value list, a column's type — sees only those
    rows. One on a column the data lacks can't be applied, so nothing is read."""
    resolved = resolve(dataset) if resolve else (dataset, None)
    uri, storage_options = resolved[:2]
    lf = pl.scan_parquet(uri, storage_options=storage_options)
    if len(resolved) > 2:
        lf = narrow(lf, resolved[2])
    if calcs is not None:
        lf = calcs.attach(lf)
    return in_zone(lf)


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


def narrow(lf: pl.LazyFrame, rows: list[dict]) -> pl.LazyFrame:
    from fireflyer import filters as filters_mod

    wanted = filters_mod.normalize(rows)
    schema = lf.collect_schema()
    if any(f.column not in schema for f in wanted):
        raise NoAccess("a permission names a column the data lacks")
    preds = filters_mod.predicates(wanted, schema)
    return lf.filter(*preds) if preds else lf


def scan_chart(chart) -> pl.LazyFrame:
    """`chart`'s dataset, cut to the columns its params say it reads. A
    declared name the dataset lacks is left for the chart's own message."""
    from fireflyer.params import columns_read

    lf = scan(chart.dataset, chart._resolve, chart._calcs)
    # A column of a dictionary's ids (set by the dashboard): the chart reads
    # their names, and an id with no item as null (`dictionaries.py`).
    dicts = getattr(chart, "_dicts", None) or {}
    if dicts:
        from fireflyer.dictionaries import with_names

        lf = with_names(lf, dicts)
    values = {p.name: getattr(chart, p.name, None) for p in chart.PARAMS}
    used = columns_read(chart.PARAMS, values, chart._calcs)
    if used is not None:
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
