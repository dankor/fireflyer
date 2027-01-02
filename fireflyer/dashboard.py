import copy
import re
from functools import cache, lru_cache
from html import escape
from urllib.parse import quote, unquote
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import jinja2
import polars as pl
import yaml

from fireflyer import filters as filters_mod
from fireflyer import calcs as calcs_mod
from fireflyer import column_map
from fireflyer import date_range
from fireflyer import dictionaries
from fireflyer import groups
from fireflyer import inline_data
from fireflyer import period
from fireflyer import when
from fireflyer.params import DICT_KIND, TREE_KIND, FILTER_OPS, OP_WORDS, column_type, filter_fields, type_glyph
from fireflyer import scan as scan_mod
from fireflyer.scan import NoAccess, missing_column_text, scan
from fireflyer.chart.bar.chart import Bar
from fireflyer.chart.heat.chart import Heat
from fireflyer.chart.map.chart import Map
from fireflyer.chart.number.chart import Number
from fireflyer.chart.pie.chart import Pie
from fireflyer.chart.table.chart import Table

# 1 height unit in the layout DSL maps to this many CSS pixels.
HEIGHT_UNIT_PX = 8

# `type:` value in chart configs maps to the chart's Python class.
CHART_TYPES: dict[str, type] = {
    "table": Table, "pie": Pie, "bar": Bar, "heat": Heat, "map": Map, "number": Number,
}

# Endpoint and target used by chart-level crossfilter clicks (pie slices today).
# Kept here, not in chart code, so charts stay unaware of dashboard wiring.
CROSSFILTER_ENDPOINT = "/dashboard"
CROSSFILTER_TARGET = "#fireflyer-dashboard"
CROSSFILTER_INCLUDE = "#fireflyer-dashboard input[type=hidden]"

# A chart's own grain/window controls change only that chart, so they re-render
# just their cell instead of the whole dashboard. (Crossfilter still goes wide —
# it changes every chart's data.) `closest` lets the chart address its cell
# without knowing an id.
CELL_ENDPOINT = "/dashboard/cell"
CELL_TARGET = "closest .fireflyer-dashboard-cell"

# The page-level grain state, wrapped so a cell-scoped response can rewrite it
# out-of-band — see `grain_state_html`.
GRAIN_STATE_ID = "ff-grain-state"
# The same for what each tree table has open (`chart/table/tree.py`).
TREE_STATE_ID = "ff-tree-state"


def grain_state_html(tokens: list[str]) -> str:
    """The dashboard's grain hidden inputs as an **out-of-band** swap.

    A chart-local re-render replaces only its own cell, so the page-level state
    it just changed has to be written back separately — otherwise the next
    request would still carry the old token and undo the change."""
    inputs = "".join(
        f'<input type="hidden" name="grain" value="{escape(tok, quote=True)}">'
        for tok in tokens
    )
    return f'<span id="{GRAIN_STATE_ID}" hx-swap-oob="true">{inputs}</span>'


def tree_state_html(tokens: list[str]) -> str:
    """The dashboard's tree hidden inputs as an out-of-band swap, as
    `grain_state_html`: a + / − re-renders only its own cell."""
    inputs = "".join(
        f'<input type="hidden" name="tree" value="{escape(tok, quote=True)}">'
        for tok in tokens
    )
    return f'<span id="{TREE_STATE_ID}" hx-swap-oob="true">{inputs}</span>'


# The open tabs — the dashboard's and each switch's — as the page keeps them:
# a hidden input, and the URL after `#` (`#Detail#Orders#Pie`, each name
# encoded). Wrapped so a switch's own response can rewrite it out-of-band.
OPEN_STATE_ID = "ff-open-state"
SWITCH_ENDPOINT = "/dashboard/switch"


# The chart in full screen (`full`, its id) and the viewer's rows or bars a
# page there (`per`), as the page keeps them: two hidden inputs, and the URL
# (`?full=orders&per=50`). Wrapped so a cell's own response can rewrite them
# out-of-band. `per` is at most PER_MAX, a table's most rows.
FULL_STATE_ID = "ff-full-state"
PER_MAX = 1000


def parse_per(text) -> int | None:
    """The viewer's rows or bars a page, from a form or a link: None when it
    is not a whole number from 0 to PER_MAX."""
    text = str(text or "").strip()
    return int(text) if text.isdigit() and int(text) <= PER_MAX else None


def full_state_html(full: str, per: int | None) -> str:
    """The page's full-screen state as an out-of-band swap, as `open_state_html`:
    what the full-screen button and the page-size field get back."""
    inputs = (
        f'<input type="hidden" name="full" value="{escape(full, quote=True)}">'
        f'<input type="hidden" name="per" value="{"" if per is None else per}">'
    )
    return f'<span id="{FULL_STATE_ID}" hx-swap-oob="true">{inputs}</span>'


def parse_open(text: str) -> list[str]:
    """The tab names of an open state, `#Detail#Orders` -> ["Detail", "Orders"]."""
    return [unquote(part) for part in (text or "").split("#") if part]


def open_text(names: list[str]) -> str:
    return "".join("#" + quote(name, safe="") for name in names)


def open_state_html(text: str) -> str:
    """The page's open tabs as an out-of-band swap, as `tree_state_html`: what
    a click on a switch's tab gets back (the tab itself shows by CSS)."""
    value = escape(text, quote=True)
    return f'<span id="{OPEN_STATE_ID}" hx-swap-oob="true"><input type="hidden" name="open" value="{value}"></span>'


def switch_css(count: int) -> str:
    """The CSS that shows a switch's open tab: the pane, and the tab's look,
    of the checked radio — one rule a tab, up to `count`, the most tabs a
    switch of the page has. A radio a tab, so no script (dashboard.css has
    the rest)."""
    if not count:
        return ""
    radio = '.fireflyer-switch > .fireflyer-switch-radio[data-tab="{n}"]:checked'
    panes = ", ".join(f'{radio} ~ .fireflyer-switch-body > .fireflyer-switch-pane[data-tab="{n}"]'
                      .format(n=n) for n in range(count))
    tabs = ", ".join(f'{radio} ~ .fireflyer-switch-bar .fireflyer-switch-tab[data-switch-tab="{n}"]'
                     .format(n=n) for n in range(count))
    return (f"\n{panes} {{ display: block; }}"
            f"\n{tabs} {{ color: var(--ff-accent); border-bottom-color: var(--ff-accent); background: transparent; }}\n")


def _open_index(names: list[str], tabs: list) -> int:
    """The tab of `tabs` that `names` opens — the first one it names — else the
    first tab. A name of another switch's tab does nothing here."""
    return next((i for i, tab in enumerate(tabs) if tab.name in names), 0)


def _with_open(names: list[str], tabs: list, index: int) -> list[str]:
    """`names` with tab `index` of `tabs` open: the other names of these tabs go;
    the first tab is open with no name, so a link stays short."""
    own = {tab.name for tab in tabs}
    kept = [name for name in names if name not in own]
    return kept + [tabs[index].name] if index > 0 else kept


def _emitters(cf_tokens: list[str]) -> set[str]:
    """The charts whose clicks filter the page."""
    return {e for e, _ in filters_mod.by_emitter(cf_tokens) if e != filters_mod.GLOBAL}


def set_chart_token(tokens: list[str], token: str) -> list[str]:
    """Apply one `"<chart id>|<view>"` to the token list, replacing any
    previous one for that chart. A bare `"by_day|"` drops the entry. A bar's
    view is `<grain>[|<offset>]` — empty puts it back on its automatic grain
    and default window; a tree table's is what it has open (`tree_for`).

    One token carries both parts because they're one idea — how *this viewer* is
    looking at this chart's time axis right now. It lives beside the crossfilter
    tokens (hidden inputs on the dashboard, same round-trip) rather than in the
    YAML, which is the dashboard's definition and shared by everyone."""
    cid, _, rest = token.partition("|")
    kept = [t for t in tokens if t.partition("|")[0] != cid]
    return kept + [token] if rest else kept


def first_pages(tokens: list[str], keep: str = "") -> list[str]:
    """The view tokens after a filter change: each chart back on its first
    page (a date axis on its most recent window), its grain kept. A filter
    changes what the pages hold, so a page number would point at other bars.
    `keep`, the chart whose own click it was, stays where it is: the bar the
    viewer clicked (and lit) stays in view."""
    kept = []
    for token in tokens:
        cid, _, rest = token.partition("|")
        grain = rest.partition("|")[0]
        if cid == keep:
            kept.append(token)
        elif grain:
            kept.append(f"{cid}|{grain}")
    return kept


def tree_for(tokens: list[str], cid: str) -> str:
    """What tree table `cid` has open — the state its controls post
    (`tree.State`), "" for its default."""
    for token in tokens:
        owner, _, rest = token.partition("|")
        if owner == cid:
            return rest
    return ""


def view_for(tokens: list[str], cid: str) -> tuple[str, int | None]:
    """`(grain, window offset)` for a chart. An empty grain means automatic; a
    None offset means the default window (the most recent bars). Either part can
    be set without the other — moving the window keeps an automatic grain."""
    for token in tokens:
        owner, _, rest = token.partition("|")
        if owner == cid:
            grain, _, offset = rest.partition("|")
            return grain, int(offset) if offset.isdigit() else None
    return "", None


_DIR = Path(__file__).parent
_CSS = (_DIR / "dashboard.css").read_text()
_TEMPLATE = jinja2.Template(
    (_DIR / "dashboard.html").read_text(),
    autoescape=True,
)
# The async serving path emits a skeleton (cell placeholders that hx-trigger
# on load) instead of pre-rendering every chart in one request. Each cell's
# placeholder POSTs to /dashboard/cell, which returns the per-cell template
# below. to_html() keeps using the full template for _repr_html_/tests.
_SKELETON_TEMPLATE = jinja2.Template(
    (_DIR / "skeleton.html").read_text(),
    autoescape=True,
)
_CELL_TEMPLATE = jinja2.Template(
    (_DIR / "cell.html").read_text(),
    autoescape=True,
)
# The filter badge + panel, shared by both serving paths above.
_FILTER_PANEL_TEMPLATE = jinja2.Template(
    (_DIR / "filter_panel.html").read_text(),
    autoescape=True,
)
# The panel's bottom row (add / edit a global filter), also re-rendered alone.
_FILTER_ADD_TEMPLATE = jinja2.Template(
    (_DIR / "filter_add.html").read_text(),
    autoescape=True,
)
# Loads a global filter into a panel's bottom row for editing (or, with no
# filter, puts back a blank row).
FILTER_EDIT_ENDPOINT = "/filter/edit"


def filter_form_id(cid: str) -> str:
    """The id of a chart's panel form — what the edit / cancel buttons target."""
    return f"ff-add-{cid}"


def filter_add_body(cid: str, dataset: str, fields: str, replace: str = "", row: str = "", taken=()) -> str:
    """The panel's bottom row: `fields` (from `params.filter_fields`), then +;
    or, with `replace` (the global filter's token being edited), ✓ and ✕ —
    `row`, its row in the panel, is then hidden (`filter_panel.html`).
    `taken`: the columns with a global filter, which a blank row leaves out."""
    return _FILTER_ADD_TEMPLATE.render(
        fields=fields,
        replace=replace,
        row=row,
        taken=",".join(taken),
        cid=cid,
        dataset=dataset,
        form_id=filter_form_id(cid),
        edit_endpoint=FILTER_EDIT_ENDPOINT,
    )

_ROW_HEIGHT_RE = re.compile(r"^@(\d+(?:\.\d+)?)$")
# A widget token is `<chart_id>` or `<chart_id>:<width>`. The width is optional
# and defaults to 1. A bare id whose chart also sits directly above **inherits**
# that chart's size and spans down (see `_resolve_group`); any other cell fills
# the leftover space.
_WIDGET_RE = re.compile(r"^([A-Za-z_][\w-]*)(?::(\d+(?:\.\d+)?))?$")


# Explicit theme override for a render. `None`/`"auto"` emit no attribute, so the
# output follows the viewer's OS preference (prefers-color-scheme); `"dark"` or
# `"light"` stamp `data-ff-theme` on the dashboard root to force one palette.
_THEMES = ("dark", "light")


def _normalize_theme(theme: str | None) -> str:
    return theme if theme in _THEMES else ""


class DashboardError(ValueError):
    """Raised for any invalid dashboard YAML — message is shown to the user."""


@dataclass
class _Row:
    height: float
    # (chart_id, width) — width is None for a bare token (inherit-if-above, else 1).
    cells: list[tuple[str, float | None]]
    # 0-based position among row-arrays in the `layout:` list. The editor's
    # resize handles use this to find which `@<height>` token to rewrite.
    ordinal: int = -1


@dataclass
class _Header:
    text: str


@dataclass
class _Separator:
    pass


@dataclass
class _Tab:
    """One named tab: a section of the layout. A dashboard is either a flat list
    of items (`tabs is None`) or a list of these. A tab owns a run of layout
    items; its `items` are already grouped `_RowGroup`/`_Header`/`_Separator`."""
    name: str
    items: list


@dataclass
class _Switch:
    """Tabs inside the layout: a mapping of tab name -> layout list, written as
    one item of a layout list. Only the open tab shows. `index` is the switch's
    place among the dashboard's switches, in document order — what the editor
    and the page's state address it by."""
    tabs: list[_Tab]
    index: int = -1


@dataclass
class _ChartConfig:
    """Validated chart config; instantiated per render so crossfilters can merge in."""
    cls: type
    kwargs: dict


@dataclass
class _Placement:
    """One chart slot inside a `_RowGroup` grid."""
    chart_id: str
    grid_column: str        # CSS grid-column, e.g. "1" or "1 / span 2"
    grid_row: str           # CSS grid-row value, e.g. "1" or "1 / span 2"


@dataclass
class _RowGroup:
    """One or more consecutive rows with identical column structure rendered
    as a single CSS grid. Merged charts (same id repeated at the same slot)
    become a single placement with `row_span > 1`."""
    columns_css: str        # e.g. "60fr 40fr"
    rows_css: str           # e.g. "320px 240px"
    placements: list[_Placement]
    # One entry per grid track, in order: (yaml_row_ordinal, height_units).
    # Drives the editor's resize handles — each track maps to one `@<height>`.
    tracks: list[tuple[int, float]] = field(default_factory=list)


@dataclass
class Dashboard:
    chart_configs: dict[str, _ChartConfig]
    # Calcs, keyed by dataset name -> CalcSet. Parsed from the top-level
    # `calcs:` block; a chart resolves its `calc:` within its dataset's set.
    calc_sets: dict[str, Any] = field(default_factory=dict)
    items: list[Any] = field(default_factory=list)
    # None for a flat (list-form) dashboard; a list of `_Tab` when the
    # `layout:` section is a mapping of tab name -> layout list.
    tabs: list[_Tab] | None = None
    yaml_source: str = ""
    # Optional top-level `name:` — the dashboard's display name, part of the
    # definition (not portal metadata). Portal lists dashboards by it; local
    # mode just carries it. Empty when the key is absent.
    name: str = ""
    # Optional top-level `description:` — what the dashboard is for, shown as an
    # info icon beside its name in the editor and the dashboards list.
    description: str = ""
    # Optional top-level `filters:` — the **defaults**: global filters a link
    # with no filters (`f`) opens with. A viewer changes and removes them as
    # any global filter; in edit mode the global filters are these.
    default_filters: list = field(default_factory=list)
    # Optional top-level `zone:` — the business zone: the charts and the
    # relative filters use it unless the link has its own (`z`). "" for
    # none: the viewer's browser's.
    zone: str = ""

    # Dataset resolver: name -> (uri, storage_options). Set by `from_yaml` from
    # the `datasets` argument (a DatasetStore or a callable); None means a
    # chart's `dataset` is a Parquet path/URI directly. Not a dataclass field.
    _resolve = None
    # `store.get(name) -> Dataset | None` when a real DatasetStore was passed,
    # for the "last updated" the cell's filter panel shows. A bare resolver
    # callable (standalone, tests) has no metadata, so this stays None.
    _dataset_meta = None
    # Names the dashboard defines inline; those have no separate update time.
    _inline_names = frozenset()
    # Inline datasets' descriptions (the longer `{description, csv}` form).
    _inline_descriptions = {}
    # Rendering as a role (`as_role`): dataset -> the role's filters on it
    # (empty: full access); a managed dataset not listed is out of its reach.
    # None renders unrestricted.
    _access = None
    _role_name = ""
    # The dashboard's group, and how it names a dataset reference — so a
    # `lookup()` in a dataset's mapping or a calc finds its dictionary.
    _home = ""
    _normalize = None

    @classmethod
    def from_yaml(cls, text: str, datasets=None) -> "Dashboard":
        """Parse a dashboard. `datasets` resolves chart dataset *names* to their
        stored Parquet — a `DatasetStore` (uses `.source`) or a
        `name -> (uri, storage_options)` callable. Omitted (validation-only or
        standalone), a chart's `dataset` is taken as a Parquet path/URI."""
        try:
            config, repeated_tab = read_yaml(text)
        except yaml.YAMLError as exc:
            raise DashboardError(f"invalid YAML: {exc}") from exc

        if not isinstance(config, dict):
            raise DashboardError(
                "top-level must be a mapping with keys: name, charts, layout"
            )
        for key in ("charts", "layout", "name"):
            if key not in config:
                raise DashboardError(f"missing top-level key: {key!r}")

        name = config["name"]
        if not isinstance(name, str) or not name.strip():
            raise DashboardError("top-level `name` must be a non-empty string")
        description = _description(config.get("description"), "top-level `description`")
        try:
            default_filters = filters_mod.normalize(config.get("filters"))
        except filters_mod.FilterError as exc:
            raise DashboardError(f"top-level `filters`: {exc}") from exc
        zone = config.get("zone") or ""
        if zone and not (isinstance(zone, str) and when.zone_info(zone)):
            raise DashboardError(f"top-level `zone`: {zone!r} is not a time zone — write one such as Europe/Kyiv")

        try:
            inline = inline_data.parse_block(config.get("datasets"))
        except inline_data.InlineDataError as exc:
            raise DashboardError(str(exc)) from exc
        resolve = _resolver_from(datasets, inline)
        chart_configs = _parse_charts(config["charts"])
        try:
            calc_sets = calcs_mod.parse_block(config.get("calcs"))
        except calcs_mod.CalcError as exc:
            raise DashboardError(str(exc)) from exc
        calc_sets = _normal_refs(chart_configs, calc_sets, datasets, inline)
        _validate_calc_refs(chart_configs, calc_sets)

        if repeated_tab is not None:
            raise DashboardError(f"layout: the tab {repeated_tab!r} is there more than once")
        raw_layout = config["layout"]
        if isinstance(raw_layout, dict):
            tabs = _parse_tabs(raw_layout, chart_configs)
            # A chart resolves to exactly one placement across the whole
            # dashboard (span-aware), so the move machinery — which pulls a
            # chart from every row it's in — stays sound across tabs.
            _validate_unique_placements([g for t in tabs for g in t.items])
            dash = cls(chart_configs=chart_configs, calc_sets=calc_sets,
                       tabs=tabs, yaml_source=text, name=name, description=description)
        else:
            items = _parse_layout(raw_layout, chart_configs)
            _validate_unique_placements(items)
            dash = cls(chart_configs=chart_configs, calc_sets=calc_sets,
                       items=items, yaml_source=text, name=name, description=description)
        dash.default_filters = default_filters
        dash.zone = zone
        dash._resolve = resolve
        dash._home = getattr(datasets, "home", "") or ""
        dash._normalize = getattr(datasets, "normalize", None)
        dash._inline_names = frozenset(inline)
        dash._inline_descriptions = inline_data.descriptions(config.get("datasets"))
        if datasets is not None and hasattr(datasets, "get"):
            dash._dataset_meta = datasets.get
        return dash

    def default_tokens(self) -> list[str]:
        """The defaults as the page state holds them: global filter tokens."""
        return [filters_mod.global_token(f.column, f.op, f.values, f.zone) for f in self.default_filters]

    def tokens_of(self, state: str | None) -> list[str]:
        """The page's filters from the link's `f`: the defaults when the link
        has none (None), else what it says (`-`: none at all)."""
        return self.default_tokens() if state is None else filters_mod.decode_state(state)

    def state_of(self, tokens: list[str]) -> str | None:
        """The link's `f` for `tokens`: None (no `f`) when they are the
        defaults, `-` when there are none but the dashboard has defaults —
        else a reload would bring the defaults back."""
        if sorted(tokens) == sorted(self.default_tokens()):
            return None
        return filters_mod.encode_state(tokens) or filters_mod.NO_FILTERS

    @staticmethod
    def dataset_names(text: str, group: str = "") -> set[str]:
        """The **managed** dataset names a dashboard references (its charts'
        `dataset:` values). Best-effort — empty set if the YAML doesn't parse.
        Powers the portal's delete-guard and cascade-rename. `group`, the
        dashboard's own: each comes back in its normal form (`groups.normal`),
        bare for that group's, `group:name` for another's.

        Names defined by the dashboard's own inline `datasets:` block are
        excluded: those charts read data carried in the file, so they neither
        pin a stored dataset against deletion nor want renaming when one moves.
        """
        try:
            dash = Dashboard.from_yaml(text, datasets=_Normalizer(group) if group else None)
            inline = inline_data.parse_block(read_yaml(text)[0].get("datasets"))
        except (DashboardError, inline_data.InlineDataError, AttributeError,
                yaml.YAMLError):
            return set()
        names = {
            cfg.kwargs.get("dataset")
            for cfg in dash.chart_configs.values()
            if cfg.kwargs.get("dataset") and cfg.kwargs["dataset"] not in inline
        }
        # A dictionary its calcs `lookup()` is read too, so it's held as well.
        for calc_set in dash.calc_sets.values():
            for ref in (found.dictionary for found in calc_set.lookups().values()):
                if ref not in inline:
                    names.add(groups.normal(ref, group) if group else ref)
        return names

    @staticmethod
    def uses(text: str, group: str = "") -> list[tuple[str, str]]:
        """What this dashboard reads, as `(dataset, column)` pairs — what the
        dashboard stores index on save, so the datasets/dashboards overviews
        needn't parse every dashboard to draw. Per managed dataset one `(name,
        "")` for the dataset itself, then a pair per column its charts read, or
        `(name, "*")` when one reads every column (a raw table). Names in their
        normal form for `group`, as `dataset_names` gives them."""
        out: list[tuple[str, str]] = []
        for dataset in sorted(Dashboard.dataset_names(text, group)):
            columns = Dashboard.columns_used(text, dataset, group)
            out.append((dataset, ""))
            out += [(dataset, "*")] if columns is None else [(dataset, c) for c in sorted(columns)]
        return out

    @staticmethod
    def columns_used(text: str, dataset: str, group: str = "") -> set[str] | None:
        """The columns of managed `dataset` this dashboard's charts read — from
        what each chart's params declare (`params.columns_read`, the same set the
        chart is handed, so it's exact), with column calcs traced to the dataset
        columns behind them. None when a chart reads every column (a raw table);
        empty when no chart uses the dataset."""
        from fireflyer.params import columns_read

        if dataset not in Dashboard.dataset_names(text, group):
            return set()
        dash = Dashboard.from_yaml(text, datasets=_Normalizer(group) if group else None)
        calcs = dash.calc_sets.get(dataset)
        used: set[str] = set()
        for cfg in dash.chart_configs.values():
            if cfg.kwargs.get("dataset") != dataset:
                continue
            names = columns_read(cfg.cls.PARAMS, cfg.kwargs, calcs)
            if names is None:
                return None
            used |= calcs.dataset_columns(names) if calcs is not None else names
        return used

    def as_role(self, name: str, grants: dict[str, list]) -> "Dashboard":
        """Render as role `name` sees it: `grants` (dataset -> filters, `[]` for
        full access) narrow each chart's rows, and a chart on a managed dataset
        the role can't read shows that instead of its data. Inline data is the
        dashboard's own, so it's never restricted."""
        self._access = {d: filters_mod.normalize(fs) for d, fs in grants.items()}
        self._role_name = name
        return self

    def _role_filters(self, dataset: str) -> list[filters_mod.Filter] | None:
        """The role's filters on `dataset` — [] when unrestricted — or None when
        the role can't read it."""
        if self._access is None or dataset in self._inline_names:
            return []
        return self._access.get(dataset)

    def _tab_context(self, active_tab: int, emitters: set[str] = frozenset()):
        """(tabs_meta | None, clamped_active, active_items).

        `tabs_meta` is a list of `{name, index, flagged}` for the tab bar, or
        None for a flat dashboard; a tab is `flagged` when a chart in it, not
        on the screen, filters the page. `active_items` are the grouped items to
        render — the active tab's, or the whole flat list."""
        if self.tabs is None:
            return None, 0, self.items
        active = active_tab if 0 <= active_tab < len(self.tabs) else 0
        meta = [
            {"name": t.name, "index": i, "flagged": i != active and bool(_chart_ids(t.items) & emitters)}
            for i, t in enumerate(self.tabs)
        ]
        return meta, active, self.tabs[active].items

    def open_state(self, active_tab: int | None, open: str = "") -> tuple[int, str]:
        """(the dashboard's open tab, the page's open state). A click on a tab
        of the dashboard gives `active_tab`; a first render — a link — gives
        None, and the state's names choose it."""
        names = parse_open(open)
        if self.tabs is None:
            return 0, open_text(names)
        active = _open_index(names, self.tabs) if active_tab is None else active_tab
        active = active if 0 <= active < len(self.tabs) else 0
        return active, open_text(_with_open(names, self.tabs, active))

    def switch_tab(self, open: str, switch: int, tab: int) -> str:
        """The page's open state after a click on tab `tab` of switch `switch`."""
        found = self._switch(switch)
        if found is None or not 0 <= tab < len(found.tabs):
            return open
        return open_text(_with_open(parse_open(open), found.tabs, tab))

    def _switch(self, index: int) -> "_Switch | None":
        return next((s for s in self._switches() if s.index == index), None)

    def _switches(self) -> list["_Switch"]:
        """Every switch, at any depth."""
        out, stack = [], list(self.items) if self.tabs is None else [i for t in self.tabs for i in t.items]
        while stack:
            item = stack.pop()
            if isinstance(item, _Switch):
                out.append(item)
                stack += [i for t in item.tabs for i in t.items]
        return out

    def _most_switch_tabs(self) -> int:
        return max((len(s.tabs) for s in self._switches()), default=0)

    def row_groups(self) -> list:
        """Every row group, in every tab and switch, in document order."""
        tabs = [self.items] if self.tabs is None else [t.items for t in self.tabs]
        return [group for items in tabs for group in _row_groups(items)]

    def to_html(
        self,
        cf_tokens: list[str] | None = None,
        active_tab: int = 0,
        theme: str | None = None,
        grain_tokens: list[str] | None = None,
        tree_tokens: list[str] | None = None,
    ) -> str:
        """The whole dashboard in one page, every chart drawn, in the
        dashboard's `zone:` (else UTC). No `cf_tokens` (None) draws the
        defaults (`filters:`)."""
        with when.dashboard_zone(self.zone):
            return self._page(cf_tokens, active_tab, theme, grain_tokens, tree_tokens)

    def _page(self, cf_tokens, active_tab, theme, grain_tokens, tree_tokens) -> str:
        cf_tokens = self.default_tokens() if cf_tokens is None else list(cf_tokens)
        grain_tokens = list(grain_tokens or [])
        tree_tokens = list(tree_tokens or [])
        emitters = _emitters(cf_tokens)
        tabs_meta, active_tab, items = self._tab_context(active_tab, emitters)
        rendered = [
            self._render_item(item, cf_tokens, grain_tokens, tree_tokens, emitters) for item in items
        ]
        return _TEMPLATE.render(
            css=_CSS,
            switch_css=switch_css(self._most_switch_tabs()),
            items=rendered,
            tabs=tabs_meta,
            active_tab=active_tab,
            yaml_source=self.yaml_source,
            cf_tokens=cf_tokens,
            grain_tokens=grain_tokens,
            tree_tokens=tree_tokens,
            ff_theme=_normalize_theme(theme),
        )

    def render_skeleton(
        self,
        cf_tokens: list[str] | None = None,
        editing: bool = False,
        active_tab: int | None = 0,
        theme: str | None = None,
        grain_tokens: list[str] | None = None,
        open_filter: str = "",
        role: str = "",
        user: str = "",
        tree_tokens: list[str] | None = None,
        open: str = "",
        full: str = "",
        per: int | None = None,
    ) -> str:
        """Layout-only render: cells are placeholders that hx-trigger on load.

        Used by /execute and /dashboard so the response is small and charts
        render in parallel via /dashboard/cell. The skeleton still embeds the
        YAML + current cf tokens as hidden inputs; cells include those via
        hx-include when they fetch themselves.

        `editing=True` (set by the web editor) adds a drag handle at the bottom
        of every row track so the user can resize rows; the deployable render
        leaves it off, so handles never ship outside the editor.

        Only the dashboard's open tab is emitted (a click on another re-renders
        the page), but every tab of a switch is, its open one shown by CSS
        (`switch_css`) — so a switch's tab opens with no request for its
        charts. The header/item counters advance across **all** tabs so the
        emitted `before`/`index` values stay document-global, matching how
        `config_edit` scans the YAML. `active_tab` None (a first render, a
        link) opens the dashboard's tab that `open` names.

        `open_filter` names the chart whose filter panel was just used (its +
        or a row's ✕). The whole dashboard re-renders on a filter change, which
        would close the panel under the viewer's pointer; that one cell is asked
        to come back with its panel open. Only in this response — it isn't kept
        as state, so the next click elsewhere doesn't reopen it.

        `role` (a name) — or `user`, viewed through their roles — rides in a
        hidden input so each cell is rendered as that role sees it (`as_role`,
        applied by the route) — the editor's view-as picker.

        `full` names the chart in full screen, and `per` the viewer's rows or
        bars a page there: hidden inputs, so each cell request carries them
        (`render_cell`). That chart's placeholder is in full screen already.
        """
        cf_tokens = list(cf_tokens or [])
        grain_tokens = list(grain_tokens or [])
        emitters = _emitters(cf_tokens)
        active_tab, open = self.open_state(active_tab, open)
        tabs_meta, active_tab, _ = self._tab_context(active_tab, emitters)
        walk = _SkeletonWalk(self, parse_open(open), emitters)
        if self.tabs is None:
            items, _ = walk.items(self.items, show=True)
            end_before = "end"
        else:
            for ti, tab in enumerate(self.tabs):
                shown, last = walk.items(tab.items, show=ti == active_tab)
                if ti == active_tab:
                    items = shown
                    # The active tab's trailing "+" strip appends below its last
                    # item — `after:<that item>`, not the next item's index:
                    # that names the top of the *next* tab, below its key, and
                    # the new row would land there (see config_edit._gap_line).
                    # The last tab just appends ("end").
                    end_before = f"after:{last}" if ti < len(self.tabs) - 1 else "end"
        return _SKELETON_TEMPLATE.render(
            css=_CSS,
            switch_css=switch_css(self._most_switch_tabs()),
            items=items,
            tabs=tabs_meta,
            active_tab=active_tab,
            end_before=end_before,
            open=open,
            yaml_source=self.yaml_source,
            cf_tokens=cf_tokens,
            grain_tokens=grain_tokens,
            tree_tokens=list(tree_tokens or []),
            editing=editing,
            open_filter=open_filter,
            role=role,
            user=user,
            switch_endpoint=SWITCH_ENDPOINT,
            full=full,
            per="" if per is None else per,
            ff_theme=_normalize_theme(theme),
        )

    @scan_mod.one_render()
    def render_cell(
        self,
        cid: str,
        cf_tokens: list[str] | None = None,
        col: str = "1",
        row: str = "1",
        editing: bool = False,
        grain_tokens: list[str] | None = None,
        legend_page: int = 0,
        table_page: int = 1,
        table_query: str = "",
        open_filter: bool = False,
        tree_tokens: list[str] | None = None,
        full: str = "",
        per: int | None = None,
    ) -> str:
        """Render a single dashboard cell (indicator + chart). Used by
        /dashboard/cell — the response replaces the placeholder in place.

        `full` names the chart in full screen. If it is this one, the cell is
        drawn in full screen, with its button to close it, and `per` (the
        viewer's rows or bars a page) replaces a table's or a bar chart's
        `pagination`.

        `col` / `row` are CSS grid placement values threaded through from the
        skeleton's hx-vals so the rendered cell lands in the same grid slot
        (including merged spans like `"1 / span 2"`)."""
        cf_tokens = list(cf_tokens or [])
        if cid not in self.chart_configs:
            raise DashboardError(f"unknown chart {cid!r}")
        result = self._render_chart(
            cid, cf_tokens, list(grain_tokens or []),
            col=col, row=row, legend_page=legend_page,
            table_page=table_page, table_query=table_query,
            open_filter=open_filter, table_tree=tree_for(list(tree_tokens or []), cid),
            full=bool(full) and full == cid, per=per,
        )
        return _CELL_TEMPLATE.render(
            chart_html=result["html"],
            panel=result["panel"],
            col=col,
            row=row,
            editing=editing,
            cid=cid,
            filtering=cid in _emitters(cf_tokens),
            is_full=bool(full) and full == cid,
            cell_endpoint=CELL_ENDPOINT,
            cell_target=CELL_TARGET,
            include=CROSSFILTER_INCLUDE,
        )

    def _repr_html_(self) -> str:
        return self.to_html()

    def __str__(self) -> str:
        return self.to_html()

    def _render_item(self, item, cf_tokens: list[str], grain_tokens: list[str], tree_tokens=(),
                     emitters: set[str] = frozenset()) -> dict:
        if isinstance(item, _Header):
            return {"kind": "header", "text": item.text}
        if isinstance(item, _Separator):
            return {"kind": "separator"}
        if isinstance(item, _Switch):
            return {
                "kind": "switch",
                "index": item.index,
                "tabs": [
                    {"name": tab.name, "index": i, "open": i == 0,
                     "flagged": bool(_chart_ids(tab.items) & emitters),
                     "items": [self._render_item(sub, cf_tokens, grain_tokens, tree_tokens, emitters)
                               for sub in tab.items]}
                    for i, tab in enumerate(item.tabs)
                ],
            }
        # _RowGroup
        return {
            "kind": "row",
            "columns_css": item.columns_css,
            "rows_css": item.rows_css,
            "cells": [
                {
                    "grid_column": p.grid_column,
                    "grid_row": p.grid_row,
                    "filtering": p.chart_id in emitters,
                    **self._render_chart(
                        p.chart_id, cf_tokens, grain_tokens,
                        col=p.grid_column, row=p.grid_row,
                        table_tree=tree_for(list(tree_tokens), p.chart_id),
                    ),
                }
                for p in item.placements
            ],
        }

    def _render_skeleton_item(self, item, emitters: set[str] = frozenset()) -> dict:
        if isinstance(item, _Header):
            return {"kind": "header", "text": item.text}
        if isinstance(item, _Separator):
            return {"kind": "separator"}
        return {
            "kind": "row",
            "columns_css": item.columns_css,
            "rows_css": item.rows_css,
            "cells": [
                {
                    "cid": p.chart_id,
                    "grid_column": p.grid_column,
                    "grid_row": p.grid_row,
                    "filtering": p.chart_id in emitters,
                }
                for p in item.placements
            ],
            # One handle per grid track. `track` is the 1-based CSS grid row the
            # handle sits at the bottom of; `ordinal` is the YAML row it edits.
            "tracks": [
                {"track": i + 1, "ordinal": ordinal, "units": units}
                for i, (ordinal, units) in enumerate(item.tracks)
            ],
            # Column resize: a vertical handle sits on each interior column
            # boundary, spanning every track. `ordinals` are all YAML rows in
            # the group (they share one column structure, so a width drag must
            # rewrite each of them); `col_count` drives how many handles.
            "ordinals": ",".join(str(o) for o, _ in item.tracks),
            "col_count": len(item.columns_css.split()),
        }

    def _filter_rows(self, cid, cf_tokens, declared, types, labels, role=(), dicts=None):
        """One row per filter in play for this chart: **who set it**, then what
        it says. A viewer looking at a narrowed chart needs to know which chart
        to go and click to undo it, which the old two-section list never said.

        Four sources, distinguished because they behave differently: one
        declared in the YAML is part of the definition and cannot be removed
        here; a global quick filter was typed into a panel; a filter *this*
        chart emits narrows everyone else (and never itself); one from another
        chart narrows this one. Every row but a declared one carries `remove`,
        the tokens its ✕ drops. `types` is the chart's column types, or None
        when the schema couldn't be read — then nothing is hidden.
        """
        def applies(f):
            return types is None or f.column in types

        def label(f):
            name, description = labels.get(f.column) or (f.column, "")
            return {
                "column": name,
                "column_desc": description,
                "type": type_glyph((types or {}).get(f.column)),
                "op": dict(FILTER_OPS)[f.op],          # =, ≠, ↔
                "op_word": OP_WORDS[f.op],
                # Not "values": Jinja looks up attributes before items, so
                # `r.values` would find `dict.values`, the method. Names, not
                # ids, on a dictionary's column.
                # A range that moves with the clock shows as written
                # (`day-6d – now`), and the days it is today in its title.
                "vals": f.written_text if f.is_relative else dictionaries.values_text(f, dicts or {}),
                # A date range: the zone it is shown in, after the values.
                "zone": f.shown_zone if f.is_dates else "",
                "tip": f.values_text if f.is_relative else "",
            }

        rows = []
        # The role being viewed as, first: what it may see bounds everything.
        # The role's icon and name, as a chart's row shows its type icon and title.
        source = {"name": self._role_name, "glyph": SOURCE_ICONS["access"], "role": "access"}
        rows += [{"source": source, **label(f)} for f in role]
        # Declared next: it is the chart's own definition, always in force.
        for f in declared:
            if applies(f):
                rows.append({"source": _DECLARED_SOURCE, **label(f)})
        defaults = set(self.default_tokens())
        for token, f in filters_mod.global_filters(cf_tokens):
            if applies(f):
                rows.append({
                    "source": _DEFAULT_SOURCE if token in defaults else _GLOBAL_SOURCE,
                    "remove": [token], "edit": token, **label(f),
                })
        for emitter, f in filters_mod.by_emitter(cf_tokens):
            if emitter == filters_mod.GLOBAL:
                continue
            cfg = self.chart_configs.get(emitter)
            source = {
                "name": (cfg.kwargs.get("title") if cfg else "") or emitter,
                "glyph": cfg.cls.ICON if cfg else "",
                "role": "emitter" if emitter == cid else "incoming",
            }
            # A chart is exempt from its own crossfilter, so what it emits is
            # listed whether or not this chart's data has that column.
            if emitter == cid or applies(f):
                remove = filters_mod.tokens_behind(cf_tokens, emitter, f)
                rows.append({"source": source, "remove": remove, **label(f)})
        return rows

    def _filter_panel(
        self, cid, applied, emitted, dataset, rows, types, is_open=False,
        chart_description="", cf_tokens=(), texts=None,
    ) -> str:
        """The cell's filter badge and panel, ending in the + form that adds a
        global quick filter on one of this chart's columns. `is_open` renders it
        already open (see `render_skeleton`'s `open_filter`). Its header has
        two icons for the whole page: drop every filter, and go back to the
        defaults — each shown only when it would change something."""
        defaults = self.default_tokens()
        # A column with a global filter already is edited there, not added again.
        taken = sorted({f.column for _, f in filters_mod.global_filters(cf_tokens)})
        return _FILTER_PANEL_TEMPLATE.render(
            cid=cid,
            can_clear=bool(cf_tokens),
            can_reset=bool(defaults) and sorted(cf_tokens) != sorted(defaults),
            is_open=is_open,
            chart_description=chart_description,
            applied=applied,
            emitted=emitted,
            dataset=dataset,
            rows=rows,
            source_icons=SOURCE_ICONS,
            add_body=filter_add_body(
                cid,
                dataset["name"],
                filter_fields(list(types or {}), types=types, live=dataset["name"], taken=taken, texts=texts),
                taken=taken,
            ),
            taken=",".join(taken),
            form_id=filter_form_id(cid),
            edit_endpoint=FILTER_EDIT_ENDPOINT,
            hx={
                "endpoint": CROSSFILTER_ENDPOINT,
                "target": CROSSFILTER_TARGET,
                "include": CROSSFILTER_INCLUDE,
            },
        )

    def _dataset_info(self, name: str, metadata=None) -> dict:
        """What a cell says about the data behind its chart: which dataset, what
        it holds, and when it last changed. Inline data has no separate update
        time — it changes when the dashboard does — so it is labelled rather
        than dated; its description comes from the YAML, a managed one's from
        the store. Best-effort: an unreadable store costs the date and the
        description, not the render."""
        if name in self._inline_names:
            description = self._inline_descriptions.get(name, "")
            return {"name": name, "updated": "", "updated_iso": "", "inline": True, "description": description}
        updated = updated_iso = description = ""
        metadata = self._dataset_meta if metadata is None else metadata
        if metadata is not None:
            try:
                meta = metadata(name)
                updated_iso = getattr(meta, "updated_at", "") or ""
                # UTC as stored; the editor shows it in the viewer's local time.
                updated = updated_iso.replace("T", " ")[:19] + " UTC" if updated_iso else ""
                description = (getattr(meta, "description", "") or "").strip()
            except Exception:
                updated = updated_iso = description = ""
        return {"name": name, "updated": updated, "updated_iso": updated_iso, "inline": False, "description": description}

    def _column_texts(self, dataset: str, calcs, dicts: dict, metadata=None) -> dict[str, tuple[str, str]]:
        """Column -> `(name, description)` for `dataset` (`column_texts`)."""
        metadata = self._dataset_meta if metadata is None else metadata
        return column_texts(dataset, calcs, dicts, metadata, self._inline_names)

    def _dictionaries(self, dataset: str, calcs, metadata=None, needed=None, resolve=None) -> dict:
        """Column -> its `Dictionary`, for each column of `dataset` that holds a
        dictionary's ids — with its items for the `needed` columns (None:
        every one), its details only for the rest. `NoAccess` when the reader
        can't read one of the `needed` ones (a role with no grant on it): the
        chart then shows a lock. One of another column it can't read is left
        out."""
        metadata = self._dataset_meta if metadata is None else metadata
        resolve = self._resolve if resolve is None else resolve
        lookups = dictionaries.lookups_of(dataset, calcs, metadata, self._home,
                                          self._normalize, self._inline_names)
        if not lookups:
            return {}
        try:
            schema = scan(dataset, resolve, calcs).collect_schema()
        except calcs_mod.CalcError as exc:            # a `lookup()` in the order of before
            raise dictionaries.DictionaryError(str(exc)) from exc
        except Exception:
            schema = None
        return dictionaries.load_all(lookups, resolve, metadata, self._inline_names,
                                     may_read=lambda ref: self._role_filters(ref) is not None, schema=schema,
                                     needed=needed)

    def kept_token(self, token: str) -> str:
        """A token a chart emitted, as the dashboard keeps it: a dictionary's
        name as its id. A chart reads names (`scan_chart`), so its clicks
        carry them; a filter keeps ids, so a name renamed later still selects
        its item. One that can't be translated is kept as it came."""
        cfg = self.chart_configs.get(token.partition("|")[0])
        if cfg is None:
            return token
        dataset = cfg.kwargs["dataset"]
        try:
            # Which columns hold ids is in the details: no items are read.
            dicts = self._dictionaries(dataset, self.calc_sets.get(dataset), needed=set())
        except (NoAccess, dictionaries.DictionaryError):
            return token
        return dictionaries.token_ids(token, dicts)

    def _render_chart(
        self,
        cid: str,
        cf_tokens: list[str],
        grain_tokens: list[str],
        col: str = "1",
        row: str = "1",
        legend_page: int = 0,
        table_page: int = 1,
        table_query: str = "",
        open_filter: bool = False,
        table_tree: str = "",
        full: bool = False,
        per: int | None = None,
    ) -> dict:
        # Re-instantiate every render so merged filters reflect the current
        # crossfilter state. Cheap — chart classes are dataclasses, real work
        # happens in to_html(). Tokens from this chart itself are dropped so
        # the source chart stays unfiltered while showing its own selection.
        cfg = self.chart_configs[cid]
        kwargs = dict(cfg.kwargs)
        # In full screen, the viewer's rows or bars a page (a table, a bar chart).
        if full and per is not None and "pagination" in cfg.cls.__dataclass_fields__:
            kwargs["pagination"] = per
        calcs = self.calc_sets.get(kwargs["dataset"])
        # A render asks for the same datasets' details and sources several
        # times (its own, each dictionary's): find each once. Only for this
        # render, so the next one sees any change.
        metadata = cache(self._dataset_meta) if self._dataset_meta is not None else None
        resolve = cache(self._resolve) if self._resolve is not None else None
        types = _column_types_of(kwargs["dataset"], resolve, calcs)
        role = self._role_filters(kwargs["dataset"])
        if role is None:
            return {"html": _no_access_html(cid, self._role_name,
                                            f"no access to the dataset {kwargs['dataset']}"), "panel": ""}
        # A role filter on a column the data doesn't have would be skipped, as a
        # crossfilter is — which here would show everything. Refuse instead.
        missing = [f.column for f in role if types is not None and f.column not in types]
        if missing:
            return {"html": _no_access_html(cid, self._role_name, missing_column_text(missing[0])), "panel": ""}
        declared = filters_mod.normalize(kwargs.pop("filters", None))
        cross = filters_mod.decode_tokens(cf_tokens, exclude_emitter=cid)
        merged = role + declared + cross
        try:
            every = self._dictionaries(kwargs["dataset"], calcs, metadata,
                                       _dictionary_columns(cfg.cls, kwargs, merged, calcs), resolve)
        except NoAccess as exc:
            return {"html": _no_access_html(cid, self._role_name, str(exc)), "panel": ""}
        except dictionaries.DictionaryError as exc:
            return {"html": _chart_error_html(cid, exc), "panel": ""}
        # The panel's + lists every column, a dictionary's levels too (from its
        # details); the chart and its filters read only the ones it uses.
        types = dictionaries.with_types(types, every, DICT_KIND, TREE_KIND)
        dicts = {column: d for column, d in every.items() if d.frame is not None}
        try:
            # The chart reads a dictionary's names, not its ids: the filters,
            # which keep ids, as names — a level's (`city.region`) too.
            applied_filters = dictionaries.to_names(merged, dicts)
            chart_calcs = dictionaries.calcs_with_names(calcs, dicts)
        except dictionaries.DictionaryError as exc:
            return {"html": _chart_error_html(cid, exc), "panel": ""}
        kwargs["filters"] = [f.as_dict() for f in applied_filters]
        chart = cfg.cls(**kwargs)
        chart._resolve = resolve  # name -> Parquet source at read time
        # Calcs for this chart's dataset, so a `calc:` key resolves.
        chart._calcs = chart_calcs
        # The dictionaries behind its columns: `scan_chart` reads their names.
        chart._dicts = dicts
        # What a viewer reads for each column: its name and its description.
        chart._texts = self._column_texts(kwargs["dataset"], calcs, every, metadata)
        # What this chart emitted, as it writes it: names for ids.
        own = [dictionaries.token_names(t, dicts) for t in filters_mod.tokens_for(cf_tokens, cid)]

        refresh = {
            "endpoint": CELL_ENDPOINT,
            "target": CELL_TARGET,
            "include": CROSSFILTER_INCLUDE,
            "cid": cid,
            "col": col,
            "row": row,
        }
        try:
            if isinstance(chart, Pie):
                active = filters_mod.active_values_for(own, cid, chart.column)
                chart_html = chart.to_html(
                    crossfilter={
                        "endpoint": CROSSFILTER_ENDPOINT,
                        "target": CROSSFILTER_TARGET,
                        "include": CROSSFILTER_INCLUDE,
                        "emitter": cid,
                        "active": active,
                    },
                    legend_page=legend_page,
                    refresh=refresh,
                )
            elif isinstance(chart, Bar):
                active = filters_mod.active_values_for(own, cid, chart.y)
                grain, offset = view_for(grain_tokens, cid)
                # Whole tokens, so a segment lights only for its own (x, y) cell.
                selected = set(own)
                chart_html = chart.to_html(
                    crossfilter={
                        "endpoint": CROSSFILTER_ENDPOINT,
                        "target": CROSSFILTER_TARGET,
                        "include": CROSSFILTER_INCLUDE,
                        "emitter": cid,
                        "active": active,
                        "selected": selected,
                    },
                    grain=grain,
                    offset=offset,
                    legend_page=legend_page,
                    refresh=refresh,
                    page_size_field=full,
                )
            elif isinstance(chart, Heat):
                # Whole tokens, so a cell lights only for its own (x, y) pair,
                # and a name for its own value. Its grain is a date `x`'s.
                grain, _ = view_for(grain_tokens, cid)
                chart_html = chart.to_html(
                    crossfilter={
                        "endpoint": CROSSFILTER_ENDPOINT,
                        "target": CROSSFILTER_TARGET,
                        "include": CROSSFILTER_INCLUDE,
                        "emitter": cid,
                        "selected": set(own),
                    },
                    grain=grain,
                    refresh=refresh,
                )
            elif isinstance(chart, Table):
                # The table's own search/pagination re-render this cell rather than
                # calling /chart/table: only the dashboard holds the `calcs:` block,
                # so a chart rebuilt from URL params alone would lose its measures.
                # Whole tokens, so a row lights only for its own combination of
                # dimension values — the same rule the bar's segments follow.
                chart_html = chart.to_html(
                    page=table_page,
                    query=table_query,
                    tree=table_tree,
                    refresh=refresh,
                    page_size_field=full,
                    crossfilter={
                        "endpoint": CROSSFILTER_ENDPOINT,
                        "target": CROSSFILTER_TARGET,
                        "include": CROSSFILTER_INCLUDE,
                        "emitter": cid,
                        "selected": set(own),
                    },
                )
            else:
                chart_html = chart.to_html()
        except NoAccess as exc:
            # The reader's own check (the resolver): what `as_role` didn't catch.
            return {"html": _no_access_html(cid, self._role_name, str(exc)), "panel": ""}
        except Exception as exc:
            # A chart that cannot read its data must not take the page down with
            # it. The cell arrives by htmx, which only swaps a 2xx response, so an
            # exception here left the placeholder spinning forever with the reason
            # visible only in the server log. The usual cause is a dashboard that
            # has outrun its dataset — a calc naming a column the data no longer
            # has — which is precisely the thing someone can fix once they can see
            # it. Every other cell still renders.
            chart_html = _chart_error_html(cid, exc)

        # Indicator state for the dashboard cell, computed here so chart code
        # stays unaware of it:
        #   - `applied`: filters narrowing this chart (blue) — the ones whose
        #     column its data actually has
        #   - `emitted`: filters this chart is emitting itself (red)
        # When both apply (chart is both source and downstream of others),
        # the template prefers the emitter state — the user typically wants
        # to know which chart is causing the cascade.
        applied = [f for f in merged if types is None or f.column in types]
        emitted = filters_mod.emitted_by(cf_tokens, cid)
        # Names and descriptions of the columns those filters name, so a relabelled
        # column reads the same in the indicator as it does in the chart. Keyed
        # by the real column name, which is what a Filter carries.
        labels = chart._texts
        rows = self._filter_rows(cid, cf_tokens, declared, types, labels, role, dicts)
        dataset = self._dataset_info(kwargs["dataset"], metadata)
        return {
            "html": chart_html,
            "panel": self._filter_panel(
                cid, applied, emitted, dataset, rows, types, open_filter,
                chart_description=(kwargs.get("description") or "").strip(),
                cf_tokens=list(cf_tokens), texts=labels,
            ),
        }


def _dictionary_columns(cls, kwargs: dict, filters: list, calcs) -> set[str] | None:
    """The columns of a chart whose dictionary it reads the items of: those
    its params read and those its filters name (a level through its column;
    a filter on a dictionary column needs the items too, as an unknown id is
    Unknown), down to the dataset columns behind its column calcs. None: every
    one — a raw table reads every column."""
    from fireflyer.params import columns_read

    names = columns_read(cls.PARAMS, {**kwargs, "filters": [f.as_dict() for f in filters]}, calcs)
    if names is None:
        return None
    return names | (calcs.dataset_columns(names) if calcs is not None else set())


def column_texts(dataset: str, calcs, dicts: dict, meta=None, inline=frozenset()) -> dict[str, tuple[str, str]]:
    """Column -> `(name, description)`: what a viewer reads for each column of
    `dataset`. The mapping's `name:` / `description:` (`meta(name)` gives the
    managed dataset); a dictionary level's (`product.group_name`) from the
    dictionary's own column; then each column calc — its own `name` (when it
    has one) and `description` win. A column with neither is left out: it
    shows its key."""
    def columns_of(name):
        if name in inline or meta is None:
            return []
        try:
            return list(getattr(meta(name), "columns", None) or [])
        except Exception:                       # no access, no store: no names
            return []

    out = {c.name: (c.label, c.description) for c in columns_of(dataset)}
    for column, d in (dicts or {}).items():
        for c in columns_of(d.ref):
            out[f"{column}.{c.name}"] = (c.label, c.description)
    for key, calc in (calcs.calcs.items() if calcs is not None else ()):
        if calc.is_column:
            label, description = out.get(key, ("", ""))
            out[key] = (calc.name if calc.name != key else label, calc.description or description)
    return {k: (label or k, description) for k, (label, description) in out.items() if label or description}


def _chart_error_html(cid: str, exc: Exception) -> str:
    """A chart that failed to render, as a card in its own cell.

    Only the first line of the message is kept: Polars appends the resolved
    query plan to its errors, which is pages long and says nothing a reader of
    the dashboard can act on. The first line is the part that does — e.g.
    `unable to find column "qty"; valid columns: [...]`.
    """
    first_line = str(exc).strip().splitlines()
    detail = first_line[0] if first_line else type(exc).__name__
    return (
        '<article class="fireflyer-chart-error" role="alert">'
        f'<div class="fireflyer-chart-error-head">{escape(cid)} failed to render</div>'
        f'<div class="fireflyer-chart-error-msg">{escape(detail)}</div>'
        "</article>"
    )


def _no_access_html(cid: str, role: str, why: str = "") -> str:
    """A chart the role being viewed as can't read: a lock in place of the
    data, the chart's id and what access is missing under it ("no access to
    the dictionary common:zones"), the role named on hover."""
    tip = escape(f"{role}: {why or 'no access'}" if role else why or "no access", quote=True)
    need = f'<span class="fireflyer-no-access-why">{escape(why)}</span>' if why else ""
    return (
        f'<article class="fireflyer-no-access" role="note" title="{tip}" aria-label="{tip}">'
        '<svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true" fill="none" stroke="currentColor"'
        ' stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">'
        '<rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/></svg>'
        f'<span class="fireflyer-no-access-id">{escape(cid)}</span>{need}'
        "</article>"
    )


# Sources of filters that no chart set, as the panel shows them.
def _source_icon(paths: str) -> str:
    return (
        '<svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true" '
        'fill="none" stroke="currentColor" stroke-width="1.4" '
        f'stroke-linecap="round" stroke-linejoin="round">{paths}</svg>'
    )


# Where a filter in the panel comes from, as the icon leading its row — what
# kind of filter it is, read before the column. Hovering or focusing it names
# the source. Chosen side by side at 12px: a globe for one that applies across
# the dashboard; a lock for one built into the chart (it can't be removed);
# an arrow cursor for one a click selected (its row colour says whose click).
SOURCE_ICONS = {
    # A person with a shield: the role the dashboard is viewed as.
    "access": _source_icon(
        '<circle cx="6.5" cy="5" r="2.5"/><path d="M2 14c0-2.8 2-4.5 4.5-4.5 1 0 1.9.3 2.6.8"/>'
        '<path d="M12 8.5l2.5 1v2c0 1.5-1.1 2.6-2.5 3-1.4-.4-2.5-1.5-2.5-3v-2z"/>'
    ),
    "global": _source_icon(
        '<circle cx="8" cy="8" r="6"/><path d="M2 8h12M8 2c1.8 1.7 2.6 3.7 2.6 6'
        's-.8 4.3-2.6 6M8 2C6.2 3.7 5.4 5.7 5.4 8s.8 4.3 2.6 6"/>'
    ),
    "declared": _source_icon(
        '<rect x="3.5" y="7" width="9" height="6.5" rx="1.5"/><path d="M5.5 7V5a2.5 2.5 0 0 1 5 0v2"/>'
    ),
    "selected": _source_icon('<path d="M4 2.5 12 7.7l-3.6.9 2 3.9-1.6.8-2-3.9L4 12z"/>'),
    # A pin: a default of the dashboard (`filters:`).
    "default": _source_icon('<path d="M6 2.5h4M7 2.5v4L4.5 9h7L9 6.5v-4M8 9v4.5"/>'),
}
_DECLARED_SOURCE = {"name": "Built-in", "glyph": "", "role": "declared"}
_GLOBAL_SOURCE = {"name": "Global", "glyph": "", "role": "global"}
_DEFAULT_SOURCE = {"name": "Default", "glyph": "", "role": "default"}


def _description(raw, where: str) -> str:
    """An optional `description:` — text, or absent. Anything else is a mistake
    worth saying so about rather than rendering as `{'a': 1}`."""
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise DashboardError(f"{where} must be text")
    return raw.strip()


def _column_types_of(dataset: str, resolve, calcs) -> dict[str, str] | None:
    """The chart's columns in schema order, each with its `column_type` — what
    a filter can name, and so what decides whether one applies; the type picks
    the glyph beside it and the ops a filter on it offers. `calcs` matters: a filter can name a
    **column calc**, which only exists once the calc set is attached to the
    scan; the bare Parquet schema would report the chart unfiltered while it
    really is. Reads only the schema, not the data.

    None when the schema can't be read: the panel then hides nothing, and the
    + form offers no columns."""
    if not dataset:
        return None
    try:
        schema = scan(dataset, resolve, calcs).collect_schema()
    except Exception:
        return None
    return {name: column_type(dtype) for name, dtype in schema.items() if not period.is_hidden(name)}


class _SkeletonWalk:
    """The skeleton's items, numbered as `config_edit` counts the YAML's lines:
    every item (a header, a separator, each row of a group, a switch) is one in
    document order, the hidden tabs too, so a "+" strip's `before` names the
    right gap. Only what `show` asks for is emitted."""

    def __init__(self, dash: "Dashboard", open_names: list[str], emitters: set[str]):
        self.dash = dash
        self.open_names = open_names
        self.emitters = emitters
        self.item = 0
        self.header = 0

    def items(self, items: list, show: bool) -> tuple[list[dict], int | None]:
        """(the rendered items, the number of the last one — None for none)."""
        out, last = [], None
        for item in items:
            before = self.item
            if isinstance(item, _Switch):
                self.item += 1
                rendered = self._switch(item, before, show)
                last = before                  # `after:` a switch: below its whole block
            else:
                rendered = self.dash._render_skeleton_item(item, self.emitters)
                if rendered["kind"] == "header":
                    rendered["index"] = self.header
                    self.header += 1
                self.item += len(item.tracks) if rendered["kind"] == "row" else 1
                last = self.item - 1           # a group's last row
            rendered["before"] = before
            if show:
                out.append(rendered)
        return out, last

    def _switch(self, switch: _Switch, before: int, show: bool) -> dict:
        """Every tab, each with its items: CSS shows the open one."""
        opened = _open_index(self.open_names, switch.tabs)
        tabs = []
        for ti, tab in enumerate(switch.tabs):
            shown, last = self.items(tab.items, show)
            tabs.append({
                "name": tab.name, "index": ti, "open": ti == opened, "items": shown,
                # Below the tab's last item; an empty tab is named by its place.
                "end_before": f"after:{last}" if last is not None else f"in:{before}:{ti}",
                "flagged": bool(_chart_ids(tab.items) & self.emitters),
            })
        return {"kind": "switch", "index": switch.index, "tabs": tabs}


def _group_layout(items: list) -> list:
    """Group consecutive rows linked by a bare-inherit span into `_RowGroup`s.

    A lower row joins the group above it when it repeats a chart from the row
    directly above as a **bare** cell (no width) — that chart spans down. Rows
    with no such link render as independent single-row grids. Callers run
    `_validate_unique_placements` afterwards (across all tabs when tabbed).
    """
    output: list = []
    i = 0
    while i < len(items):
        item = items[i]
        if not isinstance(item, _Row):
            output.append(item)
            i += 1
            continue
        # Extend the group while each next row bare-inherits a chart from the
        # row directly above it (that is what makes a chart span the rows).
        j = i + 1
        while j < len(items):
            nxt = items[j]
            if not isinstance(nxt, _Row):
                break
            above = {cid for cid, _ in items[j - 1].cells}
            if not any(w is None and cid in above for cid, w in nxt.cells):
                break
            j += 1
        output.append(_resolve_group(items[i:j]))
        i = j

    return output


def _fill(fillers, lo, hi, ri, placements, new_active) -> None:
    """Lay `fillers` — each `(cid, width|None)` — contiguously across `[lo, hi]`,
    subdividing by width (a bare cell counts as 1). Appends new placements."""
    if not fillers:
        return
    if hi - lo <= 1e-9:
        raise DashboardError(
            f"chart {fillers[0][0]!r}: no room to place it — a spanning chart "
            "already fills that space"
        )
    widths = [(w if w is not None else 1.0) for _, w in fillers]
    span_total = sum(widths) or 1.0
    pos = lo
    for (cid, _), w in zip(fillers, widths):
        seg = (w / span_total) * (hi - lo)
        p = {"cid": cid, "start": pos, "end": pos + seg, "row": ri, "rowspan": 1}
        placements.append(p)
        new_active[cid] = p
        pos += seg


def _resolve_group(rows: list) -> _RowGroup:
    """Resolve a run of rows into placements. The first row's widths set the
    coordinate system `[0, total]`; a bare cell matching the chart directly above
    inherits its column and extends its row-span; every other cell fills the
    leftover space, subdividing it by its width."""
    total = sum((w if w is not None else 1.0) for _, w in rows[0].cells) or 1.0
    placements: list[dict] = []
    active: dict[str, dict] = {}   # cid -> placement from the row directly above

    for ri, row in enumerate(rows):
        above = active
        new_active: dict[str, dict] = {}
        seen: set[str] = set()
        cursor = 0.0
        pending: list[tuple[str, float | None]] = []
        for cid, w in row.cells:
            if cid in seen:
                raise DashboardError(
                    f"chart {cid!r}: used twice in the same row")
            seen.add(cid)
            if w is None and cid in above:            # inherited -> spans down
                p = above[cid]
                if p["start"] < cursor - 1e-9:
                    raise DashboardError(
                        f"chart {cid!r}: spanned column is out of order; keep "
                        "cells left-to-right")
                _fill(pending, cursor, p["start"], ri, placements, new_active)
                pending = []
                p["rowspan"] += 1
                new_active[cid] = p
                cursor = p["end"]
            else:                                      # a leftover filler
                pending.append((cid, w))
        _fill(pending, cursor, total, ri, placements, new_active)
        active = new_active

    return _finish_group(rows, placements, total)


def _finish_group(rows: list, placements: list[dict], total: float) -> _RowGroup:
    """Turn resolved [start,end] ranges into a `_RowGroup`: the fine column grid
    is the union of all boundaries; each cell spans the fine columns it covers."""
    edges = sorted(
        {round(p["start"], 6) for p in placements}
        | {round(p["end"], 6) for p in placements}
        | {0.0, round(total, 6)}
    )
    col_w = [edges[k + 1] - edges[k] for k in range(len(edges) - 1)]
    columns_css = " ".join(f"{w:g}fr" for w in col_w)
    rows_css = " ".join(f"{int(r.height * HEIGHT_UNIT_PX)}px" for r in rows)

    out: list[_Placement] = []
    for p in placements:
        c0 = edges.index(round(p["start"], 6))
        cspan = edges.index(round(p["end"], 6)) - c0
        grid_column = f"{c0 + 1}" if cspan <= 1 else f"{c0 + 1} / span {cspan}"
        rspan = p["rowspan"]
        grid_row = f"{p['row'] + 1}" if rspan <= 1 else f"{p['row'] + 1} / span {rspan}"
        out.append(_Placement(p["cid"], grid_column, grid_row))

    return _RowGroup(
        columns_css=columns_css,
        rows_css=rows_css,
        placements=out,
        tracks=[(r.ordinal, r.height) for r in rows],
    )


def _row_groups(items: list):
    """Every `_RowGroup` in `items`, in document order — in every tab of every
    switch too."""
    for item in items:
        if isinstance(item, _RowGroup):
            yield item
        elif isinstance(item, _Switch):
            for tab in item.tabs:
                yield from _row_groups(tab.items)


def _chart_ids(items: list) -> set[str]:
    return {p.chart_id for group in _row_groups(items) for p in group.placements}


def _validate_unique_placements(items: list) -> None:
    """A chart id must resolve to exactly one placement (a span is one
    placement). Any other repeat — an explicit-width repeat, or a non-contiguous
    one, or in two tabs — leaves two placements and errors here."""
    counts: dict[str, int] = {}
    for item in _row_groups(items):
        for p in item.placements:
            counts[p.chart_id] = counts.get(p.chart_id, 0) + 1
    dups = sorted(cid for cid, n in counts.items() if n > 1)
    if dups:
        raise DashboardError(
            f"chart {dups[0]!r}: used more than once — a chart may appear again "
            "only as a bare cell in the row directly below (a contiguous span)"
        )


def rename_dataset_ref(text: str, old: str, new: str) -> str:
    """Rewrite references to dataset `old` — charts' `dataset: <old>` and the
    `calcs:` key — to `<new>` in a dashboard's YAML text (cascade-rename).
    Whole names only, so `orders` doesn't match `orders_2` or `orders:x`;
    leaves unrelated text (comments, layout) untouched."""
    return _rewrite_refs(text, lambda ref: new if ref == old else None)


def rename_group_ref(text: str, old: str, new: str) -> str:
    """A group renamed: every `old:<dataset>` reference becomes `new:<dataset>`."""
    def change(ref: str) -> str | None:
        group, name = groups.split(ref, "")
        return groups.join(new, name, "") if groups.is_qualified(ref) and group == old else None
    return _rewrite_refs(text, change)


def qualify_refs(text: str, group: str, inline: set[str] = frozenset()) -> str:
    """Bare references made `group:<dataset>` — a dashboard cloned out of
    `group` keeps reading that group's datasets. Not the ones it carries
    inline: they move with it."""
    return _rewrite_refs(
        text, lambda ref: None if groups.is_qualified(ref) or ref in inline else groups.join(group, ref, "")
    )


# A chart's `dataset:` value, plain or quoted, up to the end of its value — a
# name from before the naming rule may hold a space.
_DATASET_VALUE = re.compile(r"(\bdataset:[ \t]*)(['\"]?)([^\n,}'\"#]*?[^\s,}'\"#])\2(?=[ \t]*(?:[,}#]|$))", re.M)




def _rewrite_refs(text: str, change) -> str:
    """Each dataset reference in `text` — a chart's `dataset:`, a key of the
    `calcs:` block, the dictionary of a `lookup()` — put through
    `change(ref)`: the new reference, or None to leave it."""
    def value(m: re.Match) -> str:
        new = change(m.group(3))
        return m.group(0) if new is None else f"{m.group(1)}{m.group(2)}{new}{m.group(2)}"

    def lookup(m: re.Match) -> str:
        new = change(m.group(2))
        return m.group(0) if new is None else f"{m.group(1)}{new}"

    text = column_map.LOOKUP_REF.sub(lookup, text)
    lines = _DATASET_VALUE.sub(value, text).split("\n")
    start = next((i for i, l in enumerate(lines) if re.match(r"calcs[ \t]*:[ \t]*(#.*)?$", l)), None)
    if start is None:
        return "\n".join(lines)
    indent = None
    for i in range(start + 1, len(lines)):
        line = lines[i]
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        depth = len(line) - len(line.lstrip())
        if depth == 0:
            break
        indent = depth if indent is None else indent
        key = re.match(r"([ \t]*)(['\"]?)([^\n'\"#]+?)\2([ \t]*:(?:[ \t]|$).*)", line)
        if depth == indent and key:
            new = change(key.group(3))
            if new is not None:
                lines[i] = f"{key.group(1)}{key.group(2)}{new}{key.group(2)}{key.group(4)}"
    return "\n".join(lines)


def rename_column_refs(text: str, dataset: str, renames: dict[str, str]) -> str:
    """Rewrite references to `dataset`'s renamed columns (`{old: new}`) in a
    dashboard's YAML text — the cascade when a dataset's column mapping renames
    one. Only where a column can be named: in the charts on that dataset (`x`,
    `y`, `column`, `lat`, `lng`, the `columns`/`sort` lists, filters), in that
    dataset's calcs (formulas, filters), and in the default `filters:`. Titles, comments and everything else
    stay byte-for-byte; a dashboard carrying its own inline `dataset` of that
    name isn't about the managed one, so it's left alone."""
    if not renames or dataset not in Dashboard.dataset_names(text):
        return text
    charts = (read_yaml(text)[0] or {}).get("charts") or {}
    ids = [cid for cid, cfg in charts.items() if isinstance(cfg, dict) and cfg.get("dataset") == dataset]
    lines = text.split("\n")
    for top, key in [("charts", str(cid)) for cid in ids] + [("calcs", dataset)]:
        span = _yaml_block(lines, top, key)
        if span:
            first, last = span
            lines[first:last] = _rename_columns_in(lines[first:last], renames)
    # The defaults name a column of every dataset: one this dashboard reads
    # renamed it, so they follow.
    start = next((i for i, l in enumerate(lines) if re.match(r"filters[ \t]*:", l)), None)
    if start is not None:
        last = next((i for i in range(start + 1, len(lines))
                     if lines[i].strip() and not lines[i][:1].isspace()), len(lines))
        lines[start:last] = _rename_columns_in(lines[start:last], renames)
    return "\n".join(lines)


# A column's name where a chart or filter names it — and a level of it
# (`city.region`), which follows its column when that is renamed.
_COLUMN_VALUE = r"(\b(?:x|y|column|lat|lng)[ \t]*:[ \t]*)(['\"]?){old}((?:\.\w+)?)\2(?=[ \t]*(?:[,}}\]#]|$))"
_FLOW_LIST = re.compile(r"(\b(?:columns|sort)[ \t]*:[ \t]*\[)([^\]]*)(\])")
_FORMULA = re.compile(r"(\bformula[ \t]*:[ \t]*)('[^']*'|\"[^\"]*\"|[^,}\n#]+)")
_LIST_KEY = re.compile(r"^([ \t]*)(?:columns|sort)[ \t]*:[ \t]*(?:#.*)?$")


def _yaml_block(lines: list[str], top: str, key: str) -> tuple[int, int] | None:
    """Line range `[first, last)` of `key`'s block under top-level `top:`."""
    start = next((i for i, l in enumerate(lines) if re.match(rf"{re.escape(top)}[ \t]*:", l)), None)
    if start is None:
        return None
    first = indent = None
    for i in range(start + 1, len(lines)):
        line = lines[i]
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        depth = len(line) - len(line.lstrip())
        if depth == 0:
            break
        if first is None:
            if re.match(rf"[ \t]*['\"]?{re.escape(key)}['\"]?[ \t]*:", line):
                first, indent = i, depth
        elif depth <= indent:
            return first, i
    return (first, len(lines)) if first is not None else None


def _rename_columns_in(block: list[str], renames: dict[str, str]) -> list[str]:
    def one_item(item: str) -> str:
        bare = item.strip()
        quote = bare[0] if bare[:1] in ("'", '"') else ""
        inner = bare.strip("'\"")
        sign = inner[0] if inner[:1] in "+-" else ""
        name = inner[len(sign):]
        if name not in renames:
            return item
        return item.replace(bare, f"{quote}{sign}{renames[name]}{quote}")

    def formula(m: re.Match) -> str:
        value = m.group(2)
        for old, new in renames.items():
            value = re.sub(rf"(?<![\w.]){re.escape(old)}(?![\w])", new, value)
        return m.group(1) + value

    out, list_indent = [], None
    for line in block:
        depth = len(line) - len(line.lstrip())
        if list_indent is not None and line.strip().startswith("- ") and depth >= list_indent:
            line = line[: line.index("- ") + 2] + one_item(line[line.index("- ") + 2 :])
        else:
            list_indent = None
            key = _LIST_KEY.match(line)
            if key:
                list_indent = len(key.group(1))
            for old, new in renames.items():
                line = re.sub(_COLUMN_VALUE.format(old=re.escape(old)), rf"\g<1>\g<2>{new}\g<3>\g<2>", line)
            line = _FLOW_LIST.sub(lambda m: m.group(1) + ",".join(one_item(i) for i in m.group(2).split(",")) + m.group(3), line)
            line = _FORMULA.sub(formula, line)
        out.append(line)
    return out


class _Normalizer:
    """References in their normal form for a dashboard in group `home`, and no
    data — for reading what a dashboard names (the uses index, renames)."""

    def __init__(self, home: str):
        self.home = home

    def normalize(self, ref: str) -> str:
        return groups.normal(ref, self.home)

    def __call__(self, ref: str):
        raise DashboardError(f"dataset {ref!r} isn't read here")


def _normal_refs(chart_configs: dict, calc_sets: dict, datasets, inline: dict) -> dict:
    """Charts' `dataset:` and the `calcs:` keys in their normal form, when
    `datasets` knows the dashboard's group (it has `normalize`) — so `orders`
    and `sales:orders` are one dataset to calcs and crossfilters. A qualified
    name whose bare form an inline dataset has stays qualified: inline data
    shadows a bare name only. Returns the calc sets, re-keyed.

    A store with no groups (local mode) has no `group:` references to give."""
    normalize = getattr(datasets, "normalize", None)
    if normalize is None:
        if datasets is not None and hasattr(datasets, "source"):
            for cid, cfg in chart_configs.items():
                ref = str(cfg.kwargs.get("dataset") or "")
                if groups.is_qualified(ref) and ref not in inline:
                    raise DashboardError(f"chart {cid!r}: {ref!r} names a group — there are no groups here")
        return calc_sets

    def norm(ref: str) -> str:
        bare = normalize(ref)
        return ref if bare in inline and groups.is_qualified(ref) else bare

    for cfg in chart_configs.values():
        if cfg.kwargs.get("dataset"):
            cfg.kwargs["dataset"] = norm(str(cfg.kwargs["dataset"]))
    out = {}
    for ref, calc_set in calc_sets.items():
        key = norm(ref)
        if key in out:
            raise DashboardError(f"calcs: {ref!r} names a dataset another key names too")
        out[key] = calc_set
    return out


def _resolver_from(datasets, inline: dict[str, str] | None = None):
    """Turn the `from_yaml` `datasets` argument into a name -> (uri, options)
    callable, or None (chart `dataset` is a Parquet path/URI).

    A dashboard's own inline `datasets:` block is consulted **first**: it is
    part of the file being rendered, so it should win over a managed dataset
    that happens to share its name rather than silently reading someone else's
    data. Anything it doesn't define falls through to the store, and with no
    store at all the name is treated as a path, exactly as before.
    """
    base = None
    if datasets is not None:
        if hasattr(datasets, "source"):  # a DatasetStore
            base = datasets.source
        elif callable(datasets):
            base = datasets
        else:
            raise DashboardError(
                "datasets must be a DatasetStore or a resolver callable"
            )
    return inline_data.resolver(inline, base)


def _parse_charts(raw) -> dict[str, _ChartConfig]:
    if not isinstance(raw, dict):
        raise DashboardError("`charts` must be a mapping of id -> config")
    out = {}
    for cid, cfg in raw.items():
        if not isinstance(cfg, dict):
            raise DashboardError(f"chart {cid!r}: must be a mapping")
        params = dict(cfg)
        ctype = params.pop("type", None)
        if ctype not in CHART_TYPES:
            raise DashboardError(
                f"chart {cid!r}: unknown type {ctype!r} "
                f"(expected one of {sorted(CHART_TYPES)})"
            )
        # `dataset` is a dataset name (resolved to Parquet at render time), no
        # longer a ref into a top-level `datasets:` block.
        dataset_ref = params.pop("dataset", None)
        if not isinstance(dataset_ref, str) or not dataset_ref:
            raise DashboardError(f"chart {cid!r}: missing `dataset` (a dataset name)")
        kwargs = {"dataset": dataset_ref, **params}
        # Smoke-instantiate so YAML errors surface at parse time, not render time.
        try:
            CHART_TYPES[ctype](**kwargs)
        except (TypeError, ValueError) as exc:
            # ValueError covers FilterError plus per-chart param validation
            # (e.g. the number chart's unknown-`agg` guard).
            raise DashboardError(f"chart {cid!r}: {exc}") from exc
        out[cid] = _ChartConfig(cls=CHART_TYPES[ctype], kwargs=kwargs)
    return out


def _validate_calc_refs(
    chart_configs: dict[str, _ChartConfig], calc_sets: dict
) -> None:
    """Every chart `calc:` key must exist in its dataset's calc set, and name a
    value rather than a dimension. A chart with no `calc` (or an inline dict)
    needs no lookup — it defaults to a row count. Caught here so a typo'd key
    fails at parse time, not render."""
    for cid, cfg in chart_configs.items():
        dataset = cfg.kwargs["dataset"]
        # A chart's single `calc:`, plus the table's `measures:` list — same
        # rules for both: the key must exist and must name a value.
        keys = [cfg.kwargs.get("calc")]
        keys += list(cfg.kwargs.get("measures") or [])
        for calc in keys:
            if not isinstance(calc, str) or not calc:
                continue
            cset = calc_sets.get(dataset)
            if cset is None or calc not in cset:
                raise DashboardError(
                    f"chart {cid!r}: unknown calc {calc!r} for dataset "
                    f"{dataset!r} — define it under `calcs: {dataset}:`"
                )
            if cset.get(calc).is_column:
                raise DashboardError(
                    f"chart {cid!r}: {calc!r} is a column calc — a dimension, not a "
                    "value. Use it as the chart's `x`/`column` instead"
                )


def _parse_tabs(raw: dict, chart_configs: dict[str, _ChartConfig]) -> list[_Tab]:
    """Parse the mapping form of `layout:` (tab name -> layout list) into
    `_Tab`s. Row ordinals and — via the render pass — header/item indices run
    **globally** in document order across tabs, matching the way `config_edit`
    scans the whole `layout:` section by text."""
    if not raw:
        raise DashboardError("`dashboard` mapping must have at least one tab")
    tabs: list[_Tab] = []
    count = {"row": 0, "switch": 0}
    for name, layout in raw.items():
        if not isinstance(layout, list) or not layout:
            raise DashboardError(
                f"tab {str(name)!r}: must contain at least one layout item"
            )
        tabs.append(_Tab(name=str(name), items=_parse_layout(layout, chart_configs, count)))
    return tabs


def _parse_layout(raw, chart_configs: dict[str, _ChartConfig], count: dict | None = None) -> list:
    """A layout list, its rows grouped (`_group_layout`). Rows and switches are
    numbered in document order — through every tab and switch, `count` carries
    the numbers on — so the editor can find the matching line in the YAML: the
    Nth `@<height>` token is row N, the Nth mapping item is switch N."""
    if not isinstance(raw, list):
        raise DashboardError("`dashboard` must be a list of layout items")
    count = count if count is not None else {"row": 0, "switch": 0}
    items = []
    for i, entry in enumerate(raw):
        if isinstance(entry, dict):
            items.append(_parse_switch(entry, i, chart_configs, count))
            continue
        item = _parse_item(entry, i, chart_configs)
        if isinstance(item, _Row):
            item.ordinal = count["row"]
            count["row"] += 1
        items.append(item)
    return _group_layout(items)


def _parse_switch(raw: dict, index: int, chart_configs: dict[str, _ChartConfig], count: dict) -> _Switch:
    """A mapping item of a layout list: tab name -> layout list. A tab may be
    empty (`Pie: []`): the editor adds a tab that way, then a chart into it."""
    if not raw:
        raise DashboardError(f"layout item #{index}: a switch needs at least one tab")
    switch = _Switch(tabs=[], index=count["switch"])
    count["switch"] += 1
    for name, layout in raw.items():
        layout = [] if layout is None else layout
        if not isinstance(layout, list):
            raise DashboardError(f"tab {str(name)!r}: must be a list of layout items")
        switch.tabs.append(_Tab(name=str(name), items=_parse_layout(layout, chart_configs, count)))
    return switch


# A text longer than this (a big inline `datasets:` block) isn't kept: it is
# mostly one long string, which parses fast, and it would fill the memory.
_KEPT_CHARS = 1024 * 1024


@lru_cache(maxsize=32)
def _parsed(text: str) -> tuple:
    """`text` read once: its data, and the first tab name that is there twice
    in one mapping of `layout:` (or None). Every request reads its dashboard's
    YAML, and a big one takes long to parse, so this is memoized by the text:
    a changed dashboard is a new text. `_read` gives each caller a copy."""
    config, root = column_map.safe_read(text)
    return config, _repeated_tab(root)


def read_yaml(text: str) -> tuple:
    """`(config, repeated tab)` of `text`: a copy of `_parsed`'s data, which
    the caller may change."""
    if len(text) > _KEPT_CHARS:
        return _parsed.__wrapped__(text)
    config, repeated = _parsed(text)
    return copy.deepcopy(config), repeated


def _repeated_tab(root) -> str | None:
    """A tab name twice in one mapping of `layout:` — the dashboard's tabs or a
    switch's. YAML would keep the last one and drop the first one's rows with
    no word, so only the node tree can tell. A text whose top isn't a
    mapping has no layout: `from_yaml` says so."""
    if not isinstance(root, yaml.MappingNode):
        return None
    layout = next((value for key, value in root.value if getattr(key, "value", None) == "layout"), None)
    stack = [layout] if layout is not None else []
    while stack:
        node = stack.pop()
        if isinstance(node, yaml.MappingNode):
            names = [key.value for key, _ in node.value]
            repeated = next((n for n in names if names.count(n) > 1), None)
            if repeated is not None:
                return repeated
            stack += [value for _, value in node.value]
        elif isinstance(node, yaml.SequenceNode):
            stack += node.value
    return None


def _parse_item(raw, index: int, chart_configs: dict[str, _ChartConfig]):
    if raw == "-":
        return _Separator()
    if isinstance(raw, str):
        return _Header(text=raw)
    if isinstance(raw, list):
        return _parse_row(raw, index, chart_configs)
    raise DashboardError(f"layout item #{index}: unsupported shape {raw!r}")


def _parse_row(raw: list, index: int, chart_configs: dict[str, _ChartConfig]) -> _Row:
    if not raw:
        raise DashboardError(f"row #{index}: empty row")
    head = raw[0]
    height_match = _ROW_HEIGHT_RE.match(head) if isinstance(head, str) else None
    if not height_match:
        raise DashboardError(
            f"row #{index}: first element must be '@<height>' (got {head!r})"
        )
    height = float(height_match.group(1))
    if height <= 0:
        raise DashboardError(f"row #{index}: height must be > 0")

    # Widths are proportions (relative weights, rendered as `fr` tracks) and are
    # **optional** — a bare `id` counts as `id:1`, and a bare id equal to the
    # chart directly above inherits its size and spans down. `a:1 b:4` is the
    # same 20/80 split as `a:20 b:80`; there is no sum requirement.
    cells: list[tuple[str, float | None]] = []
    for token in raw[1:]:
        if not isinstance(token, str):
            raise DashboardError(
                f"row #{index}: widget tokens must be strings, got {token!r}"
            )
        match = _WIDGET_RE.match(token)
        if not match:
            raise DashboardError(
                f"row #{index}: bad widget token {token!r} "
                "(expected '<id>' or '<id>:<width>')"
            )
        chart_id, raw_width = match.group(1), match.group(2)
        if chart_id not in chart_configs:
            raise DashboardError(f"row #{index}: unknown chart {chart_id!r}")
        width = float(raw_width) if raw_width is not None else None
        if width is not None and width <= 0:
            raise DashboardError(f"row #{index}: width for {chart_id!r} must be > 0")
        cells.append((chart_id, width))

    if not cells:
        raise DashboardError(f"row #{index}: must contain at least one widget")
    return _Row(height=height, cells=cells)
