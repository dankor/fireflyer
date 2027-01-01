"""Editing a single chart's config from the browser modal.

Three pure functions, kept out of the web layer so they unit-test without
FastAPI/anthropic:

- `build_form`   — YAML + chart id -> the modal's form HTML (built from the
  chart class's `PARAMS`).
- `apply_edit`   — YAML + chart id + submitted form -> new YAML with only that
  chart's block rewritten (surgical, everything else verbatim).

The thin `app.py` endpoints just call these.
"""

import json
import re
from dataclasses import MISSING, fields as dataclass_fields
from html import escape

import polars as pl
import yaml

from fireflyer import calcs as calcs_mod
from fireflyer import dictionaries
from fireflyer import filters as filters_mod
from fireflyer import inline_data
from fireflyer import period
from fireflyer.dashboard import CHART_TYPES, DashboardError, column_texts, read_yaml
from fireflyer.params import (
    DATE_KINDS, DICT_KIND, PICKABLE_OPS, TREE_KIND, ParamContext, ValueChoices, column_type, filter_fields,
    filter_ops, value_list, with_levels,
)
from fireflyer.scan import one_render, scan


class ConfigEditError(ValueError):
    """Raised for an un-editable request (unknown chart, unparseable YAML)."""


def _load(text: str) -> dict:
    try:
        config, _ = read_yaml(text)        # kept by the text: each keystroke sends it again
    except yaml.YAMLError as exc:
        raise ConfigEditError(f"invalid YAML: {exc}") from exc
    if not isinstance(config, dict):
        raise ConfigEditError("YAML is not a mapping")
    return config




def _columns(dataset: str | None, resolve=None) -> list[str]:
    """Column names of a dataset's Parquet, or [] if it can't be read (reads
    only the schema). `dataset` is a name resolved via `resolve` (the app's
    dataset store) or a Parquet path directly."""
    if not dataset:
        return []
    try:
        return period.shown(scan(dataset, resolve).collect_schema().names())
    except Exception:
        return []


def dataset_context(dataset: str, resolve=None) -> ParamContext:
    """What a widget needs for one dataset with no dashboard behind it — a
    dataset's own filters (its permissions): its columns, their types and
    values."""
    return _context({}, {"dataset": dataset}, resolve)


def _chart_config(config: dict, cid: str) -> dict:
    charts = config.get("charts")
    if not isinstance(charts, dict) or cid not in charts:
        raise ConfigEditError(f"unknown chart {cid!r}")
    cfg = charts[cid]
    if not isinstance(cfg, dict):
        raise ConfigEditError(f"chart {cid!r} is not a mapping")
    return cfg


def _dataset_choices(config: dict, stored: dict[str, str] | None) -> dict[str, str]:
    """Name -> description of every dataset a chart here can name: the uploaded
    ones (`stored`), then the dashboard's own inline ones, which win a shared
    name as they do when the dashboard reads it."""
    raw = config.get("datasets")
    inline = {n: "" for n in raw} if isinstance(raw, dict) else {}
    inline.update(inline_data.descriptions(raw))
    return {**(stored or {}), **inline}


def _context(config: dict, cfg: dict, resolve=None) -> ParamContext:
    # `dataset` is a name (resolved via `resolve`) or a Parquet path directly.
    # Column calcs are dimensions, so they join the column dropdowns; the rest
    # are values, so they're what the calc dropdown offers.
    dataset = cfg.get("dataset")
    column_keys, value_keys = _calc_keys(config, dataset)
    return ParamContext(
        datasets={},
        dataset_id=dataset,
        columns=_column_list(config, dataset, column_keys, resolve),
        calcs=value_keys,
        column_values=lambda column: _distinct(config, dataset, column, resolve),
        column_types=_types(config, dataset, resolve),
        column_extent=lambda column: _extent(config, dataset, column, resolve),
        column_texts=_texts(config, dataset, resolve),
    )


def _texts(config: dict, dataset, resolve=None) -> dict[str, tuple[str, str]]:
    """Column -> `(name, description)`, as the dashboard shows them
    (`dashboard.column_texts`); {} when they can't be read."""
    if not dataset:
        return {}
    raw = config.get("datasets")
    inline = frozenset(raw) if isinstance(raw, dict) else frozenset()
    meta = getattr(getattr(resolve, "__self__", None), "get", None)
    try:
        return column_texts(dataset, _calcs_of(config, dataset), _dicts(config, dataset, resolve, needed=frozenset()), meta, inline)
    except Exception:
        return {}


def _column_list(config: dict, dataset, column_keys, resolve=None) -> list[str]:
    """The dataset's columns, then its column calcs — each name once. A calc may
    share a raw column's name (to relabel it), and listing it twice offered the
    same column twice."""
    names = _columns(dataset, _with_inline(config, resolve)) + list(column_keys)
    return list(dict.fromkeys(names))


def _with_inline(config: dict, resolve=None):
    """`resolve` with the dashboard's inline datasets in front — the precedence
    the dashboard itself uses, so the editor reads what the chart will read. A
    chart on an inline dataset would otherwise offer nothing, since the store
    has never heard of it."""
    try:
        return inline_data.resolver(
            inline_data.parse_block(config.get("datasets")), resolve
        )
    except inline_data.InlineDataError:
        return resolve                        # a broken block reports itself at render


def _calcs_of(config: dict, dataset):
    """The dataset's calc set, or None — a block that doesn't parse is left
    off rather than failing the read: it reports itself at render."""
    block = config.get("calcs")
    defs = block.get(dataset) if isinstance(block, dict) else None
    if isinstance(defs, dict):
        try:
            return calcs_mod.CalcSet.from_defs(defs)
        except calcs_mod.CalcError:
            return None
    return None


def _scan(config: dict, dataset, resolve=None):
    """The dataset as the chart reads it: inline data first, column calcs
    attached."""
    return scan(dataset, _with_inline(config, resolve), _calcs_of(config, dataset))


def dataset_dictionaries(dataset: str, resolve=None) -> dict:
    """`_dicts` for a dataset with no dashboard behind it — its own filters
    (its permissions) show names for its dictionaries' ids."""
    return _dicts({}, dataset, resolve)


def _dicts(config: dict, dataset, resolve=None, needed=None) -> dict:
    """Column -> its `Dictionary`, for each column of `dataset` that holds a
    dictionary's ids — {} when there are none or they can't be read. A
    managed dataset's `lookup()`s are in its mapping, which the store behind
    `resolve` (the method's own object: a `DatasetStore` or the portal's
    reader) gives with `get`."""
    if not dataset:
        return {}
    store = getattr(resolve, "__self__", None)
    raw = config.get("datasets")
    inline = frozenset(raw) if isinstance(raw, dict) else frozenset()
    meta = getattr(store, "get", None)
    try:
        lookups = dictionaries.lookups_of(dataset, _calcs_of(config, dataset), meta,
                                          getattr(store, "home", ""), getattr(store, "normalize", None), inline)
        if not lookups:
            return {}
        schema = _scan(config, dataset, resolve).collect_schema()
        rows = getattr(store, "rows", None)
        may_read = (lambda ref: rows(ref) is not None) if callable(rows) else None
        return dictionaries.load_all(lookups, _with_inline(config, resolve), meta, inline,
                                     may_read=may_read, schema=schema, needed=needed)
    except Exception:
        return {}


def _types(config: dict, dataset, resolve=None) -> dict[str, str]:
    """Every column's `column_type` — column calcs included, so a `str2dt()`
    calc is a date. {} when the schema can't be read. Only the schema is read."""
    if not dataset:
        return {}
    try:
        schema = _scan(config, dataset, resolve).collect_schema()
    except Exception:
        return {}
    types = {name: column_type(dtype) for name, dtype in schema.items() if not period.is_hidden(name)}
    return dictionaries.with_types(types, _dicts(config, dataset, resolve, needed=frozenset()), DICT_KIND, TREE_KIND)


# A value picker lists at most this many values at once. A column with more
# (ids, cities, customers) is still pickable: the search box narrows it, so
# only the first page of what matches is ever read out.
VALUE_LIST_LIMIT = 100


def _items(frame: pl.LazyFrame, column: str) -> pl.Expr:
    """`column`'s values as a filter tests them: a list column's are its items
    (a filter on it asks what the list contains), anything else's itself."""
    if isinstance(frame.collect_schema().get(column), pl.List):
        return pl.col(column).explode()
    return pl.col(column)


def _as_text(frame: pl.LazyFrame, column: str):
    """A column as a filter compares it — text (`filters.predicates` casts both
    sides to strings), item by item for a list."""
    return _items(frame, column).cast(pl.String, strict=False).alias("value")


def _distinct(config: dict, dataset, column: str, resolve=None, query="") -> ValueChoices | None:
    """The first `VALUE_LIST_LIMIT` of `column`'s distinct values containing
    `query` (any case), as text — and whether there are more. Sorted by the
    column's own type, so numbers and dates run in order (as text `10` sorts
    before `2`); matched as text, since that's what the viewer typed. None when
    the column can't be read."""
    if not dataset or not column:
        return None
    base, level = dictionaries.split_level(column)
    d = _dicts(config, dataset, resolve, needed={base}).get(base)
    if d is not None:
        # A tree column lists only the units its data holds.
        ids = None
        if d.tree and level is None:
            try:
                ids = dictionaries.ids_in(_scan(config, dataset, resolve), base, d)
            except Exception:
                return None
        # Unknown is a dashboard's to filter on; a role's filters name ids.
        return _dictionary_choices(d, level, query, unknown=bool(config), ids=ids)
    try:
        frame = _scan(config, dataset, resolve)
        values = (
            frame
            .select(_items(frame, column).alias("raw"))
            .drop_nulls()
            .unique()
            .with_columns(pl.col("raw").cast(pl.String, strict=False).alias("value"))
        )
        if query:
            values = values.filter(
                pl.col("value").str.to_lowercase().str.contains(query.lower(), literal=True)
            )
        found = values.sort("raw").head(VALUE_LIST_LIMIT + 1).collect()["value"].to_list()
    except Exception:
        return None
    return ValueChoices(found[:VALUE_LIST_LIMIT], more=len(found) > VALUE_LIST_LIMIT)


def _dictionary_choices(d, level, query="", unknown=True, ids=None) -> ValueChoices:
    """A filter's values on a dictionary's column: its ids (only `ids`, when
    given), shown by name, then Unknown (`unknown`) — or, on a level, that
    level's values."""
    rows, more = d.choices(level or "name", query, VALUE_LIST_LIMIT, ids)
    values = [v for v, _ in rows]
    labels = {v: label for v, label in rows}
    if level is None and unknown:
        labels.update({filters_mod.NULL: filters_mod.UNKNOWN})
        if not query or query.lower() in filters_mod.UNKNOWN.lower():
            values.append(filters_mod.NULL)
    return ValueChoices(values, more=more, labels=labels)


def _latest(config: dict, dataset, column: str, resolve=None) -> str:
    """The latest day in a date column (ISO), "" when it can't be read — where
    a fresh range picker opens, rather than on a today the data may not reach."""
    try:
        frame = _scan(config, dataset, resolve)
        # A period opens on its latest start.
        value = pl.col(column).struct[0] if period.is_period(frame.collect_schema().get(column)) else pl.col(column)
        latest = frame.select(value.max()).collect().item()
    except Exception:
        return ""
    return str(latest)[:10] if latest is not None else ""


def _extent(config: dict, dataset, column: str, resolve=None) -> tuple | None:
    """A number column's `(min, max, whole_numbers)` — the span a number range's
    slider covers, and whether it steps by 1. None when it can't be read."""
    try:
        frame = _scan(config, dataset, resolve)
        dtype = frame.collect_schema().get(column)
        mn, mx = frame.select(pl.col(column).min().alias("a"), pl.col(column).max().alias("b")).collect().row(0)
    except Exception:
        return None
    if mn is None or mx is None:
        return None
    return float(mn), float(mx), bool(dtype is not None and dtype.is_integer())


def _present(config: dict, dataset, column: str, values, resolve=None) -> list[str]:
    """Those of `values` that `column` really has — asked of the data, since a
    value can sit beyond the first page the picker lists."""
    if not values:
        return []
    base, level = dictionaries.split_level(column)
    d = _dicts(config, dataset, resolve, needed={base}).get(base)
    if d is not None:
        have = set(d.frame[level].drop_nulls().to_list()) if level in d.frame.columns else set(d.ids)
        return [v for v in values if v is None or v == filters_mod.NULL or str(v) in have]
    try:
        frame = _scan(config, dataset, resolve)
        found = set(
            frame.select(_as_text(frame, column))
            .filter(pl.col("value").is_in([str(v) for v in values]))
            .unique().collect()["value"].to_list()
        )
    except Exception:
        return list(values)
    return [v for v in values if v in found]


def _config_or_empty(text: str) -> dict:
    try:
        return _load(text)
    except ConfigEditError:
        return {}


def column_values(text: str, dataset, column: str, resolve=None) -> ValueChoices | None:
    """`_distinct` from YAML text — for callers outside this module that hold
    the document, not its parsed config (the calcs manager)."""
    return _distinct(_config_or_empty(text), dataset, column, resolve)


def column_extent(text: str, dataset, column: str, resolve=None) -> tuple | None:
    """`_extent` from YAML text, likewise."""
    return _extent(_config_or_empty(text), dataset, column, resolve)


def column_types(text: str, dataset, resolve=None) -> dict[str, str]:
    """`_types` from YAML text, likewise."""
    return _types(_config_or_empty(text), dataset, resolve)


@one_render()
def filter_values_for(
    text: str, dataset, column: str, query="", selected=(), resolve=None
) -> str:
    """A filter row's value list for a search (the `/filter/values` route): the
    ticked values first, then what matches `query`."""
    choices = _distinct(_config_or_empty(text), dataset, column, resolve, query)
    return value_list(selected, choices or ValueChoices([]), query)


@one_render()
def filter_fields_for(
    text: str, dataset, column="", op="in", values=(), resolve=None, live=False, zone="", open_picker=False,
    taken=(),
) -> str:
    """A filter row's fields, re-rendered after its column or op changed (the
    `/filter/fields` route, for both the chart builder and the dashboard's
    filter panel). Ticked values that the new column doesn't have are dropped:
    they belonged to the column you just switched away from. `values` arrive
    as the model stores them; `zone` is a date range's own; `taken`, the
    columns the panel has a global filter on already, are not offered."""
    config = _config_or_empty(text)
    column_keys, _ = _calc_keys(config, dataset)
    columns = _column_list(config, dataset, column_keys, resolve)
    types = _types(config, dataset, resolve)
    # A dictionary's levels are for a dashboard's filters: a dataset's own
    # (its permissions) filter on the ids alone.
    if text.strip():
        columns = with_levels(columns, types)
    kind = types.get(column)
    # A switch to a column that can't take the op (a range on text) falls back
    # to `in` rather than offering an op the new column doesn't have.
    allowed = [value for value, _ in filter_ops(kind, column)]
    if op not in allowed:
        op, values = "in", []
    choices = _distinct(config, dataset, column, resolve) if op in PICKABLE_OPS else None
    if choices is not None:
        values = _present(config, dataset, column, values, resolve)
    anchor = _latest(config, dataset, column, resolve) if kind in DATE_KINDS else ""
    extent = _extent(config, dataset, column, resolve) if kind == "number" and op == "between" else None
    return filter_fields(
        columns, column, op, values, choices,
        live=dataset if live else None, types=types, anchor=anchor, extent=extent, zone=zone,
        open_picker=open_picker, taken=taken, texts=_texts(config, dataset, resolve),
    )


def _calc_keys(config: dict, dataset) -> tuple[list[str], list[str]]:
    """`(column_keys, value_keys)` for `dataset` — column calcs are dimensions,
    so they join the column dropdowns; the rest are what the calc dropdown
    offers. Empty pair when the block is missing or doesn't parse (the form
    still renders; the current value is kept by the widget)."""
    calcs = config.get("calcs")
    if not isinstance(calcs, dict) or not isinstance(calcs.get(dataset), dict):
        return [], []
    try:
        cset = calcs_mod.CalcSet.from_defs(calcs[dataset])
    except calcs_mod.CalcError:
        return [], list(calcs[dataset])
    columns = cset.column_keys()
    return columns, [key for key in cset.calcs if key not in columns]


def _type_select(current: str) -> str:
    """The chart-type dropdown. Changing it re-fetches the form (`type_override`)
    so the fields match the new type's PARAMS.

    Each option carries the chart's icon. That needs a customizable select
    (`appearance: base-select`, styled in the editor CSS): the `<button>` +
    `<selectedcontent>` mirror the picked option, icon included, into the closed
    control. A browser without it drops both, and the markup inside each option,
    and shows the plain text list — the same choice, just without icons."""
    opts = "".join(
        f'<option value="{escape(t, quote=True)}"'
        f'{" selected" if t == current else ""}>'
        f'{cls.ICON}<span>{escape(t)}</span></option>'
        for t, cls in CHART_TYPES.items()
    )
    return (
        '<div class="ff-field" data-param="type" data-kind="type">'
        '<label class="ff-field-label">Chart type</label>'
        '<select class="ff-input ff-type-select" name="type" data-type-select>'
        f'<button><selectedcontent></selectedcontent></button>{opts}</select>'
        '</div>'
    )


@one_render()
def build_form(text: str, cid: str, type_override: str = "", resolve=None,
               datasets: dict[str, str] | None = None, dataset_override: str = "",
               group: str = "") -> str:
    """Render the edit-modal form for chart `cid` against the current YAML.

    `type_override` (set when the user changes the type dropdown) builds the form
    for a different chart type, carrying over the current config's overlapping
    values (dataset, title, filters, shared columns) and defaulting the rest;
    `dataset_override` (a dataset picked in the form) does the same for another
    dataset, so its columns and calcs are offered. `resolve` (the app's dataset
    store) turns the chart's dataset name into its Parquet so the column
    dropdown can list its columns; `datasets` (name -> description, the
    uploaded ones) is what the dataset field offers, with the inline ones;
    `group`, the dashboard's (portal mode), what the field's group pick starts at."""
    config = _load(text)
    cfg = dict(_chart_config(config, cid))
    if dataset_override:
        cfg["dataset"] = dataset_override
    ctype = type_override or cfg.get("type")
    cls = CHART_TYPES.get(ctype)
    if cls is None:
        raise ConfigEditError(f"chart {cid!r}: unknown type {ctype!r}")

    ctx = _context(config, cfg, resolve)
    ctx.datasets = _dataset_choices(config, datasets)
    ctx.group = group
    # A key the YAML leaves out shows the chart's own default — a pie's total
    # is on — or saving the form would write the opposite of what's drawn.
    defaults = _defaults(cls)
    fields = _type_select(ctype) + "".join(
        p.render(cfg[p.name] if p.name in cfg else defaults.get(p.name), ctx) for p in cls.PARAMS
    )
    return (
        f'<form id="ff-modal-form" data-cid="{escape(cid, quote=True)}">'
        f'<div class="ff-modal-head">'
        f'<span class="ff-modal-title">Edit <b>{escape(cid)}</b></span>'
        f'</div>'
        f'<div class="ff-modal-body">{fields}</div>'
        f'<div class="ff-modal-error" hidden></div>'
        f'<div class="ff-modal-foot">'
        f'<button type="button" class="ff-btn ff-cancel">Cancel</button>'
        f'<button type="submit" class="ff-btn ff-primary">Save</button>'
        f'</div>'
        f'</form>{_PREVIEW}'
    )


# --- comments, kept through an edit ---------------------------------------------
#
# A form re-writes a block (a chart's, the calcs) from its values, which would
# drop whatever comments were in it. They're carried over by *key path* — the
# chain of keys down to a line (`byStatus` > `description`), a list item counted
# by its place (`filters` > [0] > `column`): a comment after a line stays after
# the line with the same path, and comment lines above it stay above it. Only a
# line that's really gone takes its comments with it.

_KEY_LINE = re.compile(r"^(\s*)(- +)?([^\s#'\"\-][^:#]*?|'[^']*'|\"[^\"]*\"):(\s|$)")


def _comment_at(line: str) -> int | None:
    """Where a trailing `# comment` starts on `line` (the whitespace before it),
    or None — a `#` inside quotes, or not after whitespace, is text."""
    quote = None
    for i, ch in enumerate(line):
        if quote:
            if ch == quote:
                quote = None
        elif ch in "'\"":
            quote = ch
        elif ch == "#" and (i == 0 or line[i - 1] in " \t"):
            j = i
            while j > 0 and line[j - 1] in " \t":
                j -= 1
            return j
    return None


def _strip_comment(line: str) -> str:
    at = _comment_at(line)
    return line if at is None else line[:at]


def _with_comment(old: str, new: str) -> str:
    """`new`, a re-written `old` line, keeping `old`'s trailing comment."""
    at = _comment_at(old)
    return new if at is None else new + old[at:]


def _key_paths(lines: list[str]) -> list[tuple | None]:
    """Each line's key path, or None for a line that isn't a key (a comment, a
    blank, a flow list's continuation)."""
    stack: list[tuple[int, object]] = []           # (indent, path element)
    items: dict[tuple, int] = {}                   # list item counts per parent
    out: list[tuple | None] = []
    for line in lines:
        body = _strip_comment(line)
        m = _KEY_LINE.match(body)
        if not m or not body.strip():
            out.append(None)
            continue
        indent = len(m.group(1))
        while stack and stack[-1][0] >= indent:
            stack.pop()
        parent = tuple(e for _, e in stack)
        if m.group(2):                             # `- key:` opens a list item
            n = items.get(parent, 0)
            items[parent] = n + 1
            stack.append((indent, n))
            indent += len(m.group(2))
            parent = parent + (n,)
        key = m.group(3).strip("'\"")
        stack.append((indent, key))
        out.append(parent + (key,))
    return out


def keep_comments(old: str, new: str) -> str:
    """`new` (a block re-written from a form) with `old`'s comments put back on
    the lines that still have the same key path."""
    old_lines, new_lines = old.split("\n"), new.split("\n")
    trailing: dict[tuple, str] = {}
    above: dict[tuple, list[str]] = {}
    pending: list[str] = []
    for line, path in zip(old_lines, _key_paths(old_lines)):
        if line.strip().startswith("#"):
            pending.append(line.strip())
            continue
        if path is not None:
            at = _comment_at(line)
            if at is not None:
                trailing[path] = line[at:]
            if pending:
                above[path] = pending
        pending = []
    out = []
    for line, path in zip(new_lines, _key_paths(new_lines)):
        if path in above:
            pad = line[:len(line) - len(line.lstrip())]
            out += [pad + c for c in above[path]]
        if path in trailing and _comment_at(line) is None:
            line = line + trailing[path]
        out.append(line)
    return "\n".join(out)


# --- surgical block replace ---------------------------------------------------


def _find_block(lines: list[str], cid: str) -> tuple[int, int, int]:
    """Return (start, end, indent) for chart `cid`'s block within `lines`.

    `start`..`end` is the half-open line range of the block (its key line plus
    every deeper-indented line, excluding trailing blank lines). `indent` is the
    key line's indentation. Raises if the block isn't found in flow the parser
    can see (block-style mapping under `charts:`)."""
    charts_i = next(
        (i for i, ln in enumerate(lines) if _strip_comment(ln).rstrip() == "charts:"), None
    )
    if charts_i is None:
        raise ConfigEditError("no `charts:` section to edit")

    start = None
    key_indent = 0
    for i in range(charts_i + 1, len(lines)):
        ln = lines[i]
        if ln.strip() == "" or ln.lstrip().startswith("#"):
            continue
        indent = len(ln) - len(ln.lstrip())
        if indent == 0:
            break  # left the charts: section
        stripped = ln.strip()
        if indent > 0 and (stripped == f"{cid}:" or stripped.startswith(f"{cid}:")):
            # Guard against a same-named key nested deeper: only the direct child
            # of charts: (the shallowest key indent) counts.
            start = i
            key_indent = indent
            break
    if start is None:
        raise ConfigEditError(f"chart {cid!r} not found in the YAML text")

    end = start + 1
    last_content = start
    while end < len(lines):
        ln = lines[end]
        if ln.strip() == "":
            end += 1
            continue
        indent = len(ln) - len(ln.lstrip())
        if indent <= key_indent:
            break
        last_content = end
        end += 1
    return start, last_content + 1, key_indent


def emit_chart_block(cid: str, ctype: str, kwargs: dict, params, indent: int) -> str:
    """The chart's YAML block: `<cid>:` at `indent`, `type` first, then each
    param's value in `PARAMS` order. None values and empty lists are dropped, so
    e.g. an unset map zoom or an empty filter list simply omit the key."""
    block: dict = {"type": ctype}
    for p in params:
        value = p.to_yaml(kwargs.get(p.name))
        if value is None:
            continue
        if isinstance(value, (list, dict)) and not value:
            continue
        block[p.name] = value

    dumped = yaml.safe_dump(
        {cid: block}, sort_keys=False, default_flow_style=False, allow_unicode=True
    ).rstrip("\n")
    pad = " " * indent
    return "\n".join(pad + line if line else line for line in dumped.splitlines())


def replace_chart_block(text: str, cid: str, new_block: str) -> str:
    """Splice `new_block` in for chart `cid`'s block, leaving everything else
    (other charts, comments, blank lines) byte-for-byte intact."""
    lines = text.split("\n")
    start, end, _ = _find_block(lines, cid)
    spliced = lines[:start] + new_block.split("\n") + lines[end:]
    return "\n".join(spliced)


def apply_edit(text: str, cid: str, form) -> str:
    """Parse the submitted `form` through the chart's `PARAMS`, rewrite that
    chart's block, and return the new YAML. Raises `ConfigEditError` /
    `DashboardError` if the result wouldn't parse."""
    config = _load(text)
    cfg = _chart_config(config, cid)
    # The submitted `type` (from the dropdown) can swap the chart type; fall back
    # to the existing type when the form didn't carry one.
    ctype = form.get("type") or cfg.get("type")
    cls = CHART_TYPES.get(ctype)
    if cls is None:
        raise ConfigEditError(f"chart {cid!r}: unknown type {ctype!r}")

    kwargs = {p.name: p.parse(form) for p in cls.PARAMS}
    lines = text.split("\n")
    start, end, indent = _find_block(lines, cid)
    new_block = emit_chart_block(cid, ctype, kwargs, cls.PARAMS, indent)
    new_block = keep_comments("\n".join(lines[start:end]), new_block)
    new_text = replace_chart_block(text, cid, new_block)

    # Validate the whole document the same way a manual edit would be — this
    # smoke-instantiates every chart, so bad values surface as DashboardError.
    from fireflyer.dashboard import Dashboard

    Dashboard.from_yaml(new_text)
    return new_text


# Beside the form: the chart as its fields would draw it (`edited_chart`,
# `/chart/config/preview`), filled and refreshed by editor.js. Outside the
# <form>: a chart carries fields of its own (a table's search, the filter
# panel's), which mustn't ride along with Save.
_PREVIEW = '<div class="ff-modal-preview" aria-label="Preview"></div>'


def edited_chart(text: str, form, cid: str = "") -> tuple[str, str]:
    """What the modal's `form` would save — chart `cid` edited, or a new one
    added when there's no `cid` — and which chart that is: the YAML and the id,
    for the preview beside the form to draw. Raises as a save would."""
    if cid:
        return apply_edit(text, cid, form), cid
    before = set(_load(text).get("charts") or {})
    added = add_chart(text, form)
    return added, next(c for c in _load(added)["charts"] if c not in before)


# --- adding a new chart -------------------------------------------------------
#
# The "+" buttons in the editor's left gutter add a chart via the same modal.
# `build_add_form` renders the create form (defaults for a fresh chart);
# `add_chart` generates a unique id, appends the chart block, and splices a
# placement into the layout — either a new row or an extra cell on an existing
# row. Layout edits assume flow-style rows (`- ["@h", "a:1", ...]`), which is
# what the editor always writes; hand-written block-style rows aren't handled.


def _defaults(cls) -> dict:
    """Constructor defaults for a chart, so the add form starts pre-filled."""
    out = {}
    for f in dataclass_fields(cls):
        if f.default is not MISSING:
            out[f.name] = f.default
        elif f.default_factory is not MISSING:  # e.g. filters -> []
            out[f.name] = f.default_factory()
        else:
            out[f.name] = None
    return out


@one_render()
def build_add_form(text: str, ctype: str, add_mode: str, add_index: str,
                   dataset: str = "", title: str = "", resolve=None,
                   datasets: dict[str, str] | None = None, group: str = "") -> str:
    """Render the create-chart modal for a fresh chart of type `ctype`. Carries
    the placement (`add_mode`/`add_index`) as hidden inputs so the save knows
    where to drop the chart.

    The dataset starts blank; once one is typed the form is rebuilt for it
    (`dataset`, keeping the typed `title`), so its calc and column fields list
    that dataset's calcs and columns — `resolve` reads them, as in `build_form`;
    `datasets` is what the dataset field offers, as there."""
    config = _load(text)
    cls = CHART_TYPES.get(ctype)
    if cls is None:
        raise ConfigEditError(f"unknown type {ctype!r}")

    if dataset:
        ctx = _context(config, {"dataset": dataset}, resolve)
    else:
        ctx = ParamContext(datasets={}, dataset_id=None, columns=[])
    ctx.datasets = _dataset_choices(config, datasets)
    ctx.group = group
    values = _defaults(cls)
    values["dataset"] = dataset
    # A title that's only another type's default ("Table") follows the type.
    if title.strip().lower() in CHART_TYPES:
        title = ""
    values["title"] = title or values.get("title") or ctype.capitalize()

    hidden = (
        f'<input type="hidden" name="add_mode" value="{escape(add_mode, quote=True)}">'
        f'<input type="hidden" name="add_index" value="{escape(str(add_index), quote=True)}">'
    )
    fields = _type_select(ctype) + "".join(
        p.render(values.get(p.name), ctx) for p in cls.PARAMS
    )
    return (
        '<form id="ff-modal-form" data-mode="add">'
        '<div class="ff-modal-head"><span class="ff-modal-title">Add chart</span></div>'
        f'<div class="ff-modal-body">{hidden}{fields}</div>'
        '<div class="ff-modal-error" hidden></div>'
        '<div class="ff-modal-foot">'
        '<button type="button" class="ff-btn ff-cancel">Cancel</button>'
        '<button type="submit" class="ff-btn ff-primary">Add</button>'
        '</div></form>' + _PREVIEW
    )


def _unique_cid(config: dict, base: str) -> str:
    existing = set(config.get("charts") or {})
    if base not in existing:
        return base
    i = 2
    while f"{base}_{i}" in existing:
        i += 1
    return f"{base}_{i}"


def _open_section(text: str, key: str) -> str:
    """`text` with an empty one-line section — `charts: {}`, `layout: []`, as a
    new dashboard starts — written as a bare `key:`, so a first item can be
    inserted under it the way every later one is."""
    # `\r?`: a browser's form posts the text with CRLF line ends.
    return re.sub(rf"^{key}:[ \t]*(\{{\}}|\[\])[ \t]*(?=\r?$)", f"{key}:", text, count=1, flags=re.M)


def _section_i(lines: list[str], key: str) -> int:
    i = next((i for i, ln in enumerate(lines) if _strip_comment(ln).rstrip() == f"{key}:"), None)
    if i is None:
        raise ConfigEditError(f"no `{key}:` section")
    return i


def _charts_child_indent(lines: list[str]) -> int:
    ci = _section_i(lines, "charts")
    for ln in lines[ci + 1:]:
        if ln.strip() == "" or ln.lstrip().startswith("#"):
            continue
        indent = len(ln) - len(ln.lstrip())
        return indent if indent > 0 else 2
    return 2                                   # a first chart: the usual two spaces


def _insert_chart_block(text: str, block: str) -> str:
    """Append `block` at the end of the `charts:` section, blank-line separated."""
    lines = text.split("\n")
    ci = _section_i(lines, "charts")
    end = len(lines)
    for i in range(ci + 1, len(lines)):
        ln = lines[i]
        if ln.strip() == "" or ln.lstrip().startswith("#"):
            continue
        if len(ln) - len(ln.lstrip()) == 0:  # next top-level key
            end = i
            break
    last = ci
    for i in range(ci + 1, end):
        if lines[i].strip() != "":
            last = i
    spliced = lines[:last + 1] + ["", *block.split("\n")] + lines[last + 1:]
    return "\n".join(spliced)


_ROW_LINE = re.compile(r"^\s*-\s*\[")


def _row_line_indices(lines: list[str], dash_i: int) -> list[int]:
    """Line indices of flow-style row items under `layout:`, in ordinal order."""
    out = []
    for i in range(dash_i + 1, len(lines)):
        ln = lines[i]
        if ln.strip() == "":
            continue
        if len(ln) - len(ln.lstrip()) == 0 and ln.rstrip().endswith(":"):
            break
        if _ROW_LINE.match(ln):
            out.append(i)
    return out


def _item_line_indices(lines: list[str], dash_i: int) -> list[int]:
    """Line indices of ALL layout items (rows, headers, separators) under
    `layout:`, in document order. `before` positions index into this list, so
    a chart can be dropped into a new row in any gap — including around a header
    or separator, not just between rows."""
    out = []
    for i in range(dash_i + 1, len(lines)):
        ln = lines[i]
        if ln.strip() == "" or ln.lstrip().startswith("#"):
            continue
        if len(ln) - len(ln.lstrip()) == 0 and ln.rstrip().endswith(":"):
            break
        if ln.lstrip().startswith("- "):
            out.append(i)
    return out


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def _is_switch_line(line: str) -> bool:
    """`- Name:` — a mapping item of a layout list: a switch, its first tab's
    key on the item's own line. Not a row (`- [`), a separator or a header (a
    header with a colon is quoted, so it is no key)."""
    body = _strip_comment(line).strip()
    if not body.startswith("- ") or body[2:].lstrip().startswith(("[", '"-"', "'-'")):
        return False
    m = _KEY_LINE.match(_strip_comment(line))
    return bool(m and m.group(2))


def _block_end(lines: list[str], i: int, stop: int) -> int:
    """One past the last line of the item at line `i`: the lines below it that
    sit deeper (a switch's tabs, a block-style row). Blank lines at its end
    are not its."""
    base = _indent(lines[i])
    last = i
    for j in range(i + 1, stop):
        if not lines[j].strip():
            continue
        if _indent(lines[j]) <= base:
            break
        last = j
    return last + 1


def _open_empty(lines: list[str], i: int) -> None:
    """A tab's key line `Name: []` made `Name:`, so items can go under it."""
    body = _strip_comment(lines[i]).rstrip()
    if body.endswith("[]"):
        lines[i] = _with_comment(lines[i], body[:-2].rstrip())


def _gap(lines: list[str], dash_i: int, before) -> tuple[int, str]:
    """(the line a new layout item goes in at, its indent) for a `before` gap.

    `k` is above item k, in k's list; `after:k` below item k (below its whole
    block, a switch's too), still in k's list; `in:k:t` in tab t of the switch
    at item k — the gap an empty tab has, as it has no item to name; "end"
    appends to the layout. Two forms for "between", because in a **tabbed**
    layout the gap below tab A's last item and the gap above tab B's first
    item are the same place in the item list, but not in the file — tab B's key
    sits between them. `lines` may change: an empty tab's `[]` goes."""
    items = _item_line_indices(lines, dash_i)
    stop = _section_end(lines, dash_i)
    text = str(before or "end")
    if text.startswith("in:"):
        k, tab = (int(n) for n in text[3:].split(":"))
        switch = _switch_at(lines, items[k], stop) if 0 <= k < len(items) else None
        if switch is None or not 0 <= tab < len(switch["tabs"]):
            raise ConfigEditError("no such tab")
        found = switch["tabs"][tab]
        _open_empty(lines, found["key"])
        content = [j for j in range(found["key"] + 1, found["stop"]) if lines[j].strip()]
        return (content[-1] + 1 if content else found["key"] + 1), " " * (switch["kcol"] + 2)
    if text.startswith("after:"):
        k = int(text[len("after:"):])
        if 0 <= k < len(items):
            return _block_end(lines, items[k], stop), " " * _indent(lines[items[k]])
    elif text != "end":
        k = int(text)
        if 0 <= k < len(items):
            return items[k], " " * _indent(lines[items[k]])
    # The end: below the layout's last item, as deep as its shallowest items.
    if not items:
        return dash_i + 1, "  "
    top = min(_indent(lines[i]) for i in items)
    last = [i for i in items if _indent(lines[i]) == top][-1]
    return _block_end(lines, last, stop), " " * top


def _top_gap(lines: list[str], dash_i: int, at_indent: str) -> None:
    """A dashboard tab's key goes between the layout's own items, not in a switch."""
    items = _item_line_indices(lines, dash_i)
    if items and len(at_indent) > min(_indent(lines[i]) for i in items):
        raise ConfigEditError("A tab of the dashboard goes between its rows, not in a switch.")


def _insert_layout_row(text: str, cid: str, before) -> str:
    """Insert a new single-chart row. `before` is a layout-item index to insert
    above, or "end" to append after the last item."""
    lines = text.split("\n")
    di = _section_i(lines, "layout")
    insert_at, indent = _gap(lines, di, before)
    spliced = lines[:insert_at] + [f'{indent}- ["@30", "{cid}:1"]'] + lines[insert_at:]
    return "\n".join(spliced)


def _yaml_inline_str(s: str) -> str:
    """Header text as a YAML scalar: emitted raw when it's plainly a safe string,
    double-quoted (JSON, which is valid YAML) otherwise, so a colon or a leading
    special char can't turn the item into a mapping or break parsing."""
    if re.fullmatch(r"[A-Za-z][A-Za-z0-9 _./()%&+'?!,]*", s) and ":" not in s:
        return s
    return json.dumps(s, ensure_ascii=False)


def _header_line_indices(lines: list[str], dash_i: int) -> list[int]:
    """Line indices of header items (plain-string list items) under `layout:`,
    in document order — i.e. not rows (`- [`) and not separators (`- "-"`)."""
    out = []
    for i in range(dash_i + 1, len(lines)):
        ln = lines[i]
        if ln.strip() == "":
            continue
        if len(ln) - len(ln.lstrip()) == 0 and ln.rstrip().endswith(":"):
            break
        s = ln.strip()
        if not s.startswith("- "):
            continue
        rest = s[2:].strip()
        if rest.startswith("[") or rest in ('"-"', "'-'", "-") or _is_switch_line(ln):
            continue
        out.append(i)
    return out


def set_header_text(text: str, index: int, new_text: str) -> str:
    """Rename the `index`-th header in the layout to `new_text`."""
    new_text = new_text.strip()
    if not new_text:
        raise ConfigEditError("header text cannot be empty")
    lines = text.split("\n")
    di = _section_i(lines, "layout")
    headers = _header_line_indices(lines, di)
    if not (0 <= index < len(headers)):
        raise ConfigEditError(f"header {index} not found")
    ln = lines[headers[index]]
    indent = ln[:len(ln) - len(ln.lstrip())]
    lines[headers[index]] = _with_comment(ln, f"{indent}- {_yaml_inline_str(new_text)}")
    result = "\n".join(lines)

    from fireflyer.dashboard import Dashboard

    Dashboard.from_yaml(result)
    return result


def insert_layout_item(text: str, kind: str, before) -> str:
    """Insert a header or separator into the layout. `kind` is 'header' (a plain
    string item, defaulting to "New header") or 'separator' (the `"-"` item).
    `before` is a layout-item index to insert above, or "end" to append."""
    lines = _open_section(text, "layout").split("\n")
    di = _section_i(lines, "layout")
    if kind not in ("header", "separator"):
        raise ConfigEditError(f"unknown layout item {kind!r}")
    insert_at, indent = _gap(lines, di, before)
    new_line = f"{indent}- New header" if kind == "header" else f'{indent}- "-"'
    new_text = "\n".join(lines[:insert_at] + [new_line] + lines[insert_at:])

    from fireflyer.dashboard import Dashboard

    Dashboard.from_yaml(new_text)
    return new_text


def _item_line(lines: list[str], dash_i: int, index: int) -> int:
    """Line of the layout item at full-list index `index`, guarded to a header
    or separator — rows (`- [ ... ]`) move/delete through their charts, not here."""
    items = _item_line_indices(lines, dash_i)
    if not (0 <= index < len(items)):
        raise ConfigEditError(f"layout item {index} not found")
    li = items[index]
    if lines[li].lstrip()[2:].lstrip().startswith("[") or _is_switch_line(lines[li]):
        raise ConfigEditError("only headers and separators move or delete this way")
    return li


def move_layout_item(text: str, index: int, before) -> str:
    """Move the header/separator at layout-item `index` to before layout-item
    `before` (or "end"). Only between-item gaps are valid targets — a header or
    separator never lives inside a row."""
    lines = text.split("\n")
    di = _section_i(lines, "layout")
    src = _item_line(lines, di, index)
    insert_at, indent = _gap(lines, di, before)
    line = lines.pop(src)
    if insert_at > src:            # removing the source shifted everything below up
        insert_at -= 1
    lines.insert(insert_at, indent + line.lstrip())
    result = "\n".join(lines)

    from fireflyer.dashboard import Dashboard

    Dashboard.from_yaml(result)
    return result


def delete_layout_item(text: str, index: int) -> str:
    """Remove the header/separator at layout-item `index`."""
    lines = text.split("\n")
    di = _section_i(lines, "layout")
    del lines[_item_line(lines, di, index)]
    result = "\n".join(lines)

    from fireflyer.dashboard import Dashboard

    Dashboard.from_yaml(result)
    return result


# --- tabs ---------------------------------------------------------------------
#
# `layout:` is either a flat list of layout items or a **mapping** of tab
# name -> layout list. A tab acts as a section delimiter: it owns every row from
# its key line down to the next tab key. All the ops below are line-surgery on
# that structure, re-validated through `Dashboard.from_yaml`. Because tab keys
# sit one indent level *above* their rows, the flat row/item scanners
# (`_row_line_indices`, `_item_line_indices`) still collect everything across
# tabs in document order — so the existing chart/row gestures keep working.


def _section_end(lines: list[str], dash_i: int) -> int:
    """Index one past the last line of the `layout:` section (the next
    top-level key, or EOF)."""
    for i in range(dash_i + 1, len(lines)):
        ln = lines[i]
        if ln.strip() == "" or ln.lstrip().startswith("#"):
            continue
        if len(ln) - len(ln.lstrip()) == 0:
            return i
    return len(lines)


def _dashboard_indent(lines: list[str], dash_i: int) -> int:
    """Indent of the shallowest content under `layout:` — the tab-key indent
    when tabbed, or the item indent when flat. Defaults to 2."""
    for i in range(dash_i + 1, _section_end(lines, dash_i)):
        ln = lines[i]
        if ln.strip() == "" or ln.lstrip().startswith("#"):
            continue
        return len(ln) - len(ln.lstrip())
    return 2


def _tab_key_line_indices(lines: list[str], dash_i: int) -> list[int]:
    """Line indices of tab keys (mapping keys at the base indent that aren't
    list items) under `layout:`, in document order. Empty when the dashboard
    is flat — so it doubles as the tabbed/flat test."""
    base = _dashboard_indent(lines, dash_i)
    out = []
    for i in range(dash_i + 1, _section_end(lines, dash_i)):
        ln = lines[i]
        if ln.strip() == "" or ln.lstrip().startswith("#"):
            continue
        indent = len(ln) - len(ln.lstrip())
        if indent == base and not ln.lstrip().startswith("- "):
            out.append(i)
    return out


def tab_names(text: str) -> list[str]:
    """Tab names in order (for the delete-first confirm listing). [] when flat."""
    from fireflyer.dashboard import Dashboard

    return [t.name for t in (Dashboard.from_yaml(text).tabs or [])]


def add_first_tab(text: str, name: str = "New tab") -> str:
    """Convert a flat dashboard into a single-tab one: wrap the whole layout in a
    `<name>:` key (rows indent one level deeper). The editor renames it in place
    afterwards."""
    lines = text.split("\n")
    di = _section_i(lines, "layout")
    if _tab_key_line_indices(lines, di):
        raise ConfigEditError("dashboard already has tabs")
    end = _section_end(lines, di)
    body = lines[di + 1:end]
    if not any(ln.strip() for ln in body):
        raise ConfigEditError("dashboard is empty — nothing to put in a tab")
    indented = ["  " + ln if ln.strip() else ln for ln in body]
    key_line = f"  {_yaml_inline_str(name)}:"
    result = "\n".join(lines[:di + 1] + [key_line] + indented + lines[end:])

    from fireflyer.dashboard import Dashboard

    Dashboard.from_yaml(result)
    return result


def insert_tab(text: str, before, name: str = "New tab") -> str:
    """Add a tab by inserting a `<name>:` key at the `before` gap (a layout-item
    index). Splits the current tab there: rows below become the new tab, rows
    above stay in the previous one (indentation already nests them)."""
    lines = text.split("\n")
    di = _section_i(lines, "layout")
    if not _tab_key_line_indices(lines, di):
        raise ConfigEditError("dashboard is not tabbed yet; add the first tab first")
    base = _dashboard_indent(lines, di)
    key_line = f"{' ' * base}{_yaml_inline_str(name)}:"
    insert_at, indent = _gap(lines, di, before)
    _top_gap(lines, di, indent)
    result = "\n".join(lines[:insert_at] + [key_line] + lines[insert_at:])

    from fireflyer.dashboard import Dashboard

    Dashboard.from_yaml(result)
    return result


def set_tab_text(text: str, index: int, new_name: str) -> str:
    """Rename the `index`-th tab."""
    new_name = new_name.strip()
    if not new_name:
        raise ConfigEditError("tab name cannot be empty")
    lines = text.split("\n")
    di = _section_i(lines, "layout")
    keys = _tab_key_line_indices(lines, di)
    if not (0 <= index < len(keys)):
        raise ConfigEditError(f"tab {index} not found")
    ln = lines[keys[index]]
    indent = ln[:len(ln) - len(ln.lstrip())]
    lines[keys[index]] = _with_comment(ln, f"{indent}{_yaml_inline_str(new_name)}:")
    result = "\n".join(lines)

    from fireflyer.dashboard import Dashboard

    Dashboard.from_yaml(result)
    return result


def reorder_tab(text: str, index: int, to: int) -> str:
    """Move the `index`-th tab — its key and every row under it, as one block —
    to before tab `to` (or after the last tab when `to` is the tab count).
    Unlike `move_tab`, no row changes tabs: the tabs swap places, content and
    all, so the first tab can move too. Blank lines between tabs stay between
    tabs; everything inside a block keeps its formatting and comments."""
    lines = text.split("\n")
    di = _section_i(lines, "layout")
    keys = _tab_key_line_indices(lines, di)
    n = len(keys)
    if not (0 <= index < n) or not (0 <= to <= n):
        raise ConfigEditError(f"no tab {index if not 0 <= index < n else to}")
    if to in (index, index + 1):
        return text                                   # already there
    end = _section_end(lines, di)
    # Each block runs from its key to the next key; trailing blank lines are
    # the gap between tabs, not part of the tab.
    blocks, gaps = [], []
    for k, start in enumerate(keys):
        stop = keys[k + 1] if k + 1 < n else end
        block = lines[start:stop]
        tail = 0
        while len(block) - tail > 1 and not block[len(block) - 1 - tail].strip():
            tail += 1
        blocks.append(block[: len(block) - tail])
        gaps.append(block[len(block) - tail:])
    between = next((g for g in gaps[:-1] if g), [])     # how tabs were spaced
    order = list(range(n))
    order.pop(index)
    order.insert(to if to < index else to - 1, index)
    body = []
    for pos, k in enumerate(order):
        body += blocks[k]
        if pos < n - 1:
            body += between
    body += gaps[-1]                                     # what led to the next key
    result = "\n".join(lines[: keys[0]] + body + lines[end:])

    from fireflyer.dashboard import Dashboard

    Dashboard.from_yaml(result)
    return result


def move_tab(text: str, index: int, before) -> str:
    """Move the `index`-th tab's key line to the `before` gap (a layout-item
    index). Delimiter-style: the rows that then fall under it become its content,
    so the move both reorders and repositions the tab boundary. An invalid result
    (orphaned rows, an emptied tab) is rejected by re-validation."""
    lines = text.split("\n")
    di = _section_i(lines, "layout")
    keys = _tab_key_line_indices(lines, di)
    if not (0 <= index < len(keys)):
        raise ConfigEditError(f"tab {index} not found")
    if index == 0:
        # Moving the first tab's key down orphans the rows above it — there'd be
        # no tab owning them. The editor hides its move button; guard anyway.
        raise ConfigEditError("the first tab can't be moved")
    src = keys[index]
    insert_at, indent = _gap(lines, di, before)
    _top_gap(lines, di, indent)
    line = lines.pop(src)
    if insert_at > src:            # removing the source shifted everything below up
        insert_at -= 1
    lines.insert(insert_at, line)
    result = "\n".join(lines)

    from fireflyer.dashboard import Dashboard

    Dashboard.from_yaml(result)
    return result


def delete_tab(text: str, index: int) -> str:
    """Remove a tab. The **first** tab dissolves *all* tabs back to a flat list
    (rows dedent one level); any other tab merges its rows into the previous tab
    (just drop its key line)."""
    lines = text.split("\n")
    di = _section_i(lines, "layout")
    keys = _tab_key_line_indices(lines, di)
    if not (0 <= index < len(keys)):
        raise ConfigEditError(f"tab {index} not found")

    if index == 0:
        base = _dashboard_indent(lines, di)
        end = _section_end(lines, di)
        key_set = set(keys)
        # Nesting step = how much deeper rows sit than the tab key.
        step = 2
        for i in range(di + 1, end):
            if lines[i].lstrip().startswith("- "):
                step = (len(lines[i]) - len(lines[i].lstrip())) - base
                break
        body = []
        for i in range(di + 1, end):
            ln = lines[i]
            if i in key_set:
                continue                       # drop every tab key
            if ln.strip() == "":
                body.append(ln)
                continue
            indent = len(ln) - len(ln.lstrip())
            body.append(" " * max(base, indent - step) + ln.lstrip())
        result = "\n".join(lines[:di + 1] + body + lines[end:])
    else:
        del lines[keys[index]]
        result = "\n".join(lines)

    from fireflyer.dashboard import Dashboard

    Dashboard.from_yaml(result)
    return result


# --- switches -----------------------------------------------------------------
#
# A switch is a mapping item of a layout list — tab name -> layout list — at
# any depth: `- Revenue:` holds its first tab's key, the other keys sit under
# it, one column right of the `-`. The editor names a switch by its item index
# (its `- Name:` line among the layout's `- ` lines) and a tab by its place.
# Each edit rebuilds the switch's block from its tabs, re-validated through
# `Dashboard.from_yaml`.


def _switch_at(lines: list[str], i: int, stop: int) -> dict | None:
    """The switch whose `- Name:` line is `i`: its indent, the column of its
    keys, where its block ends, and each tab — its key line, key, comment and
    where its rows stop. None when line `i` is no switch."""
    if not _is_switch_line(lines[i]):
        return None
    m = _KEY_LINE.match(_strip_comment(lines[i]))
    kcol = len(m.group(1)) + len(m.group(2))
    end = _block_end(lines, i, stop)
    keys = [i] + [
        j for j in range(i + 1, end)
        if lines[j].strip() and not lines[j].lstrip().startswith(("#", "- "))
        and _indent(lines[j]) == kcol
    ]
    tabs = []
    for n, k in enumerate(keys):
        body = _strip_comment(lines[k])
        key = _KEY_LINE.match(body)
        at = _comment_at(lines[k])
        tab_stop = keys[n + 1] if n + 1 < len(keys) else end
        tabs.append({
            "key": k, "text": key.group(3), "value": body[key.end():].strip(),
            "comment": "" if at is None else lines[k][at:].strip(),
            "stop": tab_stop, "rows": lines[k + 1:tab_stop],
        })
    return {"line": i, "indent": len(m.group(1)), "kcol": kcol, "end": end, "tabs": tabs}


def _empty(tab: dict) -> bool:
    """No item: no row under the key, and none written after it (`Pie: []`)."""
    rows = tab["rows"]
    return tab.get("value", "") in ("", "[]") and not any(
        ln.strip() and not ln.lstrip().startswith("#") for ln in rows
    )


def _tab_name(key: str) -> str:
    return str(yaml.safe_load(key)) if key[:1] in "'\"" else key.strip()


def _switch_lines(switch: dict, tabs: list[dict]) -> list[str]:
    """The block of `switch` with these `tabs`: one tab left, the switch goes and
    its rows take its place; none, the block goes."""
    if not tabs:
        return []
    if len(tabs) == 1 and switch.get("dissolve"):
        rows = tabs[0]["rows"]
        content = [ln for ln in rows if ln.strip()]
        shift = min(_indent(ln) for ln in content) - switch["indent"] if content else 0
        return [ln[shift:] if ln.strip() and _indent(ln) >= shift else ln for ln in rows]
    out = []
    for n, tab in enumerate(tabs):
        head = " " * switch["indent"] + "- " if n == 0 else " " * (switch["indent"] + 2)
        # A tab written on its key's line (`Pie: [["@30", "pie"]]`) keeps it.
        value = tab.get("value") if tab.get("value") not in (None, "", "[]") else ("[]" if _empty(tab) else "")
        line = f"{head}{tab['text']}:" + (f" {value}" if value else "")
        out.append(line + (f"  {tab['comment']}" if tab["comment"] else ""))
        out += tab["rows"]
    while out and not out[-1].strip():
        out.pop()                                  # the gap below stays the list's
    return out


def _edit_switch(text: str, item: int, change) -> str:
    """Rebuild the switch at layout item `item` with `change(switch, tabs)`'s
    tabs, and validate."""
    from fireflyer.dashboard import Dashboard

    lines = text.split("\n")
    di = _section_i(lines, "layout")
    items = _item_line_indices(lines, di)
    switch = _switch_at(lines, items[item], _section_end(lines, di)) if 0 <= item < len(items) else None
    if switch is None:
        raise ConfigEditError("no such switch")
    tabs = change(switch, [dict(tab) for tab in switch["tabs"]])
    lines[switch["line"]:switch["end"]] = _switch_lines(switch, tabs)
    result = "\n".join(lines)
    Dashboard.from_yaml(result)
    return result


def _tab_of(tabs: list[dict], index: int) -> dict:
    if not 0 <= index < len(tabs):
        raise ConfigEditError(f"tab {index} not found")
    return tabs[index]


def insert_switch(text: str, before, name: str = "New tab") -> str:
    """Add a switch at the `before` gap: the items below it, in that list, are
    its first tab (named `name`; the editor then asks for a real name). At the
    end of a list the tab is empty."""
    from fireflyer.dashboard import Dashboard

    lines = _open_section(text, "layout").split("\n")
    di = _section_i(lines, "layout")
    at, indent = _gap(lines, di, before)
    stop = _section_end(lines, di)
    end = at
    for j in range(at, stop):
        if lines[j].strip() and _indent(lines[j]) < len(indent):
            break                                  # the list ends: a key, or a shallower item
        if lines[j].strip() and _indent(lines[j]) == len(indent) and not lines[j].lstrip().startswith(("- ", "#")):
            break                                  # a tab key at the items' column
        end = j + 1
    while end > at and not lines[end - 1].strip():
        end -= 1
    moved = lines[at:end]
    head = f"{indent}- {_yaml_inline_str(name)}:" + ("" if moved else " []")
    block = [head] + ["    " + ln if ln.strip() else ln for ln in moved]
    result = "\n".join(lines[:at] + block + lines[end:])
    Dashboard.from_yaml(result)
    return result


def add_switch_tab(text: str, item: int, name: str = "New tab") -> str:
    """A new, empty tab at the end of the switch at layout item `item`."""
    def change(switch, tabs):
        return tabs + [{"text": _yaml_inline_str(name), "comment": "", "rows": []}]
    return _edit_switch(text, item, change)


def set_switch_tab_text(text: str, item: int, index: int, new_name: str) -> str:
    """Rename tab `index` of the switch at layout item `item`."""
    new_name = new_name.strip()
    if not new_name:
        raise ConfigEditError("tab name cannot be empty")

    def change(switch, tabs):
        _tab_of(tabs, index)["text"] = _yaml_inline_str(new_name)
        return tabs
    return _edit_switch(text, item, change)


def reorder_switch_tab(text: str, item: int, index: int, to: int) -> str:
    """Move tab `index` of a switch, rows and all, to before tab `to` (after the
    last one when `to` is the tab count)."""
    def change(switch, tabs):
        moving = _tab_of(tabs, index)
        if not 0 <= to <= len(tabs):
            raise ConfigEditError(f"no tab {to}")
        order = tabs[:index] + tabs[index + 1:]
        order.insert(to if to < index else to - 1, moving)
        for tab in order:                          # blank lines are a gap, not a tab's
            while tab["rows"] and not tab["rows"][-1].strip():
                tab["rows"] = tab["rows"][:-1]
        return order
    return _edit_switch(text, item, change)


def delete_switch_tab(text: str, item: int, index: int) -> str:
    """Remove tab `index` of a switch: its rows go to the tab before it (the
    first tab's to the tab after it). A switch with one tab left goes, and its
    rows take its place."""
    def change(switch, tabs):
        _tab_of(tabs, index)
        switch["dissolve"] = True
        if len(tabs) > 1:
            into = tabs[index - 1] if index > 0 else tabs[1]
            gone = tabs[index]
            into["rows"] = into["rows"] + gone["rows"] if index > 0 else gone["rows"] + into["rows"]
            if not _empty({"rows": gone["rows"]}):
                into["value"] = ""
        return [tab for n, tab in enumerate(tabs) if n != index] if len(tabs) > 1 else tabs
    return _edit_switch(text, item, change)


def _settle_switches(before: str, after: str) -> str:
    """After a chart moved or went: a switch's tab that it emptied goes, and a
    switch left with one tab goes too, its rows in its place. A tab that was
    empty before (just added) stays."""
    def shape(text):
        lines = text.split("\n")
        try:
            di = _section_i(lines, "layout")
        except ConfigEditError:
            return lines, -1, []
        stop = _section_end(lines, di)
        found = [_switch_at(lines, i, stop) for i in range(di + 1, stop)]
        return lines, di, [s for s in found if s is not None]

    _, _, old = shape(before)
    lines, di, switches = shape(after)
    if len(old) != len(switches):
        return after
    was_empty = [{_tab_name(t["text"]): _empty(t) for t in s["tabs"]} for s in old]
    for n in reversed(range(len(switches))):
        switch = shape("\n".join(lines))[2][n]
        tabs = [
            t for t in switch["tabs"]
            if not (_empty(t) and was_empty[n].get(_tab_name(t["text"])) is False)
        ]
        if len(tabs) == len(switch["tabs"]):
            continue
        switch["dissolve"] = len(tabs) == 1
        lines[switch["line"]:switch["end"]] = _switch_lines(switch, tabs)
    return "\n".join(lines)


def _add_to_layout_row(text: str, cid: str, ordinal: int) -> str:
    """Append a cell to an existing row (weight 1, since widths are proportions)."""
    lines = text.split("\n")
    di = _section_i(lines, "layout")
    rows = _row_line_indices(lines, di)
    if not (0 <= ordinal < len(rows)):
        raise ConfigEditError(f"row {ordinal} not found")
    ln = lines[rows[ordinal]]
    body = _strip_comment(ln)
    pos = body.rindex("]")
    lines[rows[ordinal]] = _with_comment(ln, body[:pos] + f', "{cid}:1"' + body[pos:])
    return "\n".join(lines)


def _remove_from_layout(text: str, cid: str) -> str:
    """Drop `cid`'s cell from every row it appears in; delete rows left empty."""
    lines = text.split("\n")
    di = _section_i(lines, "layout")
    row_idx = set(_row_line_indices(lines, di))
    out = []
    for i, ln in enumerate(lines):
        if i not in row_idx:
            out.append(ln)
            continue
        toks = _row_tokens(ln)                        # ["@h", "a:1", "b:2", ...]
        widgets = toks[1:]
        kept = [w for w in widgets if w.split(":", 1)[0] != cid]
        if len(kept) == len(widgets):
            out.append(ln)                            # cid not in this row
        elif kept:
            indent = ln[:len(ln) - len(ln.lstrip())]
            arr = ", ".join(f'"{t}"' for t in [toks[0], *kept])
            out.append(_with_comment(ln, f"{indent}- [{arr}]"))
        # else: row now has no widgets -> drop the line entirely
    return "\n".join(out)


def _remove_chart_block(text: str, cid: str) -> str:
    lines = text.split("\n")
    start, end, _ = _find_block(lines, cid)
    if end < len(lines) and lines[end].strip() == "":
        end += 1                                       # swallow one trailing blank
    del lines[start:end]
    return "\n".join(lines)


def delete_chart(text: str, cid: str) -> str:
    """Remove a chart: its `charts:` block and every layout placement (rows left
    empty are deleted). Returns the new YAML, validated."""
    config = _load(text)
    if cid not in (config.get("charts") or {}):
        raise ConfigEditError(f"unknown chart {cid!r}")
    before = text
    text = _remove_from_layout(text, cid)
    text = _drop_empty_tabs(text)   # a tab emptied by the delete dissolves
    text = _settle_switches(before, text)
    text = _remove_chart_block(text, cid)

    from fireflyer.dashboard import Dashboard

    Dashboard.from_yaml(text)
    return text


def _row_tokens(line: str) -> list[str]:
    """Quoted tokens of a flow row line: [height, "id:w", ...] — not its
    comment's."""
    return re.findall(r'"([^"]*)"', _strip_comment(line))


def _rebuild_row(indent: str, height: str, widgets: list[str]) -> str:
    arr = ", ".join(f'"{t}"' for t in [height, *widgets])
    return f"{indent}- [{arr}]"


def _tid(token: str) -> str:
    """Chart id of a widget token, with or without a `:width` suffix."""
    return token.split(":", 1)[0]


def _fmt_w(w: float) -> str:
    """Format a width: integers stay integers, otherwise trim to 3 decimals."""
    return str(int(round(w))) if abs(w - round(w)) < 1e-9 else str(round(w, 3))


def _col_span(spec: str) -> tuple[int, int]:
    """(start0, span) from a CSS grid-column/-row value: '3' or '2 / span 2'."""
    if "/" in spec:
        start, rest = spec.split("/", 1)
        return int(start) - 1, int(rest.strip().split()[-1])
    return int(spec) - 1, 1


def _dashboard_rows(text: str):
    """(lines, metas) where each row meta is {i, height, tokens, indent}."""
    lines = text.split("\n")
    di = _section_i(lines, "layout")
    metas = []
    for i in _row_line_indices(lines, di):
        toks = _row_tokens(lines[i])
        metas.append({
            "i": i, "height": toks[0], "tokens": toks[1:],
            "indent": lines[i][:len(lines[i]) - len(lines[i].lstrip())],
        })
    return lines, metas


def _emit(lines: list[str], metas: list[dict]) -> str:
    """Re-emit changed row lines (dropping emptied rows), keep everything else."""
    by_line = {m["i"]: m for m in metas}
    out = []
    for i, ln in enumerate(lines):
        m = by_line.get(i)
        if m is None:
            out.append(ln)
        elif m["tokens"]:
            out.append(_with_comment(ln, _rebuild_row(m["indent"], m["height"], m["tokens"])))
        # else: emptied row -> drop
    return "\n".join(out)


def _repair(metas: list[dict]) -> None:
    """Dissolve any span a move left invalid: a chart in several rows is kept only
    in its fullest row (the other occurrences are dropped), so the span collapses
    to where it fits best."""
    occ: dict[str, list[int]] = {}
    for mi, m in enumerate(metas):
        for t in m["tokens"]:
            occ.setdefault(_tid(t), []).append(mi)
    for cid, mis in occ.items():
        if len(mis) < 2:
            continue
        keep = max(mis, key=lambda mi: len(metas[mi]["tokens"]))
        for mi in mis:
            if mi != keep:
                metas[mi]["tokens"] = [t for t in metas[mi]["tokens"] if _tid(t) != cid]


def _drop_empty_tabs(text: str) -> str:
    """Remove any tab whose rows were all moved away — a move that empties a tab
    dissolves it (its key line goes). No-op on a flat dashboard."""
    lines = text.split("\n")
    try:
        di = _section_i(lines, "layout")
    except ConfigEditError:
        return text
    keys = _tab_key_line_indices(lines, di)
    if not keys:
        return text
    end = _section_end(lines, di)
    bounds = keys + [end]
    drop = {
        keys[n]
        for n in range(len(keys))
        if not any(
            lines[j].lstrip().startswith("- ")
            for j in range(keys[n] + 1, bounds[n + 1])
        )
    }
    if not drop:
        return text
    return "\n".join(ln for i, ln in enumerate(lines) if i not in drop)


def _finalize(text: str, before: str) -> str:
    """Validate the moved layout; drop tabs a move emptied (`before` is the
    text before it), and if a span was broken, dissolve it and re-check."""
    from fireflyer.dashboard import Dashboard

    text = _settle_switches(before, _drop_empty_tabs(text))
    try:
        Dashboard.from_yaml(text)
        return text
    except DashboardError:
        lines, metas = _dashboard_rows(text)
        _repair(metas)
        repaired = _settle_switches(before, _drop_empty_tabs(_emit(lines, metas)))
        Dashboard.from_yaml(repaired)   # re-raise if still invalid
        return repaired


def move_placement(text: str, src_cid: str, dst_cid: str, position: str) -> str:
    """Move `src_cid`'s cell next to `dst_cid` (`position` 'before'/'after').

    Span-aware: if `dst_cid` spans several rows (a merge), the newcomer adopts the
    span — inserted as `src:1` in the topmost row and **bare** in the others, so
    it inherits and spans too. Otherwise it's a plain single-row insert (`src:1`)
    and the renderer refills the neighbours automatically. A source row emptied by
    the move is dropped."""
    if src_cid == dst_cid or not src_cid or not dst_cid:
        return text
    lines, metas = _dashboard_rows(text)

    if not any(_tid(t) == src_cid for m in metas for t in m["tokens"]):
        raise ConfigEditError(f"chart {src_cid!r} not in the layout")

    # Pull the moving chart out of every row it's in (covers a spanned source).
    for m in metas:
        m["tokens"] = [t for t in m["tokens"] if _tid(t) != src_cid]

    # Every row that still holds the target, with the target's index in it. More
    # than one row means the target spans (a merge) -> the newcomer adopts it.
    dst_hits = [(mi, idx) for mi, m in enumerate(metas)
                for idx, t in enumerate(m["tokens"]) if _tid(t) == dst_cid]
    if not dst_hits:
        raise ConfigEditError(f"chart {dst_cid!r} not in the layout")

    off = 1 if position == "after" else 0
    if len(dst_hits) > 1:
        # Adopt the span: `src:1` in the topmost row, bare `src` in the rest.
        for n, (mi, idx) in enumerate(dst_hits):
            metas[mi]["tokens"].insert(idx + off, f"{src_cid}:1" if n == 0 else src_cid)
    else:
        mi, idx = dst_hits[0]
        metas[mi]["tokens"].insert(idx + off, f"{src_cid}:1")

    return _finalize(_emit(lines, metas), text)


def move_to_new_row(text: str, cid: str, before) -> str:
    """Move `cid` out of its current row(s) into a **new** single-chart row.
    `before` is a gap (`_gap`: above, below or into an empty tab, so it can land
    around a header, a separator or in a switch), or "end". Removes every
    occurrence (covers a merged source); an emptied row is dropped."""
    if not cid:
        return text
    lines = text.split("\n")
    di = _section_i(lines, "layout")
    rows = _row_line_indices(lines, di)
    if not any(_tid(w) == cid for i in rows for w in _row_tokens(lines[i])[1:]):
        raise ConfigEditError(f"chart {cid!r} not in the layout")
    # A lone chart fills its new row, so the width is irrelevant — emit `:1`.
    at, indent = _gap(lines, di, before)
    lines.insert(at, f'{indent}- ["@30", "{cid}:1"]')
    rows = set(_row_line_indices(lines, di)) - {at}
    out = []
    for i, ln in enumerate(lines):
        toks = _row_tokens(ln) if i in rows else []
        kept = [w for w in toks[1:] if _tid(w) != cid]
        if len(kept) == len(toks[1:]):
            out.append(ln)                            # not a row, or cid not in it
        elif kept:
            out.append(_with_comment(ln, _rebuild_row(ln[:_indent(ln)], toks[0], kept)))
        # else: emptied row -> drop
    return _finalize("\n".join(out), text)


def _adjacent_below(lines: list[str], metas: list[dict], mi: int) -> int | None:
    """Meta index of the row directly below `mi` when they're adjacent (nothing
    but blanks/comments between them — a header or separator breaks adjacency)."""
    if mi + 1 >= len(metas):
        return None
    for k in range(metas[mi]["i"] + 1, metas[mi + 1]["i"]):
        s = lines[k].strip()
        if s and not s.startswith("#"):
            return None
    return mi + 1


def move_span(text: str, src_cid: str, dst_cid: str, position: str) -> str:
    """Place `src_cid` as a tall line spanning **`dst`'s whole span plus the row
    directly below it** (merge current row + 1 below). `src:<w>` goes next to
    `dst` in the top row and a bare `src` at the matching spot in every row below,
    so it inherits and spans. If `dst` already spans rows 1-2 and row 3 is
    adjacent, `src` spans rows 1-3. Degrades to a single-row insert when there's
    no adjacent row below. A source row emptied by the move is dropped."""
    if src_cid == dst_cid or not src_cid or not dst_cid:
        return text
    lines, metas = _dashboard_rows(text)
    src_tok = next((t for m in metas for t in m["tokens"] if _tid(t) == src_cid), None)
    if src_tok is None:
        raise ConfigEditError(f"chart {src_cid!r} not in the layout")
    # Keep the chart's current width so the merged column stays the same size.
    src_w = src_tok.split(":", 1)[1] if ":" in src_tok else "1"

    for m in metas:
        m["tokens"] = [t for t in m["tokens"] if _tid(t) != src_cid]

    dst_rows = [mi for mi, m in enumerate(metas)
                if any(_tid(t) == dst_cid for t in m["tokens"])]
    if not dst_rows:
        raise ConfigEditError(f"chart {dst_cid!r} not in the layout")

    off = 1 if position == "after" else 0
    place_at = 0
    for n, mi in enumerate(dst_rows):
        toks = metas[mi]["tokens"]
        di = next(i for i, t in enumerate(toks) if _tid(t) == dst_cid)
        place_at = di + off
        toks.insert(place_at, f"{src_cid}:{src_w}" if n == 0 else src_cid)

    below = _adjacent_below(lines, metas, dst_rows[-1])
    if below is not None:
        toks = metas[below]["tokens"]
        toks.insert(min(place_at, len(toks)), src_cid)   # bare -> inherits -> spans

    return _finalize(_emit(lines, metas), text)


def merge_down(text: str, cid: str) -> str:
    """Extend `cid`'s own span **down by one row**: add a bare `cid` in the row
    directly below its current last row, so it inherits and grows into it
    (current rows + 1). A single-row chart becomes a 2-row line; a 2-row line
    becomes 3. Errors if there's no adjacent chart-row below."""
    if not cid:
        return text
    lines, metas = _dashboard_rows(text)
    cid_rows = [mi for mi, m in enumerate(metas)
                if any(_tid(t) == cid for t in m["tokens"])]
    if not cid_rows:
        raise ConfigEditError(f"chart {cid!r} not in the layout")
    below = _adjacent_below(lines, metas, cid_rows[-1])
    if below is None:
        raise ConfigEditError(f"no row below {cid!r} to merge into")
    last = metas[cid_rows[-1]]["tokens"]
    idx = next(i for i, t in enumerate(last) if _tid(t) == cid)
    toks = metas[below]["tokens"]
    toks.insert(min(idx, len(toks)), cid)   # bare -> inherits -> span grows down
    return _finalize(_emit(lines, metas), text)


def resize_columns(text: str, ordinals: list[int], widths: list[float]) -> str:
    """Rewrite a merge group's column widths after a boundary drag.

    `ordinals` are the group's YAML row ordinals (they share one union column
    grid); `widths` is the new fine-column width vector (the rendered grid
    tracks, in that order). Each cell's new width is the sum of the fine columns
    it spans, so dragging a boundary updates **every** row those columns belong
    to — even when the drag started on an inherited (lower) row. A cell that
    spans down from the row above stays **bare**, so the span holds and the first
    row keeps owning the sizes."""
    from fireflyer.dashboard import Dashboard

    ordinals = [int(o) for o in ordinals]
    widths = [float(w) for w in widths]
    if not ordinals or not widths:
        return text
    # Row ordinals are global across tabs and switches, so search every group —
    # otherwise a column drag in a tab finds no group and silently no-ops (the
    # widths snap back).
    group = next(
        (g for g in Dashboard.from_yaml(text).row_groups() if [o for o, _ in g.tracks] == ordinals),
        None,
    )
    if group is None:
        return text
    placed = {p.chart_id: p for p in group.placements}

    lines, metas = _dashboard_rows(text)
    for gi, ordinal in enumerate(ordinals):
        new_tokens = []
        for token in metas[ordinal]["tokens"]:
            cid = _tid(token)
            p = placed.get(cid)
            if p is None:
                new_tokens.append(token)
                continue
            c0, cspan = _col_span(p.grid_column)
            starts_here = _col_span(p.grid_row)[0] == gi
            if starts_here:                       # this row owns the cell
                new_tokens.append(f"{cid}:{_fmt_w(sum(widths[c0:c0 + cspan]))}")
            else:                                 # inherited span -> keep bare
                new_tokens.append(cid)
        metas[ordinal]["tokens"] = new_tokens

    return _finalize(_emit(lines, metas), text)


def add_chart(text: str, form) -> str:
    """Create a new chart from the submitted add-form and place it in the layout.
    Returns the new YAML (validated), or raises on bad input."""
    config = _load(text)
    ctype = form.get("type") or ""
    cls = CHART_TYPES.get(ctype)
    if cls is None:
        raise ConfigEditError(f"unknown type {ctype!r}")

    cid = _unique_cid(config, ctype)
    kwargs = {p.name: p.parse(form) for p in cls.PARAMS}
    text = _open_section(_open_section(text, "charts"), "layout")
    indent = _charts_child_indent(text.split("\n"))
    block = emit_chart_block(cid, ctype, kwargs, cls.PARAMS, indent)
    text = _insert_chart_block(text, block)

    add_mode = form.get("add_mode") or "row"
    add_index = form.get("add_index") or "end"
    if add_mode == "cell":
        text = _add_to_layout_row(text, cid, int(add_index))
    else:
        text = _insert_layout_row(text, cid, add_index)

    from fireflyer.dashboard import Dashboard

    Dashboard.from_yaml(text)
    return text


# --- the dashboard's default filters ---------------------------------------------


def _filter_line(f: dict) -> str:
    """One default as the flow item it is written as:
    `{column: day, op: between, values: [day-6d, now]}`."""
    return yaml.safe_dump(f, default_flow_style=True, sort_keys=False, width=10_000).strip()


def _top_block(lines: list[str], i: int) -> int:
    """The end (exclusive) of the top-level key at line `i`: up to the next
    line at the left edge, a comment there too, past any blank lines."""
    end = i + 1
    while end < len(lines) and (lines[end].strip() == "" or lines[end][:1] in (" ", "\t")):
        end += 1
    while end > i + 1 and lines[end - 1].strip() == "":
        end -= 1
    return end


def set_default_filters(text: str, filters: list[dict]) -> str:
    """`text` with its top-level `filters:` — the dashboard's defaults — set
    to `filters` (`{column, op, values[, zone]}` each); none removes the key.
    A new one goes after `description:` (or `name:`). An item that stays as
    it was keeps its line, and so its comment."""
    lines = text.split("\n")
    at = next((i for i, ln in enumerate(lines) if re.match(r"filters:(\s|$)", ln)), None)
    old = {}
    if at is not None:
        end = _top_block(lines, at)
        for ln in lines[at + 1:end]:
            body = _strip_comment(ln).strip()
            if body.startswith("- "):
                old.setdefault(body[2:].strip(), ln)
    items = [old.get(_filter_line(f)) or f"  - {_filter_line(f)}" for f in filters]
    block = ["filters:", *items] if filters else []
    if at is not None:
        if not block and at > 0 and lines[at - 1].strip() == "" and end < len(lines) and lines[end].strip() == "":
            end += 1                              # no blank line left behind twice
        return "\n".join(lines[:at] + block + lines[end:])
    if not block:
        return text
    after = next((i for key in ("description", "name") for i, ln in enumerate(lines)
                  if re.match(rf"{key}:(\s|$)", ln)), None)
    if after is None:
        return "\n".join(block + [""] + lines)
    end = _top_block(lines, after)
    return "\n".join(lines[:end] + ["", *block] + lines[end:])
