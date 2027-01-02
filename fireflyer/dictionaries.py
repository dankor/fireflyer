"""Dictionaries — datasets that give each item an id, a name and its levels.

A dictionary is a dataset with `type: dictionary` in its mapping
(`column_map.py`): an `id` column, unique, a `name` column — two items can
have one name — and other columns —
the **levels** a filter can choose (`region`, `country`). Every column is text,
or a list of text.

A column of another dataset (a **fact**) holds the ids of a dictionary. Its
formula says which: `lookup(city_id, cities)` — in the fact's mapping, or in a
column calc of a dashboard for inline data. Nothing is joined when the fact is
built: it keeps the ids.

A **tree column** holds, for each row, a list of ids from the row's own item to
the root: `[5, 2, 1]` is Kyiv, under North, under Company. The list is in the
fact (`lookup(to_list(unit_ids), units)`), or in a list column of the
dictionary that gives it for each item (`lookup(unit_id, units, path)`). A
chart reads the list as names, and never shows it: a filter on it asks what
the list contains, and a chart that groups by it shows each row under the
units of its **first level** (`first_level`) — the root, or each unit a
filter picked. The table shows the tree itself (`chart/table/spec.md`).

**Ids where they're kept, keys where a chart reads.** When a chart reads a
fact, its column holds each item's **key** (`with_names`): the name, a
separator no name holds (`filters.KEY_SEP`), the id — `Kyiv\ue0005`. So a chart
has no code for dictionaries: it groups and sorts the keys as any text, two
items with one name stay two, and `filters.label_of` shows the name only (its
id in a tooltip: `filters.id_of`). What a dashboard keeps — a filter, a click
— holds ids, and the dashboard translates at the edge of the chart:

    filter "city in [<id>]"          ─▶ the chart's filter: city in [<key>]   (`to_names`)
    filter "city.region in [Europe]" ─▶ city in [the keys of the items in Europe]
    a click on a slice "Kyiv"        ─▶ the token keeps its id                (`token_ids`)

An id that the dictionary doesn't have is **Unknown**: in the chart it is null,
so it joins the rows with no id in the one group a chart shows for null
(`filters.label_of`), and a filter value `null` selects them.

An inline dataset is a dictionary when a `lookup()` names it: it is checked as
one when it's read.
"""

from __future__ import annotations

import copy
import functools
from dataclasses import dataclass, field, replace

import polars as pl

from fireflyer import filters as filters_mod
from fireflyer import groups
from fireflyer.column_map import DEFAULT_ROW_LIMIT, REQUIRED
from fireflyer.filters import KEY_SEP
# `city.region`: the level `region` of the dictionary behind `city`.
LEVEL_SEPARATOR = "."


# A tree path's items as one text (`with_names`): ids and names hold no such
# character (`check`).
_PATH_SEP = "\x1f"
# The key a chart reads for an item: its name and its id, so two items with
# one name are two groups (`filters.label_of` shows the name only).
_KEY = pl.concat_str("name", pl.lit(KEY_SEP), "id").alias("key")


class DictionaryError(ValueError):
    """Data that can't be a dictionary, or a lookup that can't be read."""


def check(frame: pl.DataFrame, row_limit: int | None = DEFAULT_ROW_LIMIT) -> None:
    """Refuse a built dictionary that breaks a rule: an `id` and a `name`
    column, every column text, each id and each name there, each id unique, at
    most `row_limit` rows (None: no limit to check). The message names the
    first problem."""
    missing = [c for c in REQUIRED if c not in frame.columns]
    if missing:
        raise DictionaryError(f"a dictionary needs an `{missing[0]}` column")
    for column, dtype in frame.schema.items():
        if dtype != pl.String and not (column not in REQUIRED and dtype == pl.List(pl.String)):
            raise DictionaryError(
                f"column {column!r}: every column of a dictionary is text — remove its to_number() or other function"
            )
    if row_limit is not None and frame.height > row_limit:
        raise DictionaryError(
            f"a dictionary may have {row_limit:,} rows; this one has {frame.height:,} (set `row_limit:` to allow more)"
        )
    for column in REQUIRED:
        values = frame.get_column(column)
        if values.null_count() or (values.str.strip_chars() == "").any():
            article = "an" if column == "id" else "a"
            raise DictionaryError(f"every item of a dictionary needs {article} `{column}`")
        # A chart reads an item as one text, `name KEY_SEP id`, and a tree's
        # items joined by `_PATH_SEP`: no name or id may hold either.
        marked = values.filter(values.str.contains(f"[{KEY_SEP}{_PATH_SEP}]"))
        if marked.len():
            raise DictionaryError(f"the {column} {marked[0]!r} holds a character that is not allowed")
    # Only the id is unique: two items may have one name.
    ids = frame.get_column("id")
    repeated = ids.filter(ids.is_duplicated())
    if repeated.len():
        raise DictionaryError(f"the id {repeated[0]!r} is in the dictionary more than once")


@dataclass
class Dictionary:
    """One dictionary as read for a chart: every column as text (a list
    column as a list of text). `tree`: the column it is read for is a tree
    column — a list of ids, or ids whose list is the dictionary's `path`.
    `frame` None: only its details were read, for a column the chart doesn't
    use (`load_all`) — its levels come from them, its items aren't there."""

    ref: str
    frame: pl.DataFrame | None
    path: str | None = None
    tree: bool = False
    _levels: list = field(default=None, repr=False)

    @property
    def ids(self) -> list[str]:
        return self.frame["id"].to_list()

    def keys_of(self, ids) -> dict[str, str]:
        """id -> the key a chart reads (`name KEY_SEP id`), for `ids` only:
        a filter names a few items, and a dictionary can hold 100 000."""
        wanted = [str(i) for i in ids if i is not None]
        if not wanted:
            return {}
        found = self.frame.filter(pl.col("id").is_in(wanted)).select("id", _KEY)
        return dict(found.iter_rows())

    @property
    def levels(self) -> list[str]:
        """What a filter on its column can choose besides the name: every
        text column but `id` and `name`, in the order of the mapping. A tree
        column has none yet."""
        if self.tree:
            return []
        if self.frame is None:
            return list(self._levels or [])
        return [c for c, t in self.frame.schema.items() if c not in REQUIRED and t == pl.String]

    def check_path(self) -> None:
        """The list column `path` gives the tree: each item's list goes from
        the item itself to the root, each id once."""
        if self.path not in self.frame.columns:
            raise DictionaryError(f"dictionary {self.ref!r} has no column {self.path!r}")
        paths = self.frame.get_column(self.path)
        if paths.dtype != pl.List(pl.String):
            raise DictionaryError(f"dictionary {self.ref!r}: {self.path!r} is no list — use to_list() in its mapping")
        wrong = self.frame.filter(pl.col(self.path).list.first() != pl.col("id"))
        if wrong.height:
            raise DictionaryError(
                f"dictionary {self.ref!r}: the {self.path} of {wrong['id'][0]!r} must start with its own id")
        repeated = paths.list.eval(pl.element().filter(pl.element().is_duplicated())).explode().drop_nulls()
        if repeated.len():
            raise DictionaryError(f"dictionary {self.ref!r}: the id {repeated[0]!r} is in one {self.path} more than once")

    def key_paths(self) -> pl.Series:
        """Each item's `path` as its keys, one text (`_PATH_SEP` between) —
        an id with no item as "", which no key is."""
        keys = self.frame.select(_KEY).to_series()
        return self.frame.select(pl.col(self.path).list.eval(
            pl.element().replace_strict(self.frame["id"], keys, default="", return_dtype=pl.String)
        ).list.join(_PATH_SEP)).to_series()

    def ids_where(self, level: str, values) -> list[str]:
        """The ids whose `level` is one of `values` — what a filter on
        `city.region` filters the fact on."""
        if level not in self.frame.columns:
            raise DictionaryError(f"dictionary {self.ref!r} has no column {level!r}")
        wanted = [str(v) for v in values if v is not None]
        hit = pl.col(level).is_in(wanted)
        if None in values:                    # Unknown: an item with no value there
            hit = hit | pl.col(level).is_null() | (pl.col(level) == "")
        return self.frame.filter(hit)["id"].to_list()

    def choices(self, level: str = "name", query: str = "", limit: int = 100,
                ids=None) -> tuple[list[tuple[str, str]], bool]:
        """`[(value, label)]` for a filter's value list, sorted by label, and
        whether there are more than `limit`. On the name: the ids, labelled by
        their names — only `ids`, when given; on a level: its distinct
        values."""
        if level == "name":
            frame = self.frame if ids is None else self.frame.filter(pl.col("id").is_in(list(ids)))
            frame = frame.select(pl.col("id").alias("value"), pl.col("name").fill_null("").alias("label"))
        else:
            frame = (self.frame.select(pl.col(level).alias("value")).drop_nulls().unique()
                     .with_columns(pl.col("value").alias("label")))
        if query:
            frame = frame.filter(pl.col("label").str.to_lowercase().str.contains(query.lower(), literal=True))
        rows = frame.sort(["label", "value"]).head(limit + 1).rows()
        return rows[:limit], len(rows) > limit


def ids_in(lf: pl.LazyFrame, column: str, d: Dictionary) -> list[str]:
    """The ids of the units a tree column `column` of the fact `lf` (as
    stored: ids) holds — every item of every list, or every item of the
    `path` of each id."""
    if d.path:
        own = lf.select(pl.col(column).cast(pl.String)).unique().collect().to_series().to_list()
        return (d.frame.filter(pl.col("id").is_in(own)).select(pl.col(d.path).explode())
                .unique().to_series().drop_nulls().to_list())
    items = pl.col(column).explode().cast(pl.String)
    return lf.select(items).unique().collect().to_series().drop_nulls().to_list()


def load(ref: str, resolve, row_limit: int | None = DEFAULT_ROW_LIMIT, version=None) -> Dictionary:
    """Dictionary `ref`, read through `resolve` (so the reader's access
    applies: `scan.NoAccess` when they can't read it) and checked — an inline
    one is only checked here. `version` tells one build of a managed
    dictionary from the next (`_version_of`): with it, a build read and
    checked before is not read again."""
    from fireflyer.scan import NoAccess

    try:
        resolved = resolve(ref) if resolve else (ref, None)
    except NoAccess:
        raise
    except Exception as exc:                    # missing, still building
        raise DictionaryError(f"dictionary {ref!r} can't be read: {str(exc).splitlines()[0]}") from exc
    uri, options = resolved[:2]
    # All of a dictionary or nothing, so no rows to narrow; if a resolver
    # gives some, or options that can't be a key, read it again.
    frozen = tuple(sorted((options or {}).items()))
    if version is None or len(resolved) > 2 or not _hashable(frozen):
        return Dictionary(ref, _checked(ref, resolved, row_limit))
    return Dictionary(ref, _checked_build(ref, uri, frozen, version, row_limit))


def _version_of(found) -> tuple:
    """What changes when a managed dictionary is built again: its version,
    when, and the sizes of its data and its uploads."""
    return tuple(getattr(found, name, None) for name in ("version", "updated_at", "data_size", "size"))


def _hashable(value) -> bool:
    try:
        hash(value)
    except TypeError:
        return False
    return True


# A dictionary is read for each render of each chart on its facts, and a big
# one takes long to read and check. Its data changes only with a new build,
# and `version` names the build, so a build is read once. Access is checked
# on each render (`resolve`, `load_all`'s `may_read`) before this is asked.
@functools.lru_cache(maxsize=8)
def _checked_build(ref: str, uri: str, options: tuple, version: tuple, row_limit) -> pl.DataFrame:
    return _checked(ref, (uri, dict(options) or None), row_limit)


def _checked(ref: str, resolved: tuple, row_limit) -> pl.DataFrame:
    """The frame at `resolved` (`(uri, options)`), every column as text,
    checked."""
    from fireflyer.scan import scan

    try:
        frame = scan(ref, lambda _: resolved).collect()
    except Exception as exc:                    # missing, unreadable
        raise DictionaryError(f"dictionary {ref!r} can't be read: {str(exc).splitlines()[0]}") from exc
    frame = frame.with_columns(
        pl.col(c).cast(pl.List(pl.String)) if isinstance(t, pl.List) else pl.col(c).cast(pl.String)
        for c, t in frame.schema.items())
    try:
        check(frame, row_limit)
    except DictionaryError as exc:
        raise DictionaryError(f"dictionary {ref!r}: {exc}") from exc
    return frame


def lookups_of(dataset: str, calcs=None, meta=None, home: str = "", normalize=None,
               inline=frozenset()) -> dict[str, tuple[str, str | None]]:
    """Column -> `(dictionary, path)` behind it, for `dataset` as a dashboard
    in group `home` reads it: the `lookup()`s of a managed dataset's mapping
    (`meta(ref)` gives its `Dataset`; a bare dictionary is in that dataset's
    group), then the dashboard's column calcs on it (`calcs`), whose
    references `normalize` puts in their normal form. Inline data (`inline`,
    its names) has no mapping, and shadows a bare name only. `path` is the
    list column of the dictionary that gives a tree, or None."""
    out = {}
    if dataset not in inline and meta is not None:
        try:
            ds = meta(dataset)
            found, paths = getattr(ds, "lookups", None) or {}, getattr(ds, "paths", None) or {}
        except Exception:
            found, paths = {}, {}
        for column, ref in found.items():
            out[column] = (rebase(ref, dataset, home), paths.get(column))
    for key, found in (calcs.lookups() if calcs is not None else {}).items():
        ref = found.dictionary
        out[key] = (ref if normalize is None or ref in inline else normalize(ref), found.path)
    return out


def load_all(lookups: dict[str, tuple], resolve, meta=None, inline=frozenset(),
             may_read=None, schema=None, needed=None) -> dict[str, Dictionary]:
    """Column -> its `Dictionary`, for each of `lookups` (`lookups_of`). A
    managed one must be a dictionary (`meta(ref).kind`); its build checked
    its row limit. An inline one is checked here. `may_read(ref)` False:
    `scan.NoAccess`. `schema` is the fact's: a column that is a list there is
    a tree column, as is one with a `path`. `needed`: the columns whose
    items are read (None: every one); a managed dictionary of another column
    is checked (kind) but read from its details only — its levels, for the
    filter panel — so a chart reads no dictionary it doesn't use. Access
    counts only for the `needed` columns: the reader can't read the
    dictionary of another column, and that column is left out (its ids stay
    plain values), so a chart locks only for a dictionary it uses."""
    from fireflyer.column_map import DICTIONARY
    from fireflyer.scan import NoAccess

    out = {}
    loaded = {}
    for column, (ref, path) in lookups.items():
        if may_read is not None and not may_read(ref):
            if needed is None or column in needed:
                raise NoAccess(f"no access to the dictionary {ref}")
            continue
        row_limit, version = DEFAULT_ROW_LIMIT, None
        if ref not in inline and meta is not None:
            try:
                found = meta(ref)
            except Exception:
                found = None
            if found is None:
                raise DictionaryError(f"column {column!r}: there is no dictionary {ref!r}")
            if getattr(found, "kind", None) != DICTIONARY:
                raise DictionaryError(f"column {column!r}: {ref!r} is not a dictionary")
            row_limit, version = None, _version_of(found)
            if needed is not None and column not in needed:
                out[column] = Dictionary(ref, None, path, bool(path) or isinstance((schema or {}).get(column), pl.List),
                                         _levels=_levels_of(found))
                continue
        if ref not in loaded:
            loaded[ref] = load(ref, resolve, row_limit, version)
        # The frame is shared; each column keeps its own path/tree state.
        # Access and path validation still run for every column.
        d = replace(loaded[ref], path=path, tree=bool(path) or isinstance((schema or {}).get(column), pl.List))
        if path:
            d.check_path()
        out[column] = d
    return out


def _levels_of(found) -> list[str]:
    """A dictionary's levels from its details: its text columns but `id` and
    `name`, in their order — what `Dictionary.levels` reads from the frame."""
    return [c.name for c in getattr(found, "columns", None) or []
            if c.name not in REQUIRED and c.dtype == "String"]


def with_types(types: dict | None, dicts: dict[str, Dictionary], kind: str = "dict",
               tree_kind: str = "tree") -> dict | None:
    """`types` (column -> `column_type`) with each column of a dictionary's ids
    as `kind` (a tree column as `tree_kind`), and each of its levels
    (`city.region`) as text — what a filter can name."""
    if types is None or not dicts:
        return types
    out = dict(types)
    for column, d in dicts.items():
        if column not in out:
            continue
        out[column] = tree_kind if d.tree else kind
        for level in d.levels:
            out[f"{column}{LEVEL_SEPARATOR}{level}"] = "text"
    return out


def rebase(ref: str, fact: str, home: str) -> str:
    """A `lookup()` written in the mapping of `fact`, as a dashboard in group
    `home` names it: a bare dictionary is in the fact's group."""
    fact_group, _ = groups.split(fact, home)
    group, name = groups.split(ref, fact_group)
    return groups.join(group, name, home)


def split_level(column: str) -> tuple[str, str | None]:
    """`city.region` -> `("city", "region")`; `city` -> `("city", None)`."""
    base, sep, level = column.partition(LEVEL_SEPARATOR)
    return (base, level) if sep else (column, None)


def with_names(lf: pl.LazyFrame, dicts: dict[str, Dictionary]) -> pl.LazyFrame:
    """Each column of `lf` that holds a dictionary's ids, as their keys
    (`_KEY`: `name KEY_SEP id`) — an id with no item, or none, is null: the Unknown
    group. A tree column as the list of the keys, from the row's own unit to
    the root."""
    schema = lf.collect_schema()
    changes = [_names_expr(c, d, schema[c]).alias(c) for c, d in dicts.items() if c in schema]
    return lf.with_columns(changes) if changes else lf


def with_levels(lf: pl.LazyFrame, dicts: dict[str, Dictionary], wanted) -> pl.LazyFrame:
    """`lf` with each level in `wanted` that a chart groups by
    (`product.group_name`) as a column of that name: the level of the row's
    item. An id with no item, or an item with no value there, is null — the
    Unknown group. Read from the ids, so before `with_names`. A name whose
    column has no dictionary is left for the chart's own message."""
    schema = lf.collect_schema()
    added = []
    for name in dict.fromkeys(wanted):
        base, level = split_level(name)
        d = dicts.get(base)
        if level is None or d is None or base not in schema:
            continue
        if d.tree:
            raise DictionaryError(f"{name!r}: a tree column has no levels")
        if level not in d.levels:
            raise DictionaryError(f"{name!r}: dictionary {d.ref!r} has no level {level!r} — "
                                  f"its levels: {', '.join(d.levels) or 'none'}")
        # An item with "" there has no value: Unknown, as one with none.
        values = d.frame.select(pl.when(pl.col(level) != "").then(pl.col(level))).to_series()
        added.append(pl.col(base).cast(pl.String)
                     .replace_strict(d.frame["id"], values, default=None, return_dtype=pl.String).alias(name))
    return lf.with_columns(added) if added else lf


def _names_expr(column: str, d: Dictionary, dtype) -> pl.Expr:
    # The ids and their keys as Series, built by Polars: no Python list of
    # 100 000 items for each read.
    ids = d.frame["id"]
    if d.path:
        # The item's path from the dictionary, as its keys in one text, then
        # split: no join for each read. An id with no item has no list.
        joined = pl.col(column).cast(pl.String).replace_strict(ids, d.key_paths(), default=None,
                                                               return_dtype=pl.String)
        return joined.str.split(_PATH_SEP).list.eval(
            pl.when(pl.element() == "").then(None).otherwise(pl.element()))
    keys = d.frame.select(_KEY).to_series()
    if isinstance(dtype, pl.List):
        return pl.col(column).list.eval(
            pl.element().cast(pl.String).replace_strict(ids, keys, default=None, return_dtype=pl.String))
    return pl.col(column).cast(pl.String).replace_strict(ids, keys, default=None, return_dtype=pl.String)


def first_level(lf: pl.LazyFrame, column: str, filters) -> pl.LazyFrame:
    """`lf` with the tree column `column` (keys, from `with_names`) as the
    units of its first level: the root of each row's list, or — when a filter
    picks units (`in`) — each of them that the row's list contains. A row
    under two of them is in both. The filters on the column apply first, to
    the whole list, so `≠ North` still drops a row under North."""
    on_column = [f for f in filters if f.column == column]
    preds = filters_mod.predicates(on_column, lf.collect_schema())
    if preds:
        lf = lf.filter(*preds)
    picks = [v for f in on_column if f.op == "in" for v in f.values if v is not None]
    if picks:
        units = pl.col(column).list.eval(pl.element().filter(pl.element().is_in(picks)))
    else:
        units = pl.concat_list(pl.col(column).list.last())
    return lf.with_columns(units.alias(column))


def to_names(filters: list, dicts: dict[str, Dictionary]) -> list:
    """`filters`, which keep ids, as a chart that reads keys applies them:
    each id as its key, and one on a level (`city.region`) as the keys of the
    items in those values. A filter on a column with no dictionary is kept as
    it is."""
    from fireflyer.filters import Filter

    out = []
    for f in filters:
        base, level = split_level(f.column)
        d = dicts.get(base)
        if d is None:
            out.append(f)
            continue
        if f.op == "between":
            raise DictionaryError(f"filter on {f.column!r}: a dictionary's column takes = or ≠, not a range")
        if level is not None and d.tree:
            raise DictionaryError(f"filter on {f.column!r}: a tree column has no levels")
        if level is None:
            # An id with no item is null in the chart, so it matches nothing:
            # "" is no key.
            keys = d.keys_of(f.values)
            names = [None if v is None else keys.get(str(v), "") for v in f.values]
        else:
            names = list(d.keys_of(d.ids_where(level, f.values)).values())
            # Unknown on a level: an id with no item too, which is null.
            names = names + [None] if None in f.values else names or [""]
        out.append(Filter(base, f.op, tuple(names)))
    return out


def calcs_with_names(calcs, dicts: dict[str, Dictionary]):
    """`calcs` with each calc's own `filters` as `to_names` gives them."""
    if calcs is None or not dicts or not any(c.filters for c in calcs.calcs.values()):
        return calcs
    out = copy.copy(calcs)
    out.calcs = {k: replace(c, filters=tuple(to_names(list(c.filters), dicts))) if c.filters else c
                 for k, c in calcs.calcs.items()}
    return out


def names_of(values, d: Dictionary | None) -> set:
    """Values from tokens (ids, null as None) as the chart's values: keys."""
    if d is None:
        return set(values or ())
    keys = d.keys_of(values or ())
    return {None if v is None else keys.get(str(v), "") for v in values or ()}


def token_names(token: str, dicts: dict[str, Dictionary]) -> str:
    """A kept token (ids) as the chart that emitted it writes it (keys)."""
    return filters_mod.map_values(
        token, lambda c, v: v if v is None or c not in dicts else dicts[c].keys_of([v]).get(v, ""))


def token_ids(token: str, dicts: dict[str, Dictionary]) -> str:
    """A clicked token (keys) as the dashboard keeps it (ids): the id is in
    the key."""
    return filters_mod.map_values(
        token, lambda c, v: v if v is None or c not in dicts or KEY_SEP not in v else v.partition(KEY_SEP)[2])


def values_text(f, dicts: dict[str, Dictionary]) -> str:
    """A filter's values as a person reads them: names for ids, Unknown for
    null. On a level, or a column with no dictionary, the values themselves."""
    d = dicts.get(f.column)
    if d is None or f.op == "between":
        return f.values_text
    names = {i: key.partition(KEY_SEP)[0] for i, key in d.keys_of(f.values).items()}
    return ", ".join(filters_mod.UNKNOWN if v is None else names.get(str(v), filters_mod.UNKNOWN)
                     for v in f.values)
