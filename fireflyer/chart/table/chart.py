import hashlib
import json
import math
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode

import jinja2
import polars as pl

from fireflyer import calcs as calcs_mod
from fireflyer import filters as filters_mod
from fireflyer import period
from fireflyer.params import (
    BoolParam,
    DatasetParam,
    FilterListParam,
    IntParam,
    ListParam,
    TextParam,
)
from fireflyer.scan import scan_chart
from fireflyer.chart.table import tree as tree_mod

# Row cap: the first this many rows of the answer — after the filters, the
# grouping, the search and the sort (`_rows`), never before them, which would
# rank or search an arbitrary sample. With no sort a raw table's read stops
# once it has them; a sort reads every filtered row, in one top-k pass.
MAX_ROWS = 1000

# Header length past which we assume the two-line clamp in chart.css bites and
# attach a tooltip carrying the full name. A heuristic — real glyph widths aren't
# knowable server-side, and the header is uppercased and letter-spaced, so it
# runs wider than `--ff-header-max: 16ch` suggests. Erring low only costs a
# redundant card on a header that happened to fit.
HEADER_CLAMP_CHARS = 24


def _sort_order(tokens: list[str]) -> tuple[list[str], list[bool]]:
    """Parse `['-revenue', '+status', 'day']` into names and descending flags.

    A leading `-` sorts descending, `+` or no prefix ascending. Order is
    precedence: the first entry is the primary sort.
    """
    names, descending = [], []
    for token in tokens:
        text = str(token).strip()
        if not text:
            continue
        if text[0] in "+-":
            names.append(text[1:].strip())
            descending.append(text[0] == "-")
        else:
            names.append(text)
            descending.append(False)
    return names, descending

# Endpoint the chart's htmx controls call back into.
ENDPOINT = "/chart/table"

_DIR = Path(__file__).parent
_CSS = (_DIR / "chart.css").read_text()
_TEMPLATE = jinja2.Template(
    (_DIR / "chart.html").read_text(),
    autoescape=True,
)


def _format(value, is_num: bool) -> str:
    """Render a single cell.

    Numeric columns get thousands separators (1,234,567). Booleans look numeric
    to `isinstance(int)` but their column dtype is non-numeric, so `is_num`
    keeps them out of this branch. No value reads Unknown, and a dictionary's
    item its name (`filters.text_of`). A time reads to the minute, with no
    offset: the scan has put it in the viewer's zone, which the panel names;
    00:00 reads as the date alone.
    """
    if value is None:
        return filters_mod.UNKNOWN
    value = filters_mod.text_of(value)
    if is_num and isinstance(value, (int, float)):
        return f"{value:,}"
    if isinstance(value, list):                 # a list column (`to_list()`): its items
        return ", ".join(str(v) for v in value if v is not None)
    if isinstance(value, datetime):             # to the minute, in the viewer's zone
        return _moment(value)
    if isinstance(value, dict):                 # a period: its start – its end
        return period.text(value, lambda at: f"{at:%Y-%m-%d %H:%M}")
    return str(value)


def _moment(value: datetime) -> str:
    return f"{value:%Y-%m-%d}" if (value.hour, value.minute) == (0, 0) else f"{value:%Y-%m-%d %H:%M}"


# The id in a dictionary's key (`filters.KEY_SEP`): up to the next item of a
# list (`, `), or the end.
_KEY_ID = f"{filters_mod.KEY_SEP}[^{filters_mod.KEY_SEP},]*"


def _search(df, query: str, measures=()):
    """Case-insensitive substring match across all columns, stringified — a
    list column's items included. It finds what a cell shows: Unknown for a
    dimension with no value, a dictionary's item by its name (not its id)."""
    needle = query.casefold()
    schema = df.collect_schema()                  # a frame, or a lazy one
    # A period is not searched: its text is two times, which a filter finds.
    names = [c for c in schema.names() if not period.is_period(schema[c])]
    columns = [filters_mod.as_text(c, schema[c]).str.replace_all(_KEY_ID, "").fill_null(
        "" if c in measures else filters_mod.UNKNOWN) for c in names]
    haystack = pl.concat_str(columns, separator="\t").str.to_lowercase()
    return df.filter(haystack.str.contains(needle, literal=True))


# Compact paginator window — pages shown on either side of the current page.
# The usual shape: first/last always present, ± a small window around the
# current, ellipses for the gaps.
_PAGER_WINDOW = 2


def _page_links(current: int, total: int) -> list[int | None]:
    """Pages to render in the pagination strip.

    Returns ints for clickable pages and `None` for ellipsis positions, e.g.
    `[1, None, 8, 9, 10, 11, 12, None, 200]` for current=10, total=200. The
    first/last pages are always present; pages within `_PAGER_WINDOW` of the
    current page are shown; gaps wider than 1 collapse to a single `None`.
    """
    if total <= 1:
        return [1] if total == 1 else []
    around = set(
        range(max(1, current - _PAGER_WINDOW), min(total, current + _PAGER_WINDOW) + 1)
    )
    keep = sorted(around | {1, total})
    out: list[int | None] = []
    prev = 0
    for p in keep:
        if p - prev > 1:
            out.append(None)
        out.append(p)
        prev = p
    return out


def _filters_json(filters: list[filters_mod.Filter]) -> str:
    """Stable JSON for filters — used in chart_id hash and htmx URL params."""
    return json.dumps([f.as_dict() for f in filters], separators=(",", ":"))


@dataclass
class Table:
    dataset: str
    title: str
    columns: list = field(default_factory=list)
    measures: list = field(default_factory=list)
    sort: list = field(default_factory=list)
    search: bool = True
    pagination: int = 5
    filters: list = field(default_factory=list)
    # What the chart shows, in a sentence; read in the dashboard's filter panel.
    # The chart itself doesn't draw it.
    description: str = ""

    @property
    def takes_periods(self) -> bool:
        """A raw table shows a period as a cell (`scan.scan_chart`); a table
        with `measures` groups by its columns, which a period can't be."""
        return not self.measures

    # Name -> (uri, storage_options) resolver, injected by the dashboard/route.
    # None: `dataset` is a Parquet path/URI (standalone). Not a dataclass field.
    _resolve = None
    # CalcSet for this chart's dataset; set by the dashboard. Column calcs show
    # up as columns, and `measures` keys resolve against it.
    _calcs = None
    _texts = None   # column -> (name, description); set by the dashboard
    # Column -> its `Dictionary`; set by the dashboard. A tree column among
    # `columns` makes the table a tree (`tree.py`), so it reads the whole list.
    _dicts = None
    TREE = True

    # Every chart type ships an icon: it names the chart wherever the type is
    # shown (the filter panel's source column, the editor's type picker).
    ICON = (_DIR / "icon.svg").read_text().strip()

    # Editor modal schema — see fireflyer/params.py and the "chart params" skill.
    PARAMS = [
        DatasetParam("dataset", "Dataset"),
        TextParam("title", "Title"),
        TextParam("description", "Description"),
        ListParam("columns", "Columns", reads="columns", placeholder="all columns"),
        ListParam("measures", "Measures", reads="calcs", placeholder="none — show raw rows"),
        # Sort names the table's own output columns — read already, or measures.
        ListParam("sort", "Sort", reads="none", placeholder="unsorted",
                  options_from=("columns", "measures"), directions=True),
        BoolParam("search", "Search box"),
        IntParam("pagination", "Rows per page", minimum=0),
        FilterListParam("filters", "Filters"),
    ]

    def __post_init__(self) -> None:
        self.filters = filters_mod.normalize(self.filters)
        self.columns = [str(c) for c in (self.columns or [])]
        self.measures = [str(m) for m in (self.measures or [])]
        self.sort = [str(s) for s in (self.sort or [])]

    def _row_tokens(self, df: pl.DataFrame, dims: list[str], emitter: str) -> list[str]:
        """One crossfilter token per row, naming **every dimension in that row**.

        A row is a combination of its dimension values, so the whole combination
        is what a click means — one token with a part per column, toggling as a
        unit (same shape the bar uses for its two-dimension segments).

        The values come from Polars' own string cast, not Python's `str()`:
        `filters.predicates` compares `pl.col(c).cast(pl.String)` against the
        token text. A date is the exception: it takes a range, of its minute
        (`filters.value_part`), so its token carries the instant itself.

        A null is the Unknown value, and the token selects it (`filters.NULL`).
        """
        # A list column can't be one value of a token: a click means "this
        # row's values", and a list is many. The row is named by the rest.
        dims = [d for d in dims if not isinstance(df.schema[d], pl.List)]
        if not emitter or not dims:
            return [""] * df.height
        text = df.select([
            pl.col(d) if df.schema[d].is_temporal() or period.is_period(df.schema[d])
            else pl.col(d).cast(pl.String, strict=False) for d in dims
        ])
        tokens = []
        for values in text.iter_rows():
            parts = [
                filters_mod.value_part(dim, value)
                for dim, value in zip(dims, values)
            ]
            tokens.append(f"{emitter}|{'|'.join(parts)}")
        return tokens

    def _cells(self, names, columns, measures, dims, row) -> list[dict]:
        """One rendered cell per column, with a hover card on the measure ones.

        The card is the same one the other charts show for an item: what the
        item *is* (here the row's dimension values), the calc's name with its
        **exact** value, then the description. A measure cell is formatted by the
        calc's `format` token, so `1.9k $` is exactly the case the exact line
        exists for (see SKILL.md, "Tooltips").

        Dimension cells get none: their text is the full, unformatted value
        already, so a card would only repeat what's on screen — and a table can
        render a thousand rows, where a card per cell is real page weight.
        """
        by_name = dict(zip(names, row))
        # The row's identity, e.g. "paid · 2026-06-01". Empty when the table has
        # no grouping columns, since a grand total isn't "about" any one thing.
        head = " · ".join(_format(by_name[d], False) for d in dims)
        cells = []
        for name, col, value in zip(names, columns, row):
            if name not in measures:
                # A column calc with a `format` (`0.0<s>`) reads as its calc says.
                formatted = (self._calcs is not None and name in self._calcs and self._calcs.get(name).format
                             and isinstance(value, (int, float)) and not isinstance(value, bool))
                text = self._calcs.fmt(name, value) if formatted else _format(value, col["is_num"])
                cells.append({"text": text, "is_num": col["is_num"],
                              "is_unknown": value is None,
                              # A dictionary's item: its id, in the cell's title.
                              "id": filters_mod.id_of(value) if isinstance(value, str) else ""})
                continue
            cells.append({
                "text": self._calcs.fmt(name, value),
                "is_num": True,
                "tip": {
                    "head": head,
                    "name": self._calcs.label(name),
                    "exact": calcs_mod.exact_value(value) if value is not None else "",
                    "desc": col["desc"],
                },
            })
        return cells

    def _describe(self, column: str, measures: list[str] = ()) -> str:
        """The description behind a header, or "": a measure's calc's; a
        column's from the dataset's mapping or a column calc over it
        (`calcs.column_text`)."""
        if column in measures:
            return "" if self._calcs is None else self._calcs.get(column).description
        return calcs_mod.column_text(self._texts, self._calcs, column)[1]

    def _header(self, column: str, measures: list[str]) -> str:
        """What a viewer reads at the top of a column.

        A measure shows its calc's `name`; a dimension its name: the mapping's
        `name:`, or a column calc's `name`, which relabels the column without
        renaming anything the YAML refers to; else the key.
        """
        if column in measures:
            return column if self._calcs is None else self._calcs.label(column)
        return calcs_mod.column_text(self._texts, self._calcs, column)[0]

    def _rows(self, query: str = "") -> pl.DataFrame:
        """The table's rows as a viewer reads them, in this order: the
        filters, the grouping (with `measures`), the search, the sort — and
        only then the first `MAX_ROWS`. A limit before the sort would rank an
        arbitrary thousand groups, and one before a filter or the search
        would hide the rows they find. All on the lazy frame: a sort and a
        limit together are one top-k pass, and with no sort the limit stops
        the read once it has its rows."""
        lf = scan_chart(self)
        lf = self._aggregate(lf) if self.measures else self._raw(lf)
        if query:
            lf = _search(lf, query, self.measures)
        names, descending = _sort_order(self.sort)
        # Sort by the keys the frame actually has. An unknown name is skipped
        # rather than raised on, matching how filters treat an absent column.
        have = lf.collect_schema()
        keep = [(n, d) for n, d in zip(names, descending) if n in have]
        if keep:
            # Unknown (no value) last, in either direction.
            lf = lf.sort([n for n, _ in keep], descending=[d for _, d in keep], nulls_last=True)
        return lf.head(MAX_ROWS).collect()

    def _raw(self, lf: pl.LazyFrame) -> pl.LazyFrame:
        """Row-by-row, no aggregation: the chart's filters (on any column, so
        before the columns are picked), then the columns shown."""
        preds = filters_mod.predicates(self.filters, lf.collect_schema())
        if preds:
            lf = lf.filter(*preds)
        have = lf.collect_schema()
        if self.columns:
            lf = lf.select([c for c in self.columns if c in have])
        else:                                     # every column, but a period's hidden part
            lf = lf.select(period.shown(have.names()))
        # A tree column's list is never shown: a row shows its own unit.
        have = lf.collect_schema()
        trees = [c for c, d in (self._dicts or {}).items() if d.tree and c in have]
        return lf.with_columns(pl.col(c).list.first() for c in trees) if trees else lf

    def _aggregate(self, lf: pl.LazyFrame) -> pl.LazyFrame:
        """Group by `columns` and compute one output column per measure —
        every group, which the sort ranks before any limit.

        Filters apply *before* aggregating: a total over rows a filter would
        drop would be wrong. Each measure is computed by the shared calc
        engine (so a derived ratio and its own per-calc filters behave exactly
        as they do on the other charts), all in one pass."""
        if self._calcs is None:
            raise calcs_mod.CalcError(
                "table `measures` are calc keys, so they need a dashboard's "
                "`calcs:` block — a standalone table can only show raw rows"
            )
        schema = lf.collect_schema()
        preds = filters_mod.predicates(self.filters, schema)
        if preds:
            lf = lf.filter(*preds)

        return self._measures(lf, [c for c in self.columns if c in schema]).lazy()

    def _measures(self, lf: pl.LazyFrame, dims: list[str]) -> pl.DataFrame:
        """`dims`, then one column per measure, a row for each group — every
        measure in one pass (`CalcSet.aggregate_many`), so each has every
        group."""
        frame = self._calcs.aggregate_many(lf, dims, list(self.measures))
        return frame.select([*dims, *self.measures])

    def to_html(
        self,
        page: int = 1,
        query: str = "",
        *,
        theme: str | None = None,
        refresh: dict | None = None,
        crossfilter: dict | None = None,
        tree: str = "",
        page_size_field: bool = False,
    ) -> str:
        """Render the table. `tree` is what a tree table has open (`tree.py`):
        the state its + / − and page controls post back. `page_size_field`
        (the table is in full screen) puts a number field beside the pager:
        the viewer's rows a page."""
        tree_column = self._tree_column() if self.measures else None
        if tree_column:
            view = self._tree_view(tree_column, page, tree, refresh, crossfilter)
        else:
            view = self._flat_view(page, query, crossfilter)
        return _TEMPLATE.render(
            css=_CSS,
            title=self.title,
            chart_id=self._chart_id(),
            endpoint=ENDPOINT,
            base_params=self._base_params(),
            search=self.search and not tree_column,
            query=query,
            pagination=self.pagination,
            per_page=self.pagination if page_size_field and refresh else None,
            refresh=refresh,
            crossfilter=crossfilter,
            has_selection=any(r.get("is_active") for r in view["rows"]),
            ff_theme=theme if theme in ("dark", "light") else "",
            page_links=_page_links(view["page"], view["total_pages"]),
            **view,
        )

    def _flat_view(self, page: int, query: str, crossfilter: dict | None) -> dict:
        """The rows of a table with no tree: one page of them."""
        df, page, total_pages = self._page(self._rows(query), page)
        measures = [m for m in self.measures if m in df.columns]
        columns = self._columns(df.columns, df.schema, measures)
        dims = [c for c in df.columns if c not in measures]
        emitter = (crossfilter or {}).get("emitter", "")
        selected = (crossfilter or {}).get("selected", set())
        tokens = self._row_tokens(df, dims, emitter)
        rows = [
            {
                "cells": self._cells(df.columns, columns, measures, dims, values),
                "token": token,
                "is_active": bool(token) and token in selected,
            }
            for values, token in zip(df.iter_rows(), tokens)
        ]
        return {"rows": rows, "columns": columns, "page": page, "total_pages": total_pages}

    def _page(self, df: pl.DataFrame, page: int) -> tuple[pl.DataFrame, int, int]:
        """Page `page` of `df` (from 1), the page it really is, and how many."""
        if self.pagination <= 0:
            return df, 1, 1
        total_pages = max(1, math.ceil(df.height / self.pagination))
        page = max(1, min(page, total_pages))
        return df.slice((page - 1) * self.pagination, self.pagination), page, total_pages

    def _columns(self, names: list[str], dtypes, measures: list[str]) -> list[dict]:
        """A header for each of `names` (`dtypes`: name -> its dtype).

        is_numeric drives right-alignment and thousands-separator formatting.
        A measure column shows the calc's `name` as its header and is formatted
        by the calc's own `format` token, so the table reads the same as a
        number KPI on that calc. `desc` is the calc's description, shown as a
        header tooltip — a header is a label, and this is where you find out
        what it stands for (same role the description plays on the other
        charts' tooltips)."""
        columns = []
        for name in names:
            header = self._header(name, measures)
            desc = self._describe(name, measures)
            columns.append({
                "header": header,
                "is_num": True if name in measures else dtypes[name].is_numeric(),
                "desc": desc,
                # A card either explains the column or restores a name the
                # two-line clamp cut off. `desc` alone drives the underline —
                # an ellipsis already announces itself.
                "tip": bool(desc) or len(header) > HEADER_CLAMP_CHARS,
            })
        return columns

    # --- the tree (`tree.py`) -------------------------------------------------

    def _tree_column(self) -> str | None:
        """The tree column among `columns`, if there is one — one at most."""
        trees = [c for c in self.columns if c in (self._dicts or {}) and self._dicts[c].tree]
        if len(trees) > 1:
            raise calcs_mod.CalcError(f"a table can have one tree column, not {len(trees)}: {', '.join(trees)}")
        return trees[0] if trees else None

    def _order(self, df: pl.DataFrame) -> pl.DataFrame:
        """`df` in the table's `sort:` order — by the first column when it
        names none of `df`'s, so the rows don't move between renders."""
        names, descending = _sort_order(self.sort)
        keep = [(n, d) for n, d in zip(names, descending) if n in df.columns] or [(df.columns[0], False)]
        return df.sort([n for n, _ in keep], descending=[d for _, d in keep], nulls_last=True)

    def _tree_view(self, tree: str, page: int, state_text: str, refresh, crossfilter) -> dict:
        """The rows of a tree table: for each group of the columns before the
        tree column, its All row, and the units open under it."""
        lf = scan_chart(self)
        schema = lf.collect_schema()
        preds = filters_mod.predicates(self.filters, schema)
        if preds:
            lf = lf.filter(*preds)
        dims = [c for c in self.columns if c in schema]
        at = dims.index(tree)
        prefix, suffix = dims[:at], dims[at + 1:]
        state = tree_mod.State.read(state_text, set() if prefix else {tree_mod.key((), ())})
        if prefix:
            groups, page, total_pages = self._page(self._order(self._measures(lf, prefix)), page)
            groups = groups.select(prefix)
        else:
            groups, page, total_pages = pl.DataFrame(), 1, 1
        names = [*dims, *self.measures]
        columns = self._columns(names, {**schema, tree: pl.String}, self.measures)
        view = tree_mod.View(self, tree, prefix, suffix, names, columns, state, page, refresh, crossfilter)
        # The groups of the columns before the tree, as shown and as a click
        # carries them; with none, the one group of every row.
        texts = groups.select(pl.all().cast(pl.String, strict=False)).rows() if prefix else [()]
        rows = []
        for shown, text in zip(groups.rows() if prefix else [()], texts):
            rows += view.group(lf, shown, text)
        return {"rows": rows, "columns": columns, "page": page, "total_pages": total_pages}

    def _repr_html_(self) -> str:
        return self.to_html()

    def __str__(self) -> str:
        return self.to_html()

    def _chart_id(self) -> str:
        # Stable per chart identity so multiple tables on one page don't collide
        # and so snapshot tests stay deterministic. Filters join the key only
        # when present so existing filter-free snapshots keep their hashes.
        parts = [self.dataset, self.title, str(self.search), str(self.pagination)]
        # Appended only when set, so existing filter/measure-free snapshots keep
        # their hashes.
        for extra in (self.columns, self.measures, self.sort):
            if extra:
                parts.append(",".join(extra))
        if self.filters:
            parts.append(_filters_json(self.filters))
        digest = hashlib.sha1("|".join(parts).encode()).hexdigest()[:10]
        return f"fireflyer-table-{digest}"

    def _base_params(self) -> str:
        # Identifying params replayed on every htmx call; q and page get appended.
        params = {
            "dataset": self.dataset,
            "title": self.title,
            "search": int(self.search),
            "pagination": self.pagination,
        }
        for name, value in (
            ("columns", self.columns), ("measures", self.measures), ("sort", self.sort)
        ):
            if value:
                params[name] = ",".join(value)
        if self.filters:
            params["filters"] = _filters_json(self.filters)
        return urlencode(params)
