"""A heat map: a grid of cells, the values of `y` down, the values of `x`
across, each cell coloured by a calc's value for that pair.

The grid is HTML (a CSS grid of cells), not one SVG: its row and column names
stay in view while it scrolls (`position: sticky`), each cell carries its own
tooltip card at a real CSS box, and a cell's value shows only when the cell is
wide enough for it (a container query). See `spec.md`.
"""

from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path

import jinja2
import polars as pl

from fireflyer import calcs as calcs_mod
from fireflyer import filters as filters_mod
from fireflyer import when
from fireflyer.chart import icons
from fireflyer.chart.bar.chart import GRAINS, grain_options, label_expr, pick_grain
from fireflyer.chart.pie.chart import overlaps
from fireflyer.params import (
    CalcParam,
    ColumnParam,
    DatasetParam,
    FilterListParam,
    IntParam,
    ListParam,
    TextParam,
)
from fireflyer.scan import scan_chart

_DIR = Path(__file__).parent
_CSS = (_DIR / "chart.css").read_text()
_TEMPLATE = jinja2.Template((_DIR / "chart.html").read_text(), autoescape=True)

# The colour of a cell: this share of the accent, mixed into the card's own
# colour — the lowest value a faint tint (not the card, which is "no data"),
# the highest the full accent.
LOW_SHARE, HIGH_SHARE = 12, 100
# Past this share of the ramp a cell is dark enough (light theme) or bright
# enough (dark theme) for the light text: the middle of the ramp.
STRONG_AT = 0.55
# A cell's value shows when the cell is at least this wide for each character
# of it, plus its padding (the container query in `chart.html`).
CHAR_W, CELL_PAD = 7, 8
# A column is at least as wide as its name, written flat over it (a date's
# day too), from the smallest cell up to this; a longer name ends in "…".
COL_MIN, COL_MAX = 36, 140
def _column_width(labels: list[dict]) -> int:
    """The smallest width of a column, in px: its widest name, flat."""
    widest = max((len(c["text"]) for c in labels), default=0)
    return min(max(widest * CHAR_W + CELL_PAD, COL_MIN), COL_MAX)


# Working column names — prefixed so they can't meet a dataset's own.
_X, _Y = "__x__", "__y__"
_X_START, _Y_START = "__x_start__", "__y_start__"
# A bucket's last minute is in its range: the next one starts a minute later.
_MINUTE = timedelta(minutes=1)


@dataclass
class Axis:
    """One axis as drawn: its keys in order (`filters.NULL` for Unknown), what
    each reads, its click part, and how many keys `limit` left out."""

    column: str
    keys: list[str]
    labels: list[dict]
    hidden: int


def _order(totals: pl.DataFrame, column: str, calc_key: str, sort: list[str], by_total: bool,
           temporal: bool) -> pl.DataFrame:
    """`totals` (one row a key: `key`, `total`, `start`) in the axis's order.
    A date axis in time order. Else the first `sort` key about this axis: its
    column (by name) or the calc (by total); `-` descends. No key: by total,
    the biggest first, when `by_total`, else by name. Unknown is last."""
    unknown = (pl.col("key") == filters_mod.NULL).alias("unknown")
    totals = totals.with_columns(unknown)
    if temporal:
        return totals.sort(["unknown", "start"], nulls_last=True)
    rule = next((s for s in sort if s.lstrip("+-") in (column, calc_key)), None)
    if rule is None:
        name, descending = ("total", True) if by_total else ("key", False)
    else:
        name = "total" if rule.lstrip("+-") == calc_key else "key"
        descending = rule.startswith("-")
    return totals.sort(["unknown", name, "key"], descending=[False, descending, False], nulls_last=True)


def _axis(cells: pl.DataFrame, key: str, start: str, column: str, grain, calc_key: str, sort: list[str],
          by_total: bool, limit: int, emitter: str) -> Axis:
    """One axis from the cells: its keys ordered and cut to `limit` — the
    biggest by total for a category, the latest for a date — with what each
    label reads and its click part (a date bucket's is a range)."""
    totals = cells.group_by(key).agg(
        pl.col(calcs_mod.VALUE).sum().alias("total"), pl.col(start).first().alias("start"),
    ).rename({key: "key"})
    hidden = max(0, totals.height - limit)
    if hidden:
        keep = (totals.sort("start", descending=True, nulls_last=True) if grain
                else totals.sort("total", descending=True, nulls_last=True)).head(limit)
        totals = totals.filter(pl.col("key").is_in(keep["key"].to_list()))
    totals = _order(totals, column, calc_key, sort, by_total, grain is not None)
    # A bucket's end is one grain on from its start: Polars does the calendar.
    totals = totals.with_columns(
        (pl.col("start").dt.offset_by(grain[1]) if grain else pl.lit(None)).alias("end"))
    labels = []
    for k, begin, end in totals.select("key", "start", "end").iter_rows():
        text, unknown = filters_mod.label_of(k)
        if grain and begin is not None:
            part = filters_mod.range_part(column, when.text(begin), when.text(end - _MINUTE))
        else:
            part = filters_mod.value_part(column, None if k == filters_mod.NULL else k)
        labels.append({"key": k, "text": text, "is_unknown": unknown, "id": filters_mod.id_of(k),
                       "part": part, "token": f"{emitter}|{part}" if emitter else ""})
    return Axis(column, totals["key"].to_list(), labels, hidden)


@dataclass
class Heat:
    dataset: str
    title: str
    y: str            # the rows
    x: str            # the columns
    # A calc key resolved against the dashboard's `calcs:` block, or — for
    # standalone use — an inline calc definition dict (None means row count).
    calc: object = None
    # One list, as the table's: a key is an axis's column (by name) or the
    # calc (by total), `-` descending; each axis takes the first about it.
    sort: list = field(default_factory=list)
    # The most rows, and the most columns, drawn.
    limit: int = 100
    filters: list = field(default_factory=list)
    # What the chart shows, in a sentence; read in the dashboard's filter panel.
    description: str = ""

    _resolve = None   # name -> (uri, storage_options); not a dataclass field
    _calcs = None     # CalcSet for this chart's dataset; set by the dashboard
    _texts = None     # column -> (name, description); set by the dashboard

    ICON = (_DIR / "icon.svg").read_text().strip()

    PARAMS = [
        DatasetParam("dataset", "Dataset"),
        TextParam("title", "Title"),
        TextParam("description", "Description"),
        ColumnParam("y", "Rows", levels=True),
        ColumnParam("x", "Columns", levels=True),
        CalcParam("calc", "Calc"),
        ListParam("sort", "Sort", reads="none", placeholder="rows by total, columns by name",
                  directions=True),
        IntParam("limit", "Most rows and columns", minimum=1),
        FilterListParam("filters", "Filters"),
    ]

    def __post_init__(self) -> None:
        self.filters = filters_mod.normalize(self.filters)
        self.sort = [str(s) for s in (self.sort or [])]
        if not self.x or not self.y:
            raise ValueError("a heat map needs both `x` (its columns) and `y` (its rows)")
        if self.x == self.y:
            raise ValueError(f"a heat map's `x` and `y` are two columns, not {self.x!r} twice")
        self.limit = int(self.limit)
        if self.limit < 1:
            raise ValueError("`limit` is at least 1")

    def _resolve_calc(self):
        """(CalcSet, key). Inline dict / None builds a one-off set; a string
        key resolves against the dashboard-supplied set."""
        if isinstance(self.calc, dict):
            return calcs_mod.single(self.calc)
        if self.calc in (None, ""):
            return calcs_mod.single(None)
        if self._calcs is None:
            raise ValueError(f"calc {self.calc!r} needs a dashboard `calcs:` block")
        return self._calcs, self.calc

    def to_html(self, *, crossfilter: dict | None = None, grain: str = "", refresh: dict | None = None,
                theme: str | None = None) -> str:
        """Render the chart. `crossfilter` (inside a dashboard) makes the cells
        and the names clickable; `grain` is the time grain a viewer picked for a
        date on `x` (empty: automatic); `refresh` is where the grain picker
        posts. `theme` forces a palette."""
        ctx = crossfilter or {}
        emitter = ctx.get("emitter") or ""
        lf = scan_chart(self)
        schema = lf.collect_schema()
        preds = filters_mod.predicates(self.filters, schema)
        if preds:
            lf = lf.filter(*preds)

        # A date axis buckets as the bar's, to a grain that keeps its buckets
        # within `limit`; the viewer picks another on `x` only.
        grains = {}
        for column, pickable in ((self.x, True), (self.y, False)):
            chosen = pick_grain(lf, column, schema.get(column), most=self.limit)
            if chosen and pickable and grain:
                chosen = next((g for g in GRAINS if g[0] == grain), chosen)
            if chosen:
                lf = lf.with_columns(pl.col(column).dt.truncate(chosen[1]))
            grains[column] = chosen

        calcs, key = self._resolve_calc()
        calc = calcs.get(key)
        calc_name = "" if key == "_" else calc.name
        cells = calcs.aggregate(lf, [self.y, self.x], key).select(
            label_expr(self.y, grains[self.y]).alias(_Y),
            label_expr(self.x, grains[self.x]).alias(_X),
            pl.col(self.y).alias(_Y_START) if grains[self.y] else pl.lit(None).alias(_Y_START),
            pl.col(self.x).alias(_X_START) if grains[self.x] else pl.lit(None).alias(_X_START),
            pl.col(calcs_mod.VALUE).cast(pl.Float64),
        )
        rows = _axis(cells, _Y, _Y_START, self.y, grains[self.y], key, self.sort, True, self.limit, emitter)
        cols = _axis(cells, _X, _X_START, self.x, grains[self.x], key, self.sort, False, self.limit, emitter)
        values = {(yk, xk): v for yk, xk, v in cells.select(_Y, _X, calcs_mod.VALUE).iter_rows()}

        shown = [v for (yk, xk), v in values.items() if v is not None and yk in set(rows.keys)
                 and xk in set(cols.keys)]
        low = min([0.0, *shown])
        high = max([low, *shown])
        span = (high - low) or 1.0
        # A cell shows its share of the cells drawn, as a pie's slice does. A
        # share means something only when the cells add up: no value below 0,
        # and no row in two cells (a tree column's units). Else the value.
        total = sum(shown)
        shares = total > 0 and low >= 0 and not any(overlaps(lf, c) for c in (self.x, self.y))
        selected = set(ctx.get("selected") or ())
        for axis in (rows, cols):
            for label in axis.labels:
                label["is_active"] = bool(label["token"]) and label["token"] in selected
        grid, lengths = [], set()
        for r, row in enumerate(rows.labels):
            line = []
            for c, col in enumerate(cols.labels):
                value = values.get((row["key"], col["key"]))
                if value is None:
                    line.append({"empty": True, "row": row["text"], "col": col["text"]})
                    continue
                share = (value - low) / span
                percent = f"{value / total * 100:.1f}%" if shares else ""
                text = percent or calcs.fmt(key, value)
                lengths.add(len(text))
                token = f"{emitter}|{col['part']}|{row['part']}" if emitter else ""
                line.append({
                    "empty": False,
                    "mix": round(LOW_SHARE + (HIGH_SHARE - LOW_SHARE) * share),
                    "strong": share >= STRONG_AT,
                    "text": text,
                    "len": len(text),
                    "exact": calcs_mod.exact_value(value),
                    "percent": percent,
                    "row": row["text"], "col": col["text"],
                    "row_unknown": row["is_unknown"], "col_unknown": col["is_unknown"],
                    "token": token,
                    # Lit by its own click, or its row's or its column's.
                    "is_active": bool(token) and (token in selected or row["is_active"] or col["is_active"]),
                    "anchor": f"--ff-heat-{r}-{c}",
                })
            grid.append(line)
        has_selection = any(c.get("is_active") for line in grid for c in line) or any(
            label["is_active"] for axis in (rows, cols) for label in axis.labels)

        return _TEMPLATE.render(
            css=_CSS,
            title=self.title,
            rows=rows.labels,
            cols=cols.labels,
            grid=grid,
            hidden_rows=rows.hidden,
            hidden_cols=cols.hidden,
            low=calcs.fmt(key, low),
            high=calcs.fmt(key, high),
            low_share=LOW_SHARE,
            empty=not values,
            calc_name=calc_name,
            calc_desc=calc.description,
            x_text=calcs_mod.column_text(self._texts, self._calcs, self.x),
            y_text=calcs_mod.column_text(self._texts, self._calcs, self.y),
            icons=icons,
            chart_icon=icons.tip(self.ICON),
            # The narrowest a cell can be and still show a value of each length.
            fits=[(n, n * CHAR_W + CELL_PAD) for n in sorted(lengths)],
            col_min=_column_width(cols.labels),
            crossfilter=crossfilter,
            has_selection=has_selection,
            grain_options=grain_options(grains[self.x], grain, emitter or None) if refresh else [],
            refresh=refresh,
            ff_theme=theme if theme in ("dark", "light") else "",
        )

    def _repr_html_(self) -> str:
        return self.to_html()

    def __str__(self) -> str:
        return self.to_html()
