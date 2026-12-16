"""The table's tree: the rows of a table whose columns hold a tree column
(`dictionaries.py`) — a list of units, from the row's own unit to the root.

The table shows an **All** row, and under it the units of the first level
(`dictionaries.first_level`: the roots, or each unit a filter picked). A **+**
opens a unit: its children are, for each row whose list contains the unit,
the item just before it. A row whose list *starts* with the unit is the
unit's own: it shows as "(North)", so the children add up to their parent.
Each unit row is computed from its own rows, so a `dcount` or an `avg` stays
right.

Columns before the tree column group the table as usual, each group with an
All of its own, closed; columns after it split each row of the tree.

What is open, and the page of each open row, is the **state**. The page keeps
it beside the filters (hidden `tree` inputs, `dashboard.tree_for`) and in its
URL (`t`), so a click that filters the dashboard keeps the tree as it is. With
none, only the All of a table with no column before the tree column is open.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

import polars as pl

from fireflyer import filters as filters_mod
from fireflyer.dictionaries import first_level

# The rows whose list starts with the unit opened: its own.
OWN = "\x00own"
# The whole list of a row, kept beside the unit a level reads.
_PATH = "__path__"
_DEEPER = "__deeper__"


@dataclass
class State:
    """What is open, by key (`key`), and the page of each open row."""

    open: set = field(default_factory=set)
    pages: dict = field(default_factory=dict)

    @classmethod
    def read(cls, text: str, default_open: set) -> "State":
        """The state the controls posted, or the default: `default_open`."""
        try:
            raw = json.loads(text) if text else None
        except ValueError:
            raw = None
        if not isinstance(raw, dict):
            return cls(set(default_open))
        pages = raw.get("pages") if isinstance(raw.get("pages"), dict) else {}
        return cls({str(k) for k in raw.get("open") or ()},
                   {str(k): int(v) for k, v in pages.items() if str(v).isdigit()})

    def text(self, **change) -> str:
        """This state, as a control posts it."""
        state = State(set(self.open), dict(self.pages))
        for key, opened in change.get("toggle", {}).items():
            (state.open.add if opened else state.open.discard)(key)
        state.pages.update(change.get("pages", {}))
        return json.dumps({"open": sorted(state.open), "pages": state.pages}, separators=(",", ":"))


def key(group: tuple, path: tuple) -> str:
    """A row of the tree: the values of the columns before the tree column,
    then the units from the All row down to it."""
    return json.dumps([list(group), list(path)], separators=(",", ":"), ensure_ascii=False)


@dataclass
class Node:
    """One unit row of a level, and the rows that split it."""

    unit: str | None          # a name, OWN, or None (Unknown)
    deeper: bool              # it has units under it
    rows: list                # tuples, the frame's columns


def children(lf: pl.LazyFrame, tree: str, path: tuple, filters, measures_of, suffix: list[str],
             order) -> list[Node]:
    """The units one level under `path` (the All row: `()`), each with its
    rows split by `suffix`, in the table's order (`order(frame)` sorts)."""
    lf = lf.with_columns(pl.col(tree).alias(_PATH))
    if not path:
        lf = first_level(lf, tree, filters).explode(tree)
    else:
        unit = path[-1]
        before = pl.col(tree).list.eval(pl.element().filter(pl.element().shift(-1) == unit))
        lf = lf.with_columns(
            pl.when(before.list.len() == 0).then(pl.lit(OWN)).otherwise(before.list.first()).alias(tree))
    deeper = dict(
        lf.group_by(tree)
        .agg(((pl.col(_PATH).list.first() != pl.col(tree)) & (pl.col(tree) != OWN)).any().alias(_DEEPER))
        .collect().iter_rows())
    frame = measures_of(lf, [tree, *suffix])
    units = frame if not suffix else measures_of(lf, [tree])
    # The unit's own rows and Unknown last, whatever the order.
    units = order(units).with_columns(
        (pl.col(tree) == OWN).fill_null(False).alias("__own__"), pl.col(tree).is_null().alias("__unknown__"))
    units = units.sort(["__own__", "__unknown__"], maintain_order=True)[tree].to_list()
    split = order(frame)
    out = []
    for unit in units:
        rows = split.filter(pl.col(tree).is_null() if unit is None else pl.col(tree) == unit).rows()
        out.append(Node(unit, bool(deeper.get(unit)), rows))
    return out


def narrow(lf: pl.LazyFrame, tree: str, group: dict, path: tuple) -> pl.LazyFrame:
    """The rows of one group (`group`: column -> value, of the columns before
    the tree column) under the units of `path`."""
    wanted = [filters_mod.Filter(c, "in", (v,)) for c, v in group.items()]
    wanted += [filters_mod.Filter(tree, "in", (unit,)) for unit in path]
    preds = filters_mod.predicates(wanted, lf.collect_schema())
    return lf.filter(*preds) if preds else lf


# What the All row of the tree reads.
ALL = "All"


def _token_text(value):
    """`value` as a click token carries it: Polars' own text (`_row_tokens`)."""
    return None if value is None else pl.Series([value]).cast(pl.String, strict=False)[0]


class View:
    """The rows of one render of a tree table (`Table._tree_view`)."""

    def __init__(self, table, tree, prefix, suffix, names, columns, state, page, refresh, crossfilter):
        self.table, self.tree, self.prefix, self.suffix = table, tree, prefix, suffix
        self.names, self.columns, self.state, self.page = names, columns, state, page
        self.refresh = refresh
        self.emitter = (crossfilter or {}).get("emitter", "")
        self.selected = (crossfilter or {}).get("selected", set())
        self.measures = [m for m in table.measures if m in names]

    def group(self, lf: pl.LazyFrame, shown: tuple, text: tuple) -> list[dict]:
        """A group's All row — its rows split by the columns after the tree
        column — and, when it is open, the units under it."""
        group = dict(zip(self.prefix, text))
        lf = narrow(lf, self.tree, group, ())
        frame = self.table._measures(lf, self.suffix)
        frame = self.table._order(frame) if self.suffix else frame
        k = key(text, ())
        is_open = k in self.state.open
        rows = []
        for i, values in enumerate(frame.rows()):
            rows.append(self._row(shown if i == 0 else (None,) * len(shown), ALL, values, 0, "all",
                                  toggle=(k, is_open) if i == 0 else None, first=i == 0,
                                  show_group=i == 0))
        if is_open:
            rows += self._level(lf, text, (), 1)
        return rows

    def _level(self, lf: pl.LazyFrame, group: tuple, path: tuple, depth: int) -> list[dict]:
        """The units one level under `path`, one page of them, each open one
        followed by its own."""
        nodes = children(narrow(lf, self.tree, {}, path), self.tree, path, self.table.filters,
                         self.table._measures, self.suffix, self.table._order)
        k = key(group, path)
        size = self.table.pagination
        pages = max(1, -(-len(nodes) // size)) if size > 0 else 1
        page = max(1, min(self.state.pages.get(k, 1), pages))
        shown = nodes[(page - 1) * size: page * size] if size > 0 else nodes
        rows = []
        for node in shown:
            child = (*path, node.unit)
            child_key = key(group, child)
            is_open = node.deeper and child_key in self.state.open
            kind = "own" if node.unit == OWN else "unknown" if node.unit is None else "unit"
            text = f"({filters_mod.text_of(path[-1])})" if kind == "own" else filters_mod.UNKNOWN if kind == "unknown" else node.unit
            for i, values in enumerate(node.rows):
                rows.append(self._row((None,) * len(self.prefix), text, values[1:], depth, kind,
                                      toggle=(child_key, is_open) if i == 0 and node.deeper else None,
                                      first=i == 0, unit=node.unit, group=group))
            if is_open:
                rows += self._level(lf, group, child, depth + 1)
        if pages > 1 and self.refresh:
            rows.append(self._pager(k, page, pages, depth))
        return rows

    def _row(self, prefix_values, text, values, depth, kind, toggle=None, first=True, unit=None,
             group=(), show_group=False) -> dict:
        """One row: the group's values (on its first row only), the tree cell,
        then the values of the columns after it and the measures."""
        row = (*prefix_values, text if first else "", *values)
        dims = [n for n in self.names if n not in self.measures]
        cells = self.table._cells(self.names, self.columns, self.measures, dims, row)
        at = len(self.prefix)
        cell = cells[at]
        cell.update({"tree": {
            "depth": depth,
            "kind": kind,
            "toggle": self._toggle(*toggle) if toggle and self.refresh else None,
            "leaf": toggle is None,
        }, "is_unknown": kind == "unknown" and first})
        if not show_group:
            for c in cells[:at]:
                c.update({"text": "", "is_unknown": False})
        token = self._token(group, unit, values[:len(self.suffix)]) if kind in ("unit", "unknown") else ""
        return {"cells": cells, "token": token, "is_active": bool(token) and token in self.selected,
                "kind": kind}

    def _token(self, group: tuple, unit, suffix_values) -> str:
        """The click of a unit's row: its group, the unit, the split's values."""
        if not self.emitter:
            return ""
        parts = [filters_mod.value_part(c, v) for c, v in zip(self.prefix, group)]
        parts.append(filters_mod.value_part(self.tree, unit))
        parts += [filters_mod.value_part(c, _token_text(v)) for c, v in zip(self.suffix, suffix_values)]
        return f"{self.emitter}|{'|'.join(parts)}"

    def _vals(self, **change) -> str:
        """A control's `hx-vals`: the cell, and the state it sets — kept by the
        page beside the filters (`dashboard.tree_for`), and in its URL."""
        cid = self.refresh["cid"]
        return json.dumps({"cid": cid, "col": self.refresh["col"], "row": self.refresh["row"],
                           "table_page": str(self.page), "set_tree": f"{cid}|{self.state.text(**change)}"})

    def _toggle(self, k: str, is_open: bool) -> dict:
        return {"open": is_open, "vals": self._vals(toggle={k: not is_open})}

    def _pager(self, k: str, page: int, pages: int, depth: int) -> dict:
        return {"pager": {
            "depth": depth,
            "label": f"{page}/{pages}",
            "prev": self._vals(pages={k: max(1, page - 1)}),
            "next": self._vals(pages={k: min(pages, page + 1)}),
            "at_start": page == 1,
            "at_end": page == pages,
        }, "span": len(self.names)}
