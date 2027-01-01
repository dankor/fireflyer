"""A dataset's column mapping: the columns charts see, each a formula over the
uploaded ones.

An upload is read with every column as text — a CSV says nothing about types,
and guessing quietly turns `007` into `7`. The mapping then lists the columns
the dataset has, each with a formula over the uploaded columns, in the calc
grammar (`+ - * /`, `str2dt()`, `to_number()`, `to_bool()`, `to_list()`). A
column's type is whatever its formula gives: text as uploaded, a number from
`to_number()`, a date from `str2dt()`, yes / no from `to_bool()`, a list of
text from `to_list()`. It's YAML, edited in a
form or by hand:

    columns:
      id:
        formula: to_number(id)
      order_status:
        formula: status
      total:
        formula: to_number(unit_price) * to_number(qty)
      tags:
        formula: to_list(tags)          # ["a", "b"] -> a list; filtered on what it holds

A column's key is its name; `formula` defaults to the column of that name, and
`name: formula` is the short form. Columns can be renamed (a new key over the
old formula), dropped (left out) or added (a formula over several). Names are
any text, in any script.

`name:` and `description:` are for people: the name shows in place of the
key wherever a column shows (a table's header, a tooltip, the filters, the
pickers), and the description on hover. Plain text: a name is one line of at
most 60 characters, a description at most 500. A change to them only is a new
minor with no build (`only_labels_differ`).

    columns:
      net_amount:
        formula: to_number(amount) - to_number(discount)
        name: Net amount
        description: What the customer paid, after the discount, before tax.

`service: true` marks a **service column**: part of the dataset — on its page,
with its type and values — but never for dashboards. It's built, then left out
of the data charts read, so nothing can use it.

`to_period(<start>, <end>)` makes a **period** of two of the mapping's own
date-and-time columns, its parts (`period.py`) — a whole formula. A part may
be a service column: it then stays in the data, hidden, since the period is
read from it.

    columns:
      check_in: {formula: 'str2dt(check_in, YYYY-MM-DD HH:mm)', service: true}
      check_out: {formula: 'str2dt(check_out, YYYY-MM-DD HH:mm)', service: true}
      stay: {formula: 'to_period(check_in, check_out)', name: Stay}

`permissions:` names the roles that may read the dataset — each `full`, or the
filters that narrow the rows it sees; a role not named may not. Part of the
mapping, so it's versioned with it: a change is the next minor, compared and
restored like the columns.

    permissions:
      viewer:
        - {column: order_status, op: in, values: [paid]}
      admin: full

`source:` — on a dataset whose data comes from a database — names the
connection (by name; its address and password live in the connection manager)
and the SQL. Each refresh runs it into the next upload. Part of the mapping, so
a changed query is versioned, compared and restored like the rest.

    source:
      connection: internal
      query: |-
        select actor, action from activity

`type: dictionary` makes the dataset a **dictionary** (`dictionaries.py`): an
`id` (unique) and a `name` for each item, and other columns — the levels a
filter can choose — all text. Its permissions are `full` or nothing: no role
sees only some of its items. `row_limit:` is how many rows it may have (100 000
when left out); more fail the build. `type: regular`, the default, is left out.

    type: dictionary
    row_limit: 10000

A column of another dataset names a dictionary with `lookup()`, the column
first: its values are that dictionary's ids, and charts show its names. A list
of ids, from the row's own item to the root, makes a **tree column** — from the
upload (`to_list()`), or from a list column of the dictionary, the third
argument.

    columns:
      city:
        formula: lookup(city_id, cities)
      unit:
        formula: lookup(to_list(unit_ids), units)   # or: lookup(unit_id, units, path)

`history:` is how many uploads before the one in use the dataset keeps — 0
(the default, left out) keeps only the one in use. When a version on a new
upload is built, the older uploads past that count are deleted, with their
versions.

    history: 2

Pure functions over Polars frames — the dataset store calls them, and they
test without any storage.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import polars as pl
import functools

import yaml

from fireflyer import filters as filters_mod
from fireflyer import period
from fireflyer import when
from fireflyer.calcs import (CalcError, Lookup, column_name_error, compile_formula, formula_names, lookup_of,
                             lookup_order_error, period_of)

# Polars dtypes of an older, type-guessed dataset that were numbers.
_NUMERIC_DTYPES = ("Int", "UInt", "Float", "Decimal")
# The types a mapping could name before formulas decided them.
_OLD_TYPES = ("string", "numeric", "integer", "float", "boolean", "date", "datetime")
_OLD_NUMERIC = ("numeric", "integer", "float")
# A role's permission that narrows nothing.
FULL = "full"
# `type:` — a dataset is regular (the default, left out) or a dictionary.
REGULAR, DICTIONARY = "regular", "dictionary"
DEFAULT_ROW_LIMIT = 100_000
# The columns every dictionary has.
REQUIRED = ("id", "name")
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_TO_NUMBER_ARG = re.compile(r"\bto_number\(\s*([A-Za-z_][A-Za-z0-9_]*)\s*\)")
_STR2DT_ARG = re.compile(r"\bstr2dt\(\s*([A-Za-z_][A-Za-z0-9_]*)\s*,")
# How long a column's `name:` and `description:` may be.
NAME_LIMIT, DESCRIPTION_LIMIT = 60, 500
# A column's tags: labels a person gives it to find it by. `hidden` is the
# one with a meaning: the column is a service column (`service: true`).
TAG = re.compile(r"[a-z0-9][a-z0-9-]*")
TAG_LIMIT = 30
HIDDEN = "hidden"


class MappingError(ValueError):
    """A mapping that can't be read, or that doesn't fit the upload."""


@dataclass(frozen=True)
class Rule:
    name: str
    formula: str
    service: bool = False             # in the dataset, never in what charts read
    label: str = ""                   # `name:` — what people see in place of the key
    description: str = ""             # `description:` — shown on hover
    tags: tuple[str, ...] = ()        # `tags:` — labels to find it by (`hidden` is `service`)


# --- reading and writing ------------------------------------------------------


def default(sources: list[str], previous: list[Rule] | None = None,
            previous_sources: list[str] | None = None,
            dtypes: dict[str, str] | None = None, zone: str = "") -> list[Rule]:
    """The mapping for a fresh upload: every uploaded column as it is — or,
    re-uploading, the previous mapping carried forward: its columns whose
    formulas still find what they read, then the upload's new columns as they
    are (one dropped before stays dropped). `dtypes`: a typed upload's (a
    query's) — a new column then reads back as its type (`typed_formula`),
    a date with no zone in `zone` (its connection's)."""
    def fresh(s: str) -> Rule:
        return Rule(s, typed_formula(s, dtypes[s], zone) if dtypes and s in dtypes else s)

    if previous is None:
        return _named([fresh(s) for s in sources])
    have = set(sources)
    kept = [r for r in previous if not period_of(r.formula) and formula_names(r.formula) <= have]
    names = {r.name for r in kept}
    kept = [r for r in previous if r in kept or set(period_of(r.formula) or ("",)) <= names]
    seen = set(previous_sources or [])
    taken = {r.name for r in kept}
    return _named(kept + [fresh(s) for s in sources if s not in seen and s not in taken])


def _named(rules: list[Rule]) -> list[Rule]:
    """`rules`, each name checked: an upload whose header has a name a column
    can't take stops here, and says to rename it."""
    for r in rules:
        problem = column_name_error(r.name)
        if problem:
            raise MappingError(f"column {problem}")
    return rules


def from_dtypes(columns: list[tuple[str, str]]) -> list[Rule]:
    """The mapping that keeps a typed upload's types — a type-guessed
    Parquet from before mappings, or a query's result: the mapping reads every
    column as text (`as_text`), and these formulas read each back as it was."""
    return [Rule(n, typed_formula(n, d)) for n, d in columns]


# libyaml's safe loader, when PyYAML has it: the same documents, several times
# faster. Mappings and dataset documents are read on every render.
_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


def safe_load(text):
    """`yaml.safe_load(text)`, faster. Like it, it refuses Python object tags."""
    return yaml.load(text, Loader=_LOADER)


def safe_read(text):
    """`(data, node)` from one parse: the data as `safe_load` gives it, and
    the node tree as `yaml.compose` gives it — for a check that needs what
    the data loses, such as a key that is there twice."""
    loader = _LOADER(text)
    try:
        node = loader.get_single_node()
        return (loader.construct_document(node) if node is not None else None), node
    finally:
        loader.dispose()


def typed_formula(name: str, dtype: str, zone: str = "") -> str:
    """The formula that reads `name`, a `dtype` column turned to text, back
    as that type: numbers `to_number()`, yes / no `to_bool()`, dates and times
    `str2dt()` with the pattern Polars writes them in, lists `to_list()`. A
    date or a time with no zone is in `zone` (a connection's; "" is UTC)."""
    in_zone = f"[{zone}]" if zone and zone != "UTC" else ""
    if dtype.startswith(_NUMERIC_DTYPES):
        return f"to_number({name})"
    if not _NAME.fullmatch(name):
        return name                               # str2dt() & co. take a plain name
    if dtype == "Boolean":
        return f"to_bool({name})"
    if dtype == "Date":
        return f"str2dt({name}, YYYY-MM-DD{in_zone})"
    if dtype.startswith("Datetime"):
        if "time_zone=None" not in dtype:
            return f"str2dt({name}, YYYY-MM-DD HH:mm:ssZ)"
        return f"str2dt({name}, YYYY-MM-DD HH:mm:ss{in_zone})"
    if dtype.startswith(("List", "Array")):
        return f"to_list({name})"
    return name


def parse(text: str, sources: list[str]) -> list[Rule]:
    """The mapping in `text`, checked against the upload's `sources`."""
    try:
        doc = safe_load(text) or {}
    except yaml.YAMLError as exc:
        raise MappingError(f"not valid YAML: {exc}") from exc
    columns = doc.get("columns") if isinstance(doc, dict) else None
    if not isinstance(columns, dict) or not columns:
        raise MappingError("the mapping needs a `columns:` block, one entry per column")
    rules = _named([_rule(str(name), spec) for name, spec in columns.items()])
    _permissions(doc.get("permissions"))          # refuse a bad one here, where it's typed
    _source(doc.get("source"))
    _history(doc.get("history"))
    _check_dictionary(doc, rules)
    have = set(sources)
    _check_periods(rules)
    for r in rules:
        if period_of(r.formula):
            continue
        found = lookup_of(r.formula)
        wrong_order = lookup_order_error(found, have) if found else ""
        if wrong_order:
            raise MappingError(f"column {r.name!r}: {wrong_order}")
        missing = sorted(formula_names(r.formula) - have)
        if missing:
            raise MappingError(
                f"column {r.name!r}: no column {missing[0]!r} in the upload (it has: {', '.join(sources)})"
            )
    return rules


def _check_periods(rules: list[Rule]) -> None:
    """Each `to_period()` names two other columns of the mapping, neither a
    period: a period is read from its parts. Their types are checked when the
    mapping is applied, once they are built."""
    by_name = {r.name: r for r in rules}
    for r in rules:
        found = period_of(r.formula)
        if not found:
            continue
        for part in found:
            if part == r.name or part not in by_name:
                raise MappingError(f"column {r.name!r}: to_period() takes two other columns of this mapping, "
                                   f"and there is no column {part!r}")
            if period_of(by_name[part].formula):
                raise MappingError(f"column {r.name!r}: {part!r} is a period — to_period() takes two dates")


def dump(rules: list[Rule], permissions: dict[str, list[dict]] | None = None,
         source: dict | None = None, history: int = 0, dictionary: int | None = None) -> str:
    """`rules` as the YAML `parse` reads: `type: dictionary` first for a
    dictionary (`dictionary` is its row limit, written when it isn't the
    default; None for a regular dataset), the `source`, if there's one (its
    query as a block, as written), then `history` unless it's 0, then each
    column's formula on its own line — then `permissions` (role -> filters,
    `[]` for full), each filter on one."""
    lines = []
    if dictionary is not None:
        lines.append(f"type: {DICTIONARY}")
        if dictionary != DEFAULT_ROW_LIMIT:
            lines.append(f"row_limit: {dictionary}")
    if source:
        lines += ["source:", f"  connection: {_scalar(source['connection'])}", "  query: |-"]
        lines += [f"    {line}".rstrip() for line in source["query"].strip("\n").splitlines()]
    if history:
        lines.append(f"history: {history}")
    lines.append("columns:")
    for r in rules:
        lines += [f"  {_scalar(r.name)}:", f"    formula: {_scalar(r.formula)}"]
        if r.label:
            lines.append(f"    name: {_scalar(r.label)}")
        if r.description:
            lines += _text_lines("description", r.description)
        if r.tags:
            lines.append(f"    tags: [{', '.join(_scalar(t) for t in r.tags)}]")
        if r.service:
            lines.append("    service: true")
    if permissions:
        lines.append("permissions:")
        for role, filters in permissions.items():
            if not filters:
                lines.append(f"  {_scalar(role)}: {FULL}")
                continue
            lines.append(f"  {_scalar(role)}:")
            lines += [f"    - {_flow(f)}" for f in filters]
    return "\n".join(lines) + "\n"


def permissions(text: str) -> dict[str, list[dict]]:
    """The mapping's `permissions:` — role name -> its filters (`[]`: full).
    Empty when there are none, or the YAML doesn't read."""
    try:
        doc = safe_load(text) or {}
    except yaml.YAMLError:
        return {}
    return _permissions(doc.get("permissions")) if isinstance(doc, dict) else {}


def with_permissions(text: str, grants: dict[str, list[dict]]) -> str:
    """`text` with its `permissions:` replaced by `grants` — its columns,
    source and history as they are."""
    doc = safe_load(text) or {}
    columns = doc.get("columns") if isinstance(doc, dict) else None
    rules = [_rule(str(n), spec) for n, spec in (columns or {}).items()]
    return dump(rules, _permissions(grants), source(text), history(text), dictionary(text))


def rules(text: str) -> list[Rule]:
    """The mapping's columns, each checked on its own but not against an
    upload — what a refresh carries forward to a result that may differ."""
    try:
        doc = safe_load(text) or {}
    except yaml.YAMLError as exc:
        raise MappingError(f"not valid YAML: {exc}") from exc
    return _rules(doc)


def _rules(doc) -> list[Rule]:
    columns = doc.get("columns") if isinstance(doc, dict) else None
    if not isinstance(columns, dict) or not columns:
        raise MappingError("the mapping needs a `columns:` block, one entry per column")
    _history(doc.get("history"))
    return _named([_rule(str(name), spec) for name, spec in columns.items()])


def source(text: str) -> dict | None:
    """The mapping's `source:` — `{connection, query}` — or None: a file
    upload's, or YAML that doesn't read."""
    try:
        doc = safe_load(text) or {}
        return _source(doc.get("source")) if isinstance(doc, dict) else None
    except (yaml.YAMLError, MappingError):
        return None


def history(text: str) -> int:
    """The mapping's `history:` — how many uploads before the one in use to
    keep. 0 when it has none, or the YAML doesn't read."""
    try:
        return _history_of(safe_load(text) or {})
    except yaml.YAMLError:
        return 0


def _history_of(doc) -> int:
    try:
        return _history(doc.get("history")) if isinstance(doc, dict) else 0
    except MappingError:
        return 0


def dictionary(text: str) -> int | None:
    """The row limit of a dictionary's mapping — the default when it writes
    none — or None for a regular dataset, or YAML that doesn't read."""
    try:
        return _dictionary_of(safe_load(text) or {})
    except yaml.YAMLError:
        return None


def _dictionary_of(doc) -> int | None:
    try:
        return _dictionary(doc) if isinstance(doc, dict) else None
    except MappingError:
        return None


def lookups(text: str) -> dict[str, Lookup]:
    """Column -> its `lookup()`, as written: the columns of a mapping that are
    ids of a dictionary. {} when the YAML doesn't read."""
    try:
        return _lookups(safe_load(text) or {})
    except yaml.YAMLError:
        return {}


def _lookups(doc) -> dict[str, Lookup]:
    columns = doc.get("columns") if isinstance(doc, dict) else None
    out = {}
    for name, spec in (columns if isinstance(columns, dict) else {}).items():
        formula = spec.get("formula") if isinstance(spec, dict) else spec
        found = lookup_of(str(formula or ""))
        if found:
            out[str(name)] = found
    return out


# The dictionary of a `lookup()`: its second argument.
LOOKUP_REF = re.compile(
    r"(\blookup\s*\(\s*(?:to_list\s*\([^)]*\)|[^\W\d]\w*)\s*,\s*)([A-Za-z0-9_.:-]+)(?=\s*[,)])")


def rename_lookups(text: str, old: str, new: str) -> str:
    """`text` with each `lookup(…, <old>)` naming `<new>` instead — a renamed
    dictionary, spelled as this mapping spells it."""
    return LOOKUP_REF.sub(lambda m: f"{m.group(1)}{new}" if m.group(2) == old else m.group(0), text)


def _dictionary(doc: dict) -> int | None:
    kind = doc.get("type", REGULAR)
    if kind not in (REGULAR, DICTIONARY):
        raise MappingError(f"`type:` is {REGULAR} or {DICTIONARY}, not {kind!r}")
    limit = doc.get("row_limit")
    if kind == REGULAR:
        if limit is not None:
            raise MappingError("`row_limit:` is for a dictionary (`type: dictionary`)")
        return None
    if limit is None:
        return DEFAULT_ROW_LIMIT
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise MappingError("`row_limit:` is how many rows a dictionary may have: a whole number, 1 or more")
    return limit


def _check_dictionary(doc: dict, rules: list[Rule]) -> None:
    """A dictionary's mapping: an `id` and a `name` column, no `lookup()` (a
    dictionary doesn't use another), no service columns, and permissions that
    are `full` — a role sees all of its items or none."""
    if _dictionary(doc) is None:
        return
    names = {r.name for r in rules}
    missing = [n for n in REQUIRED if n not in names]
    if missing:
        raise MappingError(f"a dictionary needs an `{missing[0]}` column")
    for r in rules:
        if lookup_of(r.formula):
            raise MappingError(f"column {r.name!r}: a dictionary can't use lookup()")
        if r.service:
            raise MappingError(f"column {r.name!r}: a dictionary has no service columns")
    for role, filters in _permissions(doc.get("permissions")).items():
        if filters:
            raise MappingError(f"permissions of {role!r}: a dictionary is `full` or nothing — no filters")


def _history(raw) -> int:
    if raw is None:
        return 0
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 0:
        raise MappingError("`history:` is how many uploads to keep: a whole number, 0 or more")
    return raw


def _source(raw) -> dict | None:
    if raw in (None, {}):
        return None
    if not isinstance(raw, dict) or set(raw) - {"connection", "query"}:
        raise MappingError("`source:` takes a `connection:` and a `query:`")
    connection, query = str(raw.get("connection") or "").strip(), str(raw.get("query") or "").strip()
    if not connection or not query:
        raise MappingError("`source:` needs both a `connection:` (its name) and a `query:` (the SQL)")
    return {"connection": connection, "query": query}


def _permissions(raw) -> dict[str, list[dict]]:
    if raw in (None, {}):
        return {}
    if not isinstance(raw, dict):
        raise MappingError("`permissions:` maps each role to `full` or a list of filters")
    out = {}
    for role, spec in raw.items():
        if spec in (FULL, [], None):
            out[str(role)] = []
            continue
        try:
            found = filters_mod.normalize(spec)
        except filters_mod.FilterError as exc:
            raise MappingError(f"permissions of {role!r}: {exc}") from exc
        # The build counts the rows a role sees: a range that moves with the
        # clock would make that count wrong the next day.
        moving = next((v for f in found for v in f.values if when.is_relative(str(v))), None)
        if moving is not None:
            raise MappingError(f"permissions of {role!r}: a role's dates are fixed, not relative ({moving})")
        out[str(role)] = [f.as_dict() for f in found]
    return out


def _text_lines(key: str, text: str) -> list[str]:
    """`key: text` at a column's depth — a block (`|-`) when it has more
    than one line, so the mapping reads as the text does."""
    if "\n" not in text:
        return [f"    {key}: {_scalar(text)}"]
    return [f"    {key}: |-"] + [f"      {line}".rstrip() for line in text.splitlines()]


def labels(text: str) -> dict[str, tuple[str, str]]:
    """Column -> `(name, description)`, for the columns of a mapping that
    have one. {} when the YAML doesn't read."""
    try:
        return _labels(safe_load(text) or {})
    except yaml.YAMLError:
        return {}


def _labels(doc) -> dict[str, tuple[str, str]]:
    try:
        found = _rules(doc)
    except MappingError:
        return {}
    return {r.name: (r.label, r.description) for r in found if r.label or r.description}


def details(text: str) -> tuple[dict[str, tuple[str, str]], int, int | None, dict[str, Lookup]]:
    """`(labels, history, dictionary, lookups)` of a mapping, from one read
    of its YAML — what a dataset's details need, on every render."""
    try:
        doc = safe_load(text) or {}
    except yaml.YAMLError:
        return {}, 0, None, {}
    return _labels(doc), _history_of(doc), _dictionary_of(doc), _lookups(doc)


def only_labels_differ(before: str, after: str) -> bool:
    """Two mappings that build the same data: they differ in no more than
    the columns' `name:`, `description:` and `tags:` — a text change, with
    no build."""
    try:
        old, new = rules(before), rules(after)
    except MappingError:
        return False
    bare = lambda found: [Rule(r.name, r.formula, r.service) for r in found]  # noqa: E731
    same_rest = (permissions(before), source(before), history(before), dictionary(before)) == (
        permissions(after), source(after), history(after), dictionary(after))
    return same_rest and bare(old) == bare(new)


def _flow(f: dict) -> str:
    """A filter on one line — `{column: status, op: in, values: [paid]}` — in
    its own script."""
    return yaml.safe_dump(f, default_flow_style=True, width=10_000, allow_unicode=True,
                          sort_keys=False).strip()


def renames(before: list[Rule], after: list[Rule]) -> dict[str, str]:
    """Old name -> new name, for each column now called something else — the
    same formula under a new key — which the dashboards using it need rewriting."""
    now = {r.name for r in after}
    by_formula = {r.formula: r.name for r in after}
    return {
        r.name: by_formula[r.formula]
        for r in before
        if r.name not in now and r.formula in by_formula
    }


# Every read of a dataset runs this on each version's mapping, and each call
# writes the mapping again: kept by its text, a result is the same each time.
@functools.lru_cache(maxsize=256)
def upgrade(text: str) -> str:
    """A stored mapping in today's terms and layout. Before formulas a mapping
    keyed the *uploaded* column and gave it a `type` (`numeric`…) and maybe a
    `name`; that becomes the column `name` with formula `<uploaded>` — wrapped
    in `to_number()` when it was numeric. Unreadable text comes back as is."""
    try:
        doc = safe_load(text)
    except yaml.YAMLError:
        return text
    columns = doc.get("columns") if isinstance(doc, dict) else None
    if not isinstance(columns, dict):
        return text
    rules = []
    for key, spec in columns.items():
        key = str(key)
        if isinstance(spec, str) and spec in _OLD_TYPES:
            spec = {"type": spec}
        if isinstance(spec, dict) and "formula" not in spec and set(spec) & {"type", "format"}:
            numeric = str(spec.get("type") or "") in _OLD_NUMERIC
            rules.append(Rule(str(spec.get("name") or key), f"to_number({key})" if numeric else key))
            continue
        try:
            rules.append(_rule(key, spec))
        except MappingError:
            return text
    try:
        return dump(rules, _permissions(doc.get("permissions")), _source(doc.get("source")),
                    _history(doc.get("history")), _dictionary(doc))
    except MappingError:
        return text


def _rule(name: str, spec) -> Rule:
    if spec is None:
        return Rule(name, name)
    if isinstance(spec, str):
        spec = {"formula": spec}
    if not isinstance(spec, dict):
        raise MappingError(f"column {name!r}: expected a formula, or {{formula: …}}")
    extra = set(spec) - {"formula", "service", "name", "description", "tags"}
    if extra:
        hint = (" — a column's type comes from its formula now: to_number(), str2dt()"
                if extra & {"type", "format"} else "")
        raise MappingError(f"column {name!r}: unknown key {sorted(extra)[0]!r} "
                           f"(takes formula, name, description, tags, service){hint}")
    service = spec.get("service", False)
    if not isinstance(service, bool):
        raise MappingError(f"column {name!r}: `service` is true or false")
    label = _text(name, "name", spec.get("name"), NAME_LIMIT)
    if "\n" in label:
        raise MappingError(f"column {name!r}: `name` is one line")
    description = _text(name, "description", spec.get("description"), DESCRIPTION_LIMIT)
    tags = _tags(name, spec.get("tags"))
    formula = str(spec.get("formula") or name).strip()
    try:
        compile_formula(formula, pl.col, in_mapping=True)
    except CalcError as exc:
        raise MappingError(f"column {name!r}: {exc}") from exc
    return Rule(name, formula, service or HIDDEN in tags, label, description,
                tuple(t for t in tags if t != HIDDEN))


def _tags(column: str, raw) -> list[str]:
    """A column's `tags:` — a list of short lower-case names, each once."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise MappingError(f"column {column!r}: `tags` is a list — tags: [geo, money]")
    out = []
    for tag in raw:
        text = str(tag).strip() if isinstance(tag, (str, int)) and not isinstance(tag, bool) else None
        if text is None or not TAG.fullmatch(text) or len(text) > TAG_LIMIT:
            raise MappingError(f"column {column!r}: a tag is lower-case letters, digits and -, "
                               f"at most {TAG_LIMIT} characters — not {tag!r}")
        if text not in out:
            out.append(text)
    return out


def _text(column: str, key: str, raw, limit: int) -> str:
    """A column's `name:` or `description:`: plain text of at most `limit`
    characters, trimmed; "" when it has none."""
    if raw is None:
        return ""
    if not isinstance(raw, (str, int, float)) or isinstance(raw, bool):
        raise MappingError(f"column {column!r}: `{key}` is text")
    text = str(raw).strip()
    if len(text) > limit:
        raise MappingError(f"column {column!r}: `{key}` is at most {limit} characters (it has {len(text)})")
    return text


def _scalar(text: str) -> str:
    """`text` as a YAML scalar — quoted only when it has to be, and in its own
    script (`Підрозділ`, not `\\u041F…`)."""
    dumped = yaml.safe_dump(text, default_flow_style=True, width=10_000, allow_unicode=True).strip()
    return dumped.removesuffix("\n...").removesuffix("...").strip()


# --- applying -----------------------------------------------------------------


def as_text(df: pl.DataFrame) -> pl.DataFrame:
    """Every column as text — how a mapping sees an upload, whatever its file.
    A list's items joined by `, `, which `to_list()` reads back."""
    return df.with_columns(filters_mod.as_text(c, df.schema[c]).alias(c) for c in df.columns)


def examples(df: pl.DataFrame, n: int = 5) -> dict[str, list[str]]:
    """Up to `n` distinct values per column, in the order they first appear —
    what the page shows beside each column."""
    out = {}
    for column in df.columns:
        values = as_text(df.select(column)).to_series().drop_nulls()
        out[column] = values.filter(values.str.strip_chars() != "").unique(maintain_order=True).head(n).to_list()
    return out


def apply(df: pl.DataFrame, rules: list[Rule]) -> pl.DataFrame:
    """`df` (all text) read through `rules`: each column its formula's result.
    A value `to_number()` can't read is an error, not a quiet null — the message
    names the column, how many values and one of them — and so is a formula
    that can't work on what it's given (arithmetic on text)."""
    problems = _unreadable_numbers(df, rules) + _relative_dates(df, rules)
    if problems:
        raise MappingError("; ".join(problems[:3]))
    columns = []
    for r in rules:
        if period_of(r.formula):
            continue
        try:
            expr, _ = compile_formula(r.formula, pl.col, schema=df.schema, in_mapping=True)
        except CalcError as exc:
            raise MappingError(f"column {r.name!r}: {exc}") from exc
        try:
            column = df.select(expr.alias(r.name)).to_series()
        except pl.exceptions.PolarsError as exc:
            hint = " — wrap a column in to_number() to do arithmetic on it" if "str" in str(exc).lower() else ""
            raise MappingError(f"column {r.name!r} ({r.formula}): {str(exc).splitlines()[0]}{hint}") from exc
        if lookup_of(r.formula) and column.dtype == pl.List(pl.String):
            _check_tree(r.name, column)
        if column.dtype == pl.Duration:          # a date difference: seconds, as in a calc
            column = (column.dt.total_microseconds() / 1_000_000).alias(r.name)
        columns.append(_narrow(column) if column.dtype == pl.Float64 else column)
    built = {c.name: c for c in columns}
    periods = {r.name: _period(r.name, period_of(r.formula), built) for r in rules if period_of(r.formula)}
    return pl.DataFrame([built.get(r.name, periods.get(r.name)) for r in rules])


def _period(name: str, found: tuple[str, str], built: dict[str, pl.Series]) -> pl.Series:
    """The period `name` of two built parts: each a date and time, and no row
    that ends before it starts."""
    start, end = (built[p] for p in found)
    for part, column in zip(found, (start, end)):
        if not isinstance(column.dtype, pl.Datetime):
            raise MappingError(
                f"column {name!r}: to_period() takes two dates with a time, and {part!r} is {column.dtype} — "
                f"write str2dt() with a time in {part!r}'s formula, e.g. str2dt({part}, YYYY-MM-DD HH:mm)")
    wrong = (end < start).fill_null(False)
    if wrong.any():
        row = int(wrong.arg_true()[0])
        raise MappingError(f"column {name!r}: row {row + 1} ends before it starts "
                           f"({found[1]} {end[row]} is before {found[0]} {start[row]})")
    return period.build(start, end, *found).alias(name)


def _check_tree(name: str, column: pl.Series) -> None:
    """A tree column's lists: each goes from the row's own item to the root,
    so an id is in one list once."""
    repeated = column.list.eval(pl.element().filter(pl.element().is_duplicated())).explode().drop_nulls()
    if repeated.len():
        raise MappingError(f"column {name!r}: the id {repeated[0]!r} is in one list more than once")


def _unreadable_numbers(df: pl.DataFrame, rules: list[Rule]) -> list[str]:
    """For each column `to_number()` reads, the values it can't."""
    out = []
    for source in sorted({m for r in rules for m in _TO_NUMBER_ARG.findall(r.formula)}):
        if source not in df.columns:
            continue
        text = df.get_column(source).cast(pl.String).str.strip_chars()
        bad = text.is_not_null() & (text != "") & text.cast(pl.Float64, strict=False).is_null()
        if bad.any():
            sample = df.get_column(source).filter(bad).head(1).item()
            out.append(f"column {source!r}: {int(bad.sum())} value(s) aren't numbers — e.g. {sample!r}")
    return out


def _relative_dates(df: pl.DataFrame, rules: list[Rule]) -> list[str]:
    """For each column `str2dt()` reads, a relative value (`day-6d`): a
    dataset is built once, so it would stop at the build. Relative cells
    are for a dashboard's inline data."""
    out = []
    for source in sorted({m for r in rules for m in _STR2DT_ARG.findall(r.formula)}):
        if source not in df.columns:
            continue
        text = df.get_column(source).cast(pl.String).str.strip_chars()
        found = text.str.contains(when.RELATIVE_PATTERN).fill_null(False)
        if found.any():
            sample = text.filter(found).head(1).item()
            out.append(f"column {source!r}: {sample!r} is a relative date — a dataset keeps fixed dates; "
                       "relative ones are for a dashboard's inline data")
    return out


def _narrow(number: pl.Series) -> pl.Series:
    """Whole numbers as integers — an id stays `7`, not `7.0`."""
    values = number.drop_nulls()
    if values.is_empty():
        return number.cast(pl.Int64)
    # Past 2**53 a float no longer holds every whole number exactly.
    whole = bool(values.is_finite().all()) and bool((values == values.round(0)).all())
    return number.cast(pl.Int64) if whole and values.abs().max() < 2**53 else number
