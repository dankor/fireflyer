"""Editor parameter widgets — shared across every chart.

A chart's config is a set of parameters. In the browser editor's "edit chart"
modal each parameter is represented by a `Param`: a small object that knows how
to (1) **render** its input as autoescaped HTML, (2) **parse** the submitted form
value back to a Python value, and (3) **emit** that value into YAML.

Param classes live here, outside chart code, so every chart composes its editor
from the same building blocks — a chart just lists which params it has (its
`PARAMS`), and a new widget type is implemented once and reused. This is a
deliberate abstraction that supports the editor; see architecture.md,
"Chart params & editor modal", for why it's an intentional exception to the
repo's otherwise anti-abstraction stance.

Nothing here imports chart or dashboard code, so it's a standalone leaf module.
Rendering context (available datasets/columns) is passed in via `ParamContext`.
"""

import json
from dataclasses import dataclass, field
from typing import Callable, NamedTuple
from html import escape

from fireflyer import calcs as calcs_mod
from fireflyer import date_range
from fireflyer import number_range
from fireflyer import period
from fireflyer import filters as filters_mod
from fireflyer import groups
from fireflyer import when

# What a param's value reads from the chart's dataset — every Param class says,
# and `columns_read` turns a chart's values into the columns it may use. A chart
# is handed only those (`scan.scan_chart`), so a column used without being
# declared fails at once; that's what keeps the dataset page's per-column Dashboards true.
#   "none"     nothing (a title, a number, a choice)
#   "column"   the value is a column name
#   "columns"  a list of column names — left empty, with no calcs, every column
#   "calc"     a calc key: the columns its formula and filters read
#   "calcs"    a list of calc keys
#   "filters"  a filter list: each filter's column
READS = ("none", "column", "columns", "calc", "calcs", "filters")


# Icon buttons, matching the portal gallery's vocabulary (`web/portal.py`
# `_icon`). Spelled out again rather than imported: nothing under `fireflyer/`
# imports from `fireflyer/web/`, and one small dict is cheaper than inverting
# that. Keep the shapes in step if the gallery's change.
ICONS = {
    "plus": '<path d="M12 5v14"/><path d="M5 12h14"/>',
    "pencil": '<path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z"/>',
    "trash": '<path d="M3 6h18"/><path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/>'
             '<path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/>',
    "check": '<path d="M20 6L9 17l-5-5"/>',
    "close": '<path d="M18 6L6 18"/><path d="M6 6l12 12"/>',
}


def icon(name: str) -> str:
    return (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"'
        f' stroke-linecap="round" stroke-linejoin="round">{ICONS[name]}</svg>'
    )


@dataclass
class ParamContext:
    """What a widget needs to render without reaching into chart code."""
    datasets: dict[str, str] = field(default_factory=dict)  # dataset name -> its description
    # The dashboard's group (portal mode): a dataset of another is `group:name`
    # in `datasets`, and the dataset field gets a pick of group beside it.
    group: str = ""
    dataset_id: str | None = None                           # this chart's dataset
    columns: list[str] = field(default_factory=list)        # its dataset's columns
    calcs: list[str] = field(default_factory=list)       # calc keys for its dataset
    # column -> its `ValueChoices`, or None when they can't be read; drives the
    # filter builder's value picker.
    column_values: Callable[[str], "ValueChoices | None"] | None = None
    # column -> its type (`column_type`), for the type glyph beside it and the
    # ops a filter on it offers. A column missing here is of unknown type.
    column_types: dict[str, str] = field(default_factory=dict)
    # column -> its `(min, max, whole_numbers)` for a number range's slider, or
    # None when it can't be read.
    column_extent: Callable[[str], tuple | None] | None = None
    # column -> its `(name, description)` (`dashboard.column_texts`): a picker
    # shows the name after the key, and the description on hover.
    column_texts: dict[str, tuple[str, str]] = field(default_factory=dict)


class Param:
    """Base widget. Subclasses override render/parse; to_yaml defaults to the
    value unchanged (fine for scalars)."""

    # Surfaced as a data-attribute so the editor JS can special-case a widget
    # (e.g. the filter builder) without parsing the label.
    kind = "text"
    # Deliberately unset here: each widget says what it reads (see READS), so a
    # new one can't silently read columns nobody declared.
    reads: str

    def __init__(self, name: str, label: str):
        self.name = name
        self.label = label

    # --- to override ---------------------------------------------------------
    def render(self, value, ctx: ParamContext) -> str:
        raise NotImplementedError

    def parse(self, form):
        """`form` is any object with `.get(name)` (and `.getlist(name)` for the
        multi-value widgets) — Starlette's FormData in the app, a small fake in
        tests."""
        raise NotImplementedError

    def to_yaml(self, value):
        return value

    # --- shared helpers ------------------------------------------------------
    def _wrap(self, inner: str) -> str:
        return (
            f'<div class="ff-field" data-param="{escape(self.name, quote=True)}" '
            f'data-kind="{escape(self.kind, quote=True)}">'
            f'<label class="ff-field-label">{escape(self.label)}</label>'
            f'{inner}</div>'
        )


def _options(values, current) -> str:
    """<option> list with `current` pre-selected. `values` are (value, label)
    pairs or bare strings."""
    out = []
    for v in values:
        val, label = v if isinstance(v, tuple) else (v, v)
        sel = " selected" if str(val) == str(current) else ""
        out.append(
            f'<option value="{escape(str(val), quote=True)}"{sel}>'
            f'{escape(str(label))}</option>'
        )
    return "".join(out)


class TextParam(Param):
    kind = "text"
    reads = "none"

    def render(self, value, ctx: ParamContext) -> str:
        val = "" if value is None else str(value)
        return self._wrap(
            f'<input class="ff-input" type="text" name="{escape(self.name, quote=True)}" '
            f'value="{escape(val, quote=True)}">'
        )

    def parse(self, form):
        return (form.get(self.name) or "").strip()


class DatasetParam(Param):
    """The chart's dataset — its unique name, typed or picked. With
    `ctx.datasets` (the names there are, uploaded and inline) the field is a
    search: a list under it narrows as you type, each name with its
    description (the editor's script drives it). A name not in the list stays
    as typed — an inline dataset still to be written, or one not uploaded yet."""

    kind = "dataset"
    reads = "none"

    def render(self, value, ctx: ParamContext) -> str:
        val = "" if value is None else str(value)
        name = escape(self.name, quote=True)
        if not ctx.datasets:
            return self._wrap(f'<input class="ff-input" type="text" name="{name}" value="{escape(val, quote=True)}">')
        home = ctx.group
        found = {ref: groups.split(ref, home) for ref in ctx.datasets}
        options = "".join(
            f'<button type="button" class="ff-combo-item" data-value="{escape(ref, quote=True)}"'
            f' data-group="{escape(found[ref][0], quote=True)}">'
            f'<span class="ff-combo-name">{escape(found[ref][1] if home else ref)}</span>'
            + (f'<span class="ff-combo-about">{escape(about)}</span>' if about else "")
            + "</button>"
            for ref, about in sorted(ctx.datasets.items(), key=lambda kv: kv[0].lower())
        )
        return self._wrap(
            '<div class="ff-combo">'
            + self._group_pick(home, [g for g, _ in found.values()], val)
            + f'<input class="ff-input" type="text" name="{name}" value="{escape(val, quote=True)}"'
            ' placeholder="Search datasets" autocomplete="off" spellcheck="false" role="combobox"'
            ' aria-autocomplete="list" aria-expanded="false">'
            f'<div class="ff-combo-list" role="listbox" hidden>{options}</div></div>'
        )

    @staticmethod
    def _group_pick(home: str, among: list[str], value: str) -> str:
        """Beside the search, which group's datasets it lists — the dashboard's
        own by default, the value's when it names another. Not a field: the
        value is the reference picked (`group:name` for another's). None when
        every dataset there is is the dashboard's own group's."""
        names = list(dict.fromkeys([home, *among])) if home else []
        if len(names) < 2:
            return ""
        current = groups.split(value, home)[0] if value else home
        options = "".join(
            f'<option value="{escape(g, quote=True)}"{" selected" if g == current else ""}>{escape(g)}</option>'
            for g in names
        )
        return f'<select class="ff-input ff-combo-group" aria-label="Group" title="Group">{options}</select>'

    def parse(self, form):
        return (form.get(self.name) or "").strip()


class ColumnParam(Param):
    """Dropdown of the chart dataset's columns. Keeps the current value even if
    the column list can't be read (e.g. missing CSV) so nothing is silently
    dropped. `optional` adds a blank choice, without which a column that has a
    meaning when unset (the bar's `y`) could be set but never cleared."""
    kind = "column"
    reads = "column"

    def __init__(self, name: str, label: str, optional: bool = False, levels: bool = False):
        super().__init__(name, label)
        self.optional = optional
        # A dimension may be a dictionary's level (`product.group_name`), folded
        # under its column; a coordinate (the map's) may not.
        self.levels = levels

    def render(self, value, ctx: ParamContext) -> str:
        # One value per row: a list column is no axis or slice (`LIST_KIND`).
        choices = [c for c in ctx.columns if ctx.column_types.get(c) not in (LIST_KIND, PERIOD_KIND)]
        if self.levels:
            choices = with_levels(choices, ctx.column_types)
        value = str(value or "")
        if value and value not in choices:
            choices = [value, *choices]
        # The filter's column picker, so levels fold under their column; the
        # editor's script applies a pick (`filter-builder.js`).
        picker = _column_picker(choices, value, ctx.column_types, name=self.name,
                                blank="—" if self.optional else "", texts=ctx.column_texts)
        return self._wrap(f'<span class="ff-param-colpick">{picker}</span>')

    def parse(self, form):
        return (form.get(self.name) or "").strip()


class CalcParam(Param):
    """Dropdown of the chart dataset's calc keys (defined in the dashboard's
    `calcs:` block, managed in the calcs modal). Keeps the current value
    even when the calc list can't be read, so nothing is silently dropped."""
    kind = "calc"
    reads = "calc"

    def render(self, value, ctx: ParamContext) -> str:
        choices = list(ctx.calcs)
        if value not in choices and value not in (None, ""):
            choices = [str(value), *choices]
        return self._wrap(
            f'<select class="ff-input" name="{escape(self.name, quote=True)}">'
            f'{_options(choices, value)}</select>'
        )

    def parse(self, form):
        return (form.get(self.name) or "").strip()


class ChoiceParam(Param):
    """Dropdown over a fixed set of options (e.g. an aggregation)."""
    kind = "choice"
    reads = "none"

    def __init__(self, name: str, label: str, choices):
        super().__init__(name, label)
        self.choices = list(choices)

    def render(self, value, ctx: ParamContext) -> str:
        return self._wrap(
            f'<select class="ff-input" name="{escape(self.name, quote=True)}">'
            f'{_options(self.choices, value)}</select>'
        )

    def parse(self, form):
        return (form.get(self.name) or "").strip()


class IntParam(Param):
    """Number input. `nullable` allows an empty value meaning "unset" (e.g. the
    map's auto-fit zoom), which emits nothing into YAML."""
    kind = "int"
    reads = "none"

    def __init__(self, name, label, *, minimum=None, maximum=None, step=1, nullable=False):
        super().__init__(name, label)
        self.minimum = minimum
        self.maximum = maximum
        self.step = step
        self.nullable = nullable

    def render(self, value, ctx: ParamContext) -> str:
        attrs = [f'name="{escape(self.name, quote=True)}"', f'step="{self.step}"']
        if self.minimum is not None:
            attrs.append(f'min="{self.minimum}"')
        if self.maximum is not None:
            attrs.append(f'max="{self.maximum}"')
        val = "" if value is None else str(value)
        placeholder = ' placeholder="auto"' if self.nullable else ""
        return self._wrap(
            f'<input class="ff-input" type="number" {" ".join(attrs)}'
            f' value="{escape(val, quote=True)}"{placeholder}>'
        )

    def parse(self, form):
        raw = (form.get(self.name) or "").strip()
        if raw == "":
            if self.nullable:
                return None
            raw = "0"
        return int(float(raw))

    def to_yaml(self, value):
        return value  # None is dropped by the emitter


class BoolParam(Param):
    kind = "bool"
    reads = "none"

    def render(self, value, ctx: ParamContext) -> str:
        checked = " checked" if value else ""
        return self._wrap(
            f'<label class="ff-check"><input type="checkbox" '
            f'name="{escape(self.name, quote=True)}" value="true"{checked}>'
            f'<span>{escape(self.label)}</span></label>'
        )

    def parse(self, form):
        # Unchecked checkboxes are absent from the submitted form.
        return bool(form.get(self.name))


class ListParam(Param):
    """An ordered list of names — the table's `columns`, `measures` and `sort`.

    Order matters in all three (column order, measure order, sort precedence),
    and `sort` entries carry a direction, so it's a list to arrange rather than
    a multi-select: one row per entry — dragged by its grip to reorder, ✕ to
    remove, (`sort`) an arrow to flip ascending / descending — and a + that
    picks another from what the list may hold. `static/list-builder.js` drives
    it; what it submits is the same comma-separated text the field always took
    (`-name` descending), so parsing and the YAML don't change.

    What the + offers: `reads="columns"` the dataset's columns (column calcs
    included), `"calcs"` its value calcs; `options_from` names sibling lists
    whose entries are the choices instead — `sort` orders the table's own
    output, its columns (all of them while that list is empty) and measures."""
    kind = "list"

    def __init__(self, name: str, label: str, *, reads: str, placeholder: str = "",
                 options_from: tuple[str, ...] = (), directions: bool = False):
        # A list holds columns, calcs or neither (`sort` names output columns):
        # required, because which it is decides what the chart may read.
        super().__init__(name, label)
        if reads not in ("columns", "calcs", "none"):
            raise ValueError(f"list param {name!r}: reads must be columns, calcs or none")
        self.reads = reads
        self.placeholder = placeholder
        self.options_from = options_from
        self.directions = directions

    def render(self, value, ctx: ParamContext) -> str:
        entries = [str(v) for v in (value or [])]
        types = {} if self.reads == "calcs" else ctx.column_types   # a sort key is mostly a column
        texts = {} if self.reads == "calcs" else ctx.column_texts
        rows = "".join(self._row(entry, types, texts) for entry in entries)
        sources = f' data-from="{escape(" ".join(self.options_from), quote=True)}"' if self.options_from else ""
        return self._wrap(
            f'<div class="ff-list" data-name="{escape(self.name, quote=True)}"'
            f' data-reads="{escape(self.reads, quote=True)}"{sources}>'
            f'<input type="hidden" name="{escape(self.name, quote=True)}" value="{escape(", ".join(entries), quote=True)}">'
            f'<ol class="ff-list-items">{rows}</ol>'
            f'<span class="ff-list-empty">{escape(self.placeholder)}</span>'
            f'{self._adder(self._choices(ctx), types, entries, texts)}'
            # What the script copies for a row it adds.
            f'<template class="ff-list-row">{self._row("", {})}</template>'
            "</div>"
        )

    def _choices(self, ctx: ParamContext) -> list[str]:
        """What the + offers. A list fed by its siblings is given every column
        and calc here; the script narrows it to the siblings' entries."""
        # A dictionary's levels (`product.group_name`) right after their column:
        # a table groups by them and sorts on them.
        columns = with_levels(ctx.columns, ctx.column_types)
        if self.reads == "columns":
            return columns
        if self.reads == "calcs":
            return list(ctx.calcs)
        return list(dict.fromkeys([*columns, *ctx.calcs]))

    def _row(self, entry: str, types: dict, texts: dict | None = None) -> str:
        """One entry: the grip, its name (type icon for a column), a direction
        arrow for a list that has them, and ✕."""
        name = entry.lstrip("+-") if self.directions else entry
        arrow = ""
        if self.directions:
            down = entry.startswith("-")
            label = "Descending — click for ascending" if down else "Ascending — click for descending"
            arrow = (f'<button type="button" class="ff-list-dir{" is-desc" if down else ""}"'
                     f' title="{label}" aria-label="{label}">{_ARROW}</button>')
        return (
            f'<li class="ff-list-item" draggable="true" data-value="{escape(entry, quote=True)}"'
            f'{_column_attrs(name, texts)}>'
            f'<span class="ff-list-grip" title="Drag to reorder" aria-hidden="true">{_GRIP}</span>'
            f'{type_glyph(types.get(name))}{_column_text(name, texts, "ff-list-name")}{arrow}'
            f'<button type="button" class="ff-list-del" title="Remove" aria-label="Remove {escape(name, quote=True)}">'
            f"{_CROSS}</button></li>"
        )

    def _adder(self, choices: list[str], types: dict, entries: list[str], texts: dict | None = None) -> str:
        """The +: a searchable list of what may be added — the filter builder's
        column picker's look. What's already in the list is hidden by the
        script; with nothing left to add there's no + at all (decided here
        when the list's own choices are all it needs — the script keeps it so,
        and decides for a list fed by its siblings)."""
        def option(c, extra=""):
            return (f'<button type="button" class="ff-colpick-item ff-list-option{extra}" data-value="{escape(c, quote=True)}"'
                    f'{_column_attrs(c, texts)}>{type_glyph(types.get(c))}{_column_text(c, texts)}</button>')

        # A column's levels fold under it (+/−), as in the filter's column
        # picker; the search opens a fold it finds a match in.
        levels = {c: [k for k in choices if k.startswith(c + ".")] for c in choices}
        nested = {k for ks in levels.values() for k in ks}
        items = "".join(
            option(c) if not levels[c] else (
                '<div class="ff-colpick-group">' + option(c)
                + '<details class="ff-colpick-levels"><summary class="ff-colpick-more" title="Levels"'
                ' aria-label="Levels"></summary>'
                + "".join(option(k, " ff-colpick-level") for k in levels[c]) + "</details></div>")
            for c in choices if c not in nested
        )
        listed = {e.lstrip("+-") if self.directions else e for e in entries}
        spent = not self.options_from and not set(choices) - listed
        return (
            f'<details class="ff-colpick ff-list-add"{" hidden" if spent else ""}>'
            f'<summary class="ff-list-add-btn" title="Add" aria-label="Add to {escape(self.label, quote=True)}">{_PLUS}</summary>'
            '<div class="ff-colpick-list" role="listbox">'
            '<input class="ff-input ff-list-search" type="search" placeholder="Search" aria-label="Search"'
            ' autocomplete="off" spellcheck="false">'
            f'{items}<span class="ff-list-none" hidden>Nothing to add</span></div></details>'
        )

    def parse(self, form):
        raw = form.get(self.name) or ""
        return [part.strip() for part in raw.split(",") if part.strip()]

    def to_yaml(self, value):
        return value or []  # empty list is dropped by the emitter


# The list rows' icons, on the chart icons' 16px grid in `currentColor`.
def _icon16(paths: str, size: int = 14) -> str:
    return (f'<svg viewBox="0 0 16 16" width="{size}" height="{size}" aria-hidden="true" fill="none"'
            ' stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">'
            f"{paths}</svg>")


_GRIP = _icon16('<circle cx="6" cy="4" r=".6"/><circle cx="10" cy="4" r=".6"/><circle cx="6" cy="8" r=".6"/>'
                '<circle cx="10" cy="8" r=".6"/><circle cx="6" cy="12" r=".6"/><circle cx="10" cy="12" r=".6"/>')
_ARROW = _icon16('<path d="M8 3v10M4.5 9.5 8 13l3.5-3.5"/>')     # down; flipped by CSS for ascending
_CROSS = _icon16('<path d="M4.5 4.5l7 7M11.5 4.5l-7 7"/>', 12)
_PLUS = _icon16('<path d="M8 3.5v9M3.5 8h9"/>')


# The filter builder's inputs, shared by two places: the chart builder's
# `FilterListParam` (filters saved into the chart's YAML) and the dashboard's
# filter panel, whose + adds a global quick filter for this viewer. One set of
# fields and one parser, so the two can't drift apart.

# `between` takes exactly two comma-separated values (low, high) and is
# half-open — the same op a bar segment emits for a bucketed axis.
# Each op as a symbol — what a viewer reads in the op dropdown and the filter
# panel's rows — and in words (`OP_WORDS`), for its title and screen readers.
FILTER_OPS = (("in", "="), ("ni", "≠"), ("between", "↔"))
OP_WORDS = {"in": "in", "ni": "not in", "between": "between"}


# The ops that compare against a set of exact values — the ones a value picker
# can serve.
PICKABLE_OPS = ("in", "ni")
# A column's type as the editor shows it: an icon and what it means. One table
# for every place a column is listed — the dataset page, the filter fields'
# column picker, the filter panel's rows. Drawn on the chart icons' 16px grid
# in `currentColor`, because text glyphs (`◷`, a boxed `T`) were unreadable at
# this size. `date` also decides the ops: it is the only type a range makes
# sense on. `between` exists for time buckets; on text it compares
# alphabetically, which nobody means.
DATE_KIND = "date"
# A column of a dictionary's ids (`lookup()`): shown and filtered by name.
DICT_KIND = "dict"
# A tree column: a list of a dictionary's ids, from the row's unit to the root
# (`dictionaries.py`). Shown by name, filtered on what the list contains.
TREE_KIND = "tree"
NUMBER_KIND = "number"
# A list of text (`to_list()`): filtered on what it contains, shown as its
# items — never one chart's axis or slice, which is one value per row.
LIST_KIND = "list"
# A period: a start and an end (`to_period()`, `period.py`). Filtered as a
# date is, with the date picker, on the rows whose period overlaps it; never
# one chart's axis or slice, which groups by one value.
PERIOD_KIND = period.KIND
# The column types the date picker is for.
DATE_KINDS = (DATE_KIND, PERIOD_KIND)
# The column types a `between` makes sense on: a date range, a number range.
RANGE_KINDS = (DATE_KIND, PERIOD_KIND, NUMBER_KIND)
COLUMN_TYPES = {
    # Digits — the same `123` as the number chart's icon: both say "a number".
    "number": ('<path d="M2 6 3.5 4.5V11.5"/><path d="M6 6a1.5 1.5 0 0 1 3 0c0 1.4-3 2.6-3 5.5h3"/>'
               '<path d="M11 4.6h2.6l-1.6 2.2a1.9 1.9 0 1 1-1.2 3.6"/>', "number"),
    # A toggle, switched on.
    "boolean": ('<rect x="1.5" y="4.5" width="13" height="7" rx="3.5"/>'
                '<circle cx="11" cy="8" r="1.8"/>', "boolean"),
    # A calendar page.
    DATE_KIND: ('<rect x="2.5" y="3.5" width="11" height="10" rx="1.5"/>'
                '<path d="M2.5 7h11M5.5 2v3M10.5 2v3"/>', "date / time"),
    # A bar between two ticks: a span of time, from its start to its end.
    PERIOD_KIND: ('<path d="M2 4v8M14 4v8"/><path d="M4.5 8h7"/><path d="M6 6.2 4.2 8 6 9.8M10 6.2 11.8 8 10 9.8"/>',
                  "period"),
    # An open book: a dictionary's ids, shown by name.
    DICT_KIND: ('<path d="M8 4.5C6.5 3.4 4.4 3 2 3.2v9c2.4-.2 4.5.2 6 1.3 1.5-1.1 3.6-1.5 6-1.3v-9'
                'c-2.4-.2-4.5.2-6 1.3z"/><path d="M8 4.5v9"/>', "dictionary"),
    # A root over two branches: a tree of a dictionary's items.
    TREE_KIND: ('<rect x="5.5" y="1.5" width="5" height="3.5" rx="1"/>'
                '<rect x="1.5" y="11" width="5" height="3.5" rx="1"/><rect x="9.5" y="11" width="5" height="3.5" rx="1"/>'
                '<path d="M8 5v3M4 11V8h8v3"/>', "tree"),
    # Bullets beside lines: a list.
    LIST_KIND: ('<path d="M6 4.5h7.5M6 8h7.5M6 11.5h7.5"/>'
                '<path d="M2.6 4.5h.1M2.6 8h.1M2.6 11.5h.1" stroke-width="2"/>', "list"),
    # A letter beside lines of text.
    "text": ('<path d="M1.5 12.5 4.5 4l3 8.5M2.5 10h4"/>'
             '<path d="M10 6.5h4.5M10 9.5h4.5M10 12.5h3"/>', "text"),
    # A question mark in a circle.
    "other": ('<circle cx="8" cy="8" r="5.8"/>'
              '<path d="M6.3 6.4a1.8 1.8 0 1 1 2.4 1.7c-.5.2-.7.6-.7 1.1M8 11.2v.1"/>', "other"),
}


def column_type(dtype) -> str:
    """A `COLUMN_TYPES` key for a Polars dtype (or its string form). A duration
    is checked first: its name mentions a time unit, but it is no date."""
    d = str(dtype).lower()
    if d.startswith("struct") and d.count("datetime") == 2:
        return PERIOD_KIND
    if d.startswith(("list", "array")):         # before text: `List(String)` names `str` too
        return LIST_KIND
    if "duration" in d:
        return "other"
    if any(x in d for x in ("int", "float", "decimal")):
        return "number"
    if "bool" in d:
        return "boolean"
    if "date" in d or "time" in d:
        return DATE_KIND
    if any(x in d for x in ("str", "utf", "categorical", "enum")):
        return "text"
    return "other"


def type_icon_svg(kind) -> str:
    """The bare SVG for a column type; "" for an unknown type."""
    if kind not in COLUMN_TYPES:
        return ""
    paths, _ = COLUMN_TYPES[kind]
    return (
        '<svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true" fill="none"'
        ' stroke="currentColor" stroke-width="1.4" stroke-linecap="round"'
        f' stroke-linejoin="round">{paths}</svg>'
    )


def type_glyph(kind) -> str:
    """The type icon shown beside a column name, its meaning on hover; "" for
    an unknown type — never a wrong one."""
    if kind not in COLUMN_TYPES:
        return ""
    _, name = COLUMN_TYPES[kind]
    return f'<span class="ff-type-glyph" title="{escape(name)}">{type_icon_svg(kind)}</span>'

# Re-renders a filter row's fields when its column or op changes, so the values
# control can turn into (or out of) a picker. Shared by both callers.
FILTER_FIELDS_ENDPOINT = "/filter/fields"
# Re-renders just the value list for a search, so the search box keeps focus.
FILTER_VALUES_ENDPOINT = "/filter/values"
# A list this short is read at a glance; past it, a search box earns its place.
SEARCH_FROM = 10


def _is_number(text: str) -> bool:
    try:
        float(text)
    except ValueError:
        return False
    return True


class ValueChoices(NamedTuple):
    """A column's distinct values for a value picker: sorted, as text, at most
    a page of them (`more` says the column has others — the search narrows).
    `labels`: what a value shows when that isn't the value — a dictionary's
    name for an id, Unknown for `filters.NULL`."""
    values: list[str]
    more: bool = False
    labels: dict = {}


def with_levels(columns, types) -> list[str]:
    """`columns` with each dictionary column's levels (`city.region`, from
    `types`) right after it — what a dashboard's filter can name. A chart's
    own column pickers don't take them: a chart groups by the column."""
    out = []
    for c in columns:
        out.append(c)
        out += [k for k in (types or {}) if k.startswith(c + ".") and k not in columns]
    return out


def _text(v) -> str:
    """A filter value as a form carries it: null as `filters.NULL`."""
    return filters_mod.NULL if v is None else str(v)


def filter_ops(kind, column="", op="") -> tuple:
    """The `(value, label)` ops a filter on a column of `kind` offers: `between`
    on dates and numbers — the types a range means something on; a date takes
    nothing else (an instant equals another only to the minute). With a column
    whose kind is unknown (its schema can't be read) nothing is withheld that
    might be right; with no column yet, only the ops every column takes. An `op`
    already set is always kept — opening a filter must never quietly change
    what it says."""
    if kind in DATE_KINDS:
        ops = tuple(o for o in FILTER_OPS if o[0] == "between")
    elif kind in RANGE_KINDS or (kind is None and column):
        ops = FILTER_OPS
    else:
        ops = tuple(o for o in FILTER_OPS if o[0] in PICKABLE_OPS)
    extra = tuple(o for o in FILTER_OPS if o[0] == op and o not in ops)
    return ops + extra


def filter_fields(
    columns, column="", op="in", values=(), choices=None, live=None, types=None,
    anchor="", extent=None, zone="", open_picker=False, taken=(), texts=None,
) -> str:
    """Column / op / values inputs for one filter, read back by
    `parse_filters`. A `column` the list doesn't have is kept as an option, so
    an edit never silently drops it. `types` (column -> `column_type`) puts a
    type glyph beside each column and decides the ops (`filter_ops`).

    The values control depends on what is known. For `in` / `not in` with the
    column's values in hand (`choices`, a `ValueChoices`), it is a checkbox list
    — the current ones ticked — so nobody has to remember or retype them, with
    a search box once the list is long (`value_picker`). For `between` on a
    date column it is a one-field range picker (`date_range`) — in the
    filter's `zone`, opening on `anchor`, the column's latest day, when no
    range is set yet. On a number
    column it is a from / to pair over a slider (`number_range`) spanning
    `extent`, the column's `(min, max, whole_numbers)`.
    Otherwise (no column yet, or values that can't be read) it is the
    comma-separated text input.

    Until a column is picked the op and values are disabled — they mean nothing
    yet, and a column change re-renders them anyway. With `live` every field is
    also `required`, which is what lets the panel show its + only once the row
    is complete (pure CSS on `:invalid`); the chart builder can't use that,
    since a blank row would then block saving the chart.

    `live` (the dataset name) wires the column and op selects to re-fetch these
    fields on change via htmx — the dashboard's filter panel, which has no
    script of its own. The dataset rides in `hx-vals` rather than a hidden
    input, which every crossfilter click would otherwise carry along. The chart
    builder does the same re-fetch from the editor's JS instead, because its
    form holds many rows and htmx would send them all.
    """
    types = types or {}
    # The columns a global filter has already (the panel's): that filter is
    # edited, not added again. The current column stays, for its own edit.
    columns = [c for c in columns if c not in set(taken)]
    kind = types.get(column)
    if kind in DATE_KINDS:
        op = "between"                            # the only op a date or a period takes
    need = " required" if live is not None else ""
    off = "" if column else " disabled"
    listed = [column, *columns] if column and column not in columns else list(columns)
    refetch = search = ""
    pick = None
    if live is not None:
        context = {"filter_dataset": live, "live": "1", **({"taken": ",".join(taken)} if taken else {})}
        shared = (
            ' hx-include="#fireflyer-dashboard input[name=yaml_text]"'
            f' hx-vals="{escape(json.dumps(context), quote=True)}"'
        )
        # A column picked from the list: the same re-fetch, carrying the pick
        # (`hx-vals` outranks the old value the form would send).
        def pick(c):
            vals = escape(json.dumps({**context, "filter_column": c}), quote=True)
            return (
                f' hx-post="{FILTER_FIELDS_ENDPOINT}"'
                ' hx-target="closest .ff-filter-fields" hx-swap="outerHTML"'
                ' hx-include="#fireflyer-dashboard input[name=yaml_text]"'
                f' hx-vals="{vals}"'
            )
        refetch = (
            f' hx-post="{FILTER_FIELDS_ENDPOINT}" hx-trigger="change"'
            ' hx-target="closest .ff-filter-fields" hx-swap="outerHTML"' + shared
        )
        # A pause in typing, or the search box's own clear (×). Only the list
        # is swapped, so the box keeps focus and the cursor stays put.
        search = (
            f' hx-post="{FILTER_VALUES_ENDPOINT}"'
            ' hx-trigger="input changed delay:250ms, search"'
            ' hx-target="next .ff-filter-choices" hx-swap="outerHTML"' + shared
        )
    return (
        '<span class="ff-filter-fields">'
        f'{_column_picker(listed, column, types, need, pick, texts=texts)}'
        f'<select class="ff-input ff-op-select" name="filter_op" aria-label="Operator"{off}{refetch}>'
        f'{_op_options(filter_ops(kind, column, op), op)}</select>'
        f'{_values_control(op, values, choices, kind, need + off, search, anchor, extent, zone, open_picker)}'
        '</span>'
    )


def _op_options(ops, current) -> str:
    """The op dropdown's options: the symbol shown, the word as its title and
    accessible name."""
    return "".join(
        f'<option value="{value}"{" selected" if value == current else ""}'
        f' title="{OP_WORDS[value]}" aria-label="{OP_WORDS[value]}">{symbol}</option>'
        for value, symbol in ops
    )


def _column_text(column: str, texts: dict | None, cls: str = "ff-colpick-name") -> str:
    """A column as a picker shows it: its key, then its name (muted) when it
    has one; the description in a `title`, set by the caller."""
    label = (texts or {}).get(column, (column, ""))[0]
    shown = f'<span class="{cls}">{escape(column)}</span>'
    if label and label != column:
        shown += f'<span class="ff-colpick-label">{escape(label)}</span>'
    return shown


def _column_attrs(column: str, texts: dict | None) -> str:
    """A picker entry's `data-label` (what the search reads besides the key)
    and `title` (the description)."""
    label, description = (texts or {}).get(column, (column, ""))
    out = f' data-label="{escape(label, quote=True)}"' if label != column else ""
    return out + (f' title="{escape(description, quote=True)}"' if description else "")


def _column_picker(columns, current, types, need="", pick=None, name="filter_column", blank="",
                   texts=None) -> str:
    """The column field: the chosen column with its type icon, opening a list
    of every column, each led by its icon. Not a <select>: only Chrome/Edge
    135+ can draw an icon inside one — everywhere else a native menu shows the
    options' text alone. A `<details>` and buttons render the same in every
    browser, and need no script: in the dashboard's panel each button is an
    htmx re-fetch of the row (`pick(column)` gives its attributes); in the
    editor's forms its script reads `data-column` and does the same.

    The pick is submitted from a `hidden` text input, not `type="hidden"`: a
    `hidden` field still validates, so `required` (`need`) holds the panel's +
    back until a column is chosen. `name` is that input's (a chart param's,
    for a `ColumnParam`); `blank`, the label of a first entry that clears it.
    `texts`: column -> `(name, description)` — an entry shows the key, then
    the name, and the description on hover."""
    if current:
        shown = f'{type_glyph(types.get(current))}{_column_text(current, texts)}'
    else:
        shown = '<span class="ff-placeholder">Column</span>'
    def item(c, extra=""):
        return (
            f'<button type="button" class="ff-colpick-item{extra}{" is-selected" if c == current else ""}"'
            f' data-column="{escape(c, quote=True)}"{_column_attrs(c, texts)}{pick(c) if pick else ""}>'
            f'{type_glyph(types.get(c))}{_column_text(c, texts)}</button>'
        )

    # A dictionary column's levels (`city.region`) fold under it, behind a +
    # at the end of its row: the column and its levels are one group.
    levels = {c: [k for k in columns if k.startswith(c + ".")] for c in columns}
    nested = {k for ks in levels.values() for k in ks}
    parts = []
    for c in columns:
        if c in nested:
            continue
        if not levels[c]:
            parts.append(item(c))
            continue
        opened = " open" if current in levels[c] else ""
        parts.append(
            '<div class="ff-colpick-group">' + item(c)
            + f'<details class="ff-colpick-levels"{opened}>'
            '<summary class="ff-colpick-more" title="Levels" aria-label="Levels"></summary>'
            + "".join(item(k, " ff-colpick-level") for k in levels[c])
            + '</details></div>'
        )
    items = "".join(parts)
    if blank:
        items = (f'<button type="button" class="ff-colpick-item{" is-selected" if not current else ""}"'
                 f' data-column="">{escape(blank)}</button>') + items
    chevron = (
        '<svg class="ff-colpick-chevron" viewBox="0 0 16 16" width="12" height="12" aria-hidden="true">'
        '<path d="M4 6l4 4 4-4" fill="none" stroke="currentColor" stroke-width="1.6"'
        ' stroke-linecap="round" stroke-linejoin="round"/></svg>'
    )
    return (
        '<details class="ff-colpick">'
        f'<summary class="ff-input ff-colpick-field" aria-label="Column">{shown}{chevron}</summary>'
        f'<input name="{escape(name, quote=True)}" value="{escape(current, quote=True)}" hidden{need}>'
        f'<div class="ff-colpick-list" role="listbox" aria-label="Columns">{items}</div>'
        '</details>'
    )


def _values_control(
    op, values, choices, kind=None, attrs="", search="", anchor="", extent=None, zone="", open_picker=False
) -> str:
    """`attrs` (` required`, ` disabled`) go on the text and date inputs. Not on
    the checkboxes: `required` there would demand every box ticked — "at least
    one" is the panel's CSS's job."""
    values = [_text(v) for v in values]
    if op == "between" and kind in DATE_KINDS:
        low, high = (list(values) + ["", ""])[:2]
        return date_range.render(low, high, zone, anchor=anchor, required="required" in attrs,
                                 is_open=open_picker)
    if op == "between" and kind == NUMBER_KIND:
        low, high = (list(values) + ["", ""])[:2]
        mn, mx, whole = extent if extent else (None, None, False)
        return number_range.render(
            low, high, (mn, mx) if extent else None,
            integer=whole, required="required" in attrs,
        )
    if op not in PICKABLE_OPS or choices is None:
        text = ", ".join(values)
        return (
            '<input class="ff-input" type="text" name="filter_values" aria-label="Values" '
            f'value="{escape(text, quote=True)}" placeholder="comma, separated"{attrs}>'
        )
    return value_picker(values, choices, search)


def value_picker(selected, choices: ValueChoices, search="") -> str:
    """The checkbox list, with a search box above it once the column has more
    than `SEARCH_FROM` values. `search` is the box's htmx wiring (the panel);
    the editor's JS drives an unwired one.

    The box is outside the form (`form` names one that doesn't exist): Enter in
    it can't submit the panel's + by accident, and its text is never saved as
    part of a chart."""
    box = ""
    if choices.more or len(choices.values) > SEARCH_FROM:
        box = (
            '<input class="ff-input ff-filter-search" type="search" name="filter_q"'
            ' form="ff-none" placeholder="Search values" aria-label="Search values"'
            f' autocomplete="off"{search}>'
        )
    return f'<div class="ff-filter-picker">{box}{value_list(selected, choices)}</div>'


def _id_title(value: str, labels: dict) -> str:
    """A dictionary's item shows its name; its id is the tooltip — two items
    can have one name."""
    if value == filters_mod.NULL or labels.get(value, value) == value:
        return ""
    return f' title="#{escape(value, quote=True)}"'


def value_list(selected, choices: ValueChoices, query="") -> str:
    """The checkboxes alone — what a search re-renders. Ticked values come
    first, matching or not: searching narrows what you can add, never what you
    already picked. That also keeps a value the data no longer has visible, so
    opening an old filter shows what it says instead of quietly losing it."""
    selected = [_text(v) for v in selected]
    listed = selected + [v for v in choices.values if v not in selected]
    labels = choices.labels or {}
    boxes = "".join(
        f'<label class="ff-filter-choice"{_id_title(v, labels)}>'
        f'<input type="checkbox" name="filter_value" value="{escape(v, quote=True)}"'
        f'{" checked" if v in selected else ""}>'
        f'<span{" class=\"is-unknown\"" if v == filters_mod.NULL else ""}>{escape(labels.get(v, v))}</span></label>'
        for v in listed
    )
    if choices.more:
        note = "more values — keep typing" if query else "more values — search to narrow"
        boxes += f'<span class="ff-filter-choices-note">{note}</span>'
    elif not listed:
        note = "no matches" if query else "no values"
        boxes += f'<span class="ff-filter-choices-note">{note}</span>'
    return f'<div class="ff-filter-choices" role="group" aria-label="Values">{boxes}</div>'


def parse_filters(form) -> list[dict]:
    """`{column, op, values}` for each submitted `filter_fields` row. A row with
    no column or no values is skipped — that's an unfilled row, not an error.

    Walked in submission order, which is document order: a `filter_column`
    opens a row and the op and values after it belong to that row. Pairing the
    fields up by position can't work once a row's values are checkboxes — a
    row submits as many `filter_value`s as are ticked, or none.
    """
    rows = []
    for key, raw in form.multi_items():
        if key == "filter_column":
            rows.append({"column": (raw or "").strip(), "op": "in", "values": []})
        elif not rows:
            continue
        elif key == "filter_op":
            rows[-1]["op"] = raw if raw in filters_mod.OPS else "in"
        elif key == "filter_values":
            rows[-1]["values"] += [s.strip() for s in (raw or "").split(",") if s.strip()]
        elif key == "filter_value":                    # a ticked checkbox
            rows[-1]["values"].append(raw)
        elif key in ("filter_from", "filter_to", "filter_zone"):     # a date picker
            rows[-1][key] = (raw or "").strip()
        elif key in ("filter_low", "filter_high"):    # a number range
            rows[-1][key] = (raw or "").strip()
    for row in rows:
        first, last = row.pop("filter_from", ""), row.pop("filter_to", "")
        picked = date_range.picked_zone(row.pop("filter_zone", ""))
        if first and last:
            # A date alone is that day's first minute, or its last for the end.
            zone = picked or when.zone()
            row["values"] = [date_range.complete(first, zone, False), date_range.complete(last, zone, True)]
            # A zone picked (not Auto) stays with the filter, and the link.
            if picked:
                row["zone"] = picked
        # Both ends inclusive on numbers, so taken as typed.
        low, high = row.pop("filter_low", ""), row.pop("filter_high", "")
        if low and high and _is_number(low) and _is_number(high):
            row["values"] = [low, high]
        # Unknown (a dictionary's) was ticked as text: saved as null.
        row["values"] = [None if v == filters_mod.NULL else v for v in row["values"]]
    return [r for r in rows if r["column"] and r["values"]]


class FilterListParam(Param):
    """The full filter builder: zero or more `{column, op, values}` rows. Rows
    are added/removed client-side; each row is `filter_fields` plus a remove
    button."""
    kind = "filters"
    reads = "filters"

    def _row(self, columns, column="", op="in", values=(), choices=None, types=None, extent=None, zone="",
             texts=None) -> str:
        return (
            '<div class="ff-filter-row">'
            f'{filter_fields(columns, column, op, values, choices, types=types, extent=extent, zone=zone, texts=texts)}'
            '<button type="button" class="ff-filter-del" title="Remove filter"'
            f' aria-label="Remove filter">{icon("close")}</button>'
            '</div>'
        )

    def render(self, value, ctx: ParamContext) -> str:
        rows = []
        columns = with_levels(ctx.columns, ctx.column_types)
        for f in (value or []):
            column = f.get("column", "")
            choices = ctx.column_values(column) if ctx.column_values and column else None
            op = f.get("op", "in")
            extent = (
                ctx.column_extent(column)
                if ctx.column_extent and op == "between" and ctx.column_types.get(column) == NUMBER_KIND
                else None
            )
            rows.append(self._row(
                columns, column, op, f.get("values", []), choices, ctx.column_types, extent,
                f.get("zone", ""), ctx.column_texts,
            ))
        template = self._row(columns, types=ctx.column_types, texts=ctx.column_texts)  # cloned by the add button
        return self._wrap(
            f'<div class="ff-filters">'
            f'<div class="ff-filter-rows">{"".join(rows)}</div>'
            '<button type="button" class="ff-filter-add" title="Add a filter"'
            f' aria-label="Add a filter">{icon("plus")}</button>'
            f'<template class="ff-filter-tpl">{template}</template>'
            f'</div>'
        )

    def parse(self, form):
        return parse_filters(form)

    def to_yaml(self, value):
        return value or []  # empty list is dropped by the emitter


# --- what a chart reads ------------------------------------------------------------


def columns_read(params: list, values: dict, calcs=None) -> set[str] | None:
    """The column names a chart with `params` and these `values` reads from its
    dataset (column calcs count — they're columns once attached), or None for
    every column (a list of columns left empty, with no calcs: a raw table).
    `calcs` is the dataset's CalcSet; an inline calc (a dict, standalone use)
    brings its own."""
    names: set[str] = set()
    every = False
    has_calcs = False
    for p in params:
        value = values.get(p.name)
        # A level (`product.group_name`) is read through its column.
        if p.reads == "column":
            if value:
                names.add(str(value).partition(".")[0])
        elif p.reads == "columns":
            if value:
                names.update(str(v).partition(".")[0] for v in value)
            else:
                every = True
        elif p.reads in ("calc", "calcs"):
            keys = value if p.reads == "calcs" else [value]
            for key in keys or []:
                if key in (None, ""):
                    continue
                has_calcs = True
                names |= _calc_columns(calcs, key)
        elif p.reads == "filters":
            # A level (`city.region`) is read through its column.
            names |= {f.column.partition(".")[0] for f in filters_mod.normalize(value)}
        elif p.reads != "none":
            raise ValueError(f"param {p.name!r}: unknown reads {p.reads!r}")
    return None if every and not has_calcs else names


def _calc_columns(calcs, key) -> set[str]:
    if isinstance(key, dict):                      # an inline calc, standalone
        calcs, key = calcs_mod.single(key)
    if calcs is None or key not in calcs:
        return set()                               # unknown: its own error says so
    return calcs.columns_of(key)
