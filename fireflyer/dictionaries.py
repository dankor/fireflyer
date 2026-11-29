"""Dictionaries — datasets that give each item an id, a name and its levels.

A dictionary is a dataset with `type: dictionary` in its mapping
(`column_map.py`): an `id` column, unique, a `name` column, and other columns —
the **levels** a filter can choose (`region`, `country`). Every column is text.

A column of another dataset (a **fact**) holds the ids of a dictionary. Its
formula says which: `lookup(cities, city_id)` — in the fact's mapping, or in a
column calc of a dashboard for inline data. Nothing is joined when the fact is
built: it keeps the ids.

**Ids where they're kept, names where a chart reads.** When a chart reads a
fact, its column holds the names (`with_names`), so a chart has no code for
dictionaries: it groups, sorts, searches and shows names, as on any text
column. Each name is unique, so a name stands for one id. What a dashboard
keeps — a filter, a click — holds ids, and the dashboard translates at the
edge of the chart:

    filter "city in [<id>]"          ─▶ the chart's filter: city in [<name>]  (`to_names`)
    filter "city.region in [Europe]" ─▶ city in [the names of the items in Europe]
    a click on a slice "Kyiv"        ─▶ the token keeps its id                (`token_ids`)

An id that the dictionary doesn't have is **Unknown**: in the chart it is null,
so it joins the rows with no id in the one group a chart shows for null
(`filters.label_of`), and a filter value `null` selects them.

An inline dataset is a dictionary when a `lookup()` names it: it is checked as
one when it's read.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field, replace

import polars as pl

from fireflyer import filters as filters_mod
from fireflyer import groups
from fireflyer.column_map import DEFAULT_ROW_LIMIT, REQUIRED
# `city.region`: the level `region` of the dictionary behind `city`.
LEVEL_SEPARATOR = "."


class DictionaryError(ValueError):
    """Data that can't be a dictionary, or a lookup that can't be read."""


def check(frame: pl.DataFrame, row_limit: int | None = DEFAULT_ROW_LIMIT) -> None:
    """Refuse a built dictionary that breaks a rule: an `id` and a `name`
    column, every column text, each id and each name there and unique, at
    most `row_limit` rows (None: no limit to check). The message names the
    first problem."""
    missing = [c for c in REQUIRED if c not in frame.columns]
    if missing:
        raise DictionaryError(f"a dictionary needs an `{missing[0]}` column")
    for column, dtype in frame.schema.items():
        if dtype != pl.String:
            raise DictionaryError(
                f"column {column!r}: every column of a dictionary is text — remove its to_number() or other function"
            )
    if row_limit is not None and frame.height > row_limit:
        raise DictionaryError(
            f"a dictionary may have {row_limit:,} rows; this one has {frame.height:,} (set `row_limit:` to allow more)"
        )
    # A chart shows an item by its name, so two items may not share one.
    for column in REQUIRED:
        values = frame.get_column(column)
        if values.null_count() or (values.str.strip_chars() == "").any():
            article = "an" if column == "id" else "a"
            raise DictionaryError(f"every item of a dictionary needs {article} `{column}`")
        repeated = values.filter(values.is_duplicated())
        if repeated.len():
            raise DictionaryError(f"the {column} {repeated[0]!r} is in the dictionary more than once")


@dataclass
class Dictionary:
    """One dictionary as read for a chart: every column as text."""

    ref: str
    frame: pl.DataFrame
    _names: dict = field(default=None, repr=False)
    _ids: dict = field(default=None, repr=False)

    @property
    def names(self) -> dict[str, str]:
        """id -> name."""
        if self._names is None:
            self._names = dict(zip(self.frame["id"].to_list(), self.frame["name"].to_list()))
        return self._names

    @property
    def ids_by_name(self) -> dict[str, str]:
        """name -> id: one each, as `check` makes sure."""
        if self._ids is None:
            self._ids = {name: id_ for id_, name in self.names.items()}
        return self._ids

    @property
    def ids(self) -> list[str]:
        return self.frame["id"].to_list()

    @property
    def levels(self) -> list[str]:
        """What a filter on its column can choose besides the name: every
        column but `id` and `name`, in the order of the mapping."""
        return [c for c in self.frame.columns if c not in REQUIRED]

    def label(self, value) -> str:
        """The name of id `value`; Unknown for no id, or one with no item."""
        if value is None:
            return filters_mod.UNKNOWN
        return self.names.get(str(value), filters_mod.UNKNOWN)

    def ids_where(self, level: str, values) -> list[str]:
        """The ids whose `level` is one of `values` — what a filter on
        `city.region` filters the fact on."""
        if level not in self.frame.columns:
            raise DictionaryError(f"dictionary {self.ref!r} has no column {level!r}")
        wanted = [str(v) for v in values if v is not None]
        return self.frame.filter(pl.col(level).is_in(wanted))["id"].to_list()

    def choices(self, level: str = "name", query: str = "", limit: int = 100) -> tuple[list[tuple[str, str]], bool]:
        """`[(value, label)]` for a filter's value list, sorted by label, and
        whether there are more than `limit`. On the name: the ids, labelled by
        their names; on a level: its distinct values."""
        if level == "name":
            frame = self.frame.select(pl.col("id").alias("value"), pl.col("name").fill_null("").alias("label"))
        else:
            frame = (self.frame.select(pl.col(level).alias("value")).drop_nulls().unique()
                     .with_columns(pl.col("value").alias("label")))
        if query:
            frame = frame.filter(pl.col("label").str.to_lowercase().str.contains(query.lower(), literal=True))
        rows = frame.sort(["label", "value"]).head(limit + 1).rows()
        return rows[:limit], len(rows) > limit


def load(ref: str, resolve, row_limit: int | None = DEFAULT_ROW_LIMIT) -> Dictionary:
    """Dictionary `ref`, read through `resolve` (so the reader's access
    applies: `scan.NoAccess` when they can't read it) and checked — an inline
    one is only checked here."""
    from fireflyer.scan import NoAccess, scan

    try:
        frame = scan(ref, resolve).collect()
    except NoAccess:
        raise
    except Exception as exc:                    # missing, still building, unreadable
        raise DictionaryError(f"dictionary {ref!r} can't be read: {str(exc).splitlines()[0]}") from exc
    frame = frame.with_columns(pl.col(c).cast(pl.String) for c in frame.columns)
    try:
        check(frame, row_limit)
    except DictionaryError as exc:
        raise DictionaryError(f"dictionary {ref!r}: {exc}") from exc
    return Dictionary(ref, frame)


def lookups_of(dataset: str, calcs=None, meta=None, home: str = "", normalize=None,
               inline=frozenset()) -> dict[str, str]:
    """Column -> the dictionary behind it, for `dataset` as a dashboard in
    group `home` reads it: the `lookup()`s of a managed dataset's mapping
    (`meta(ref)` gives its `Dataset`; a bare dictionary is in that dataset's
    group), then the dashboard's column calcs on it (`calcs`), whose
    references `normalize` puts in their normal form. Inline data (`inline`,
    its names) has no mapping, and shadows a bare name only."""
    out = {}
    if dataset not in inline and meta is not None:
        try:
            found = getattr(meta(dataset), "lookups", None) or {}
        except Exception:
            found = {}
        for column, ref in found.items():
            out[column] = rebase(ref, dataset, home)
    for key, ref in (calcs.lookups() if calcs is not None else {}).items():
        out[key] = ref if normalize is None or ref in inline else normalize(ref)
    return out


def load_all(lookups: dict[str, str], resolve, meta=None, inline=frozenset(),
             may_read=None) -> dict[str, Dictionary]:
    """Column -> its `Dictionary`, for each of `lookups`. A managed one must
    be a dictionary (`meta(ref).kind`); its build checked its row limit. An
    inline one is checked here. `may_read(ref)` False: `scan.NoAccess`."""
    from fireflyer.column_map import DICTIONARY
    from fireflyer.scan import NoAccess

    out = {}
    for column, ref in lookups.items():
        if may_read is not None and not may_read(ref):
            raise NoAccess(f"no access to the dictionary {ref}")
        row_limit = DEFAULT_ROW_LIMIT
        if ref not in inline and meta is not None:
            try:
                found = meta(ref)
            except Exception:
                found = None
            if found is None:
                raise DictionaryError(f"column {column!r}: there is no dictionary {ref!r}")
            if getattr(found, "kind", None) != DICTIONARY:
                raise DictionaryError(f"column {column!r}: {ref!r} is not a dictionary")
            row_limit = None
        out[column] = load(ref, resolve, row_limit)
    return out


def with_types(types: dict | None, dicts: dict[str, Dictionary], kind: str = "dict") -> dict | None:
    """`types` (column -> `column_type`) with each column of a dictionary's ids
    as `kind`, and each of its levels (`city.region`) as text — what a filter
    can name."""
    if types is None or not dicts:
        return types
    out = dict(types)
    for column, d in dicts.items():
        if column not in out:
            continue
        out[column] = kind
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
    """Each column of `lf` that holds a dictionary's ids, as their names — an
    id with no item, or none, is null: the Unknown group."""
    schema = lf.collect_schema()
    changes = [
        pl.col(c).cast(pl.String).replace_strict(d.ids, [d.names[i] for i in d.ids], default=None,
                                                 return_dtype=pl.String).alias(c)
        for c, d in dicts.items() if c in schema
    ]
    return lf.with_columns(changes) if changes else lf


def to_names(filters: list, dicts: dict[str, Dictionary]) -> list:
    """`filters`, which keep ids, as a chart that reads names applies them:
    each id as its name, and one on a level (`city.region`) as the names of
    the items in those values. A filter on a column with no dictionary is
    kept as it is."""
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
        if level is None:
            # An id with no item is null in the chart, so it matches nothing:
            # "" is no name (`check`).
            names = [None if v is None else d.names.get(str(v), "") for v in f.values]
        else:
            names = [d.names[i] for i in d.ids_where(level, f.values)] or [""]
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
    """Values from tokens (ids, null as None) as the chart's values: names."""
    if d is None:
        return set(values or ())
    return {None if v is None else d.names.get(str(v), "") for v in values or ()}


def token_names(token: str, dicts: dict[str, Dictionary]) -> str:
    """A kept token (ids) as the chart that emitted it writes it (names)."""
    return filters_mod.map_values(
        token, lambda c, v: v if v is None or c not in dicts else dicts[c].names.get(v, ""))


def token_ids(token: str, dicts: dict[str, Dictionary]) -> str:
    """A clicked token (names) as the dashboard keeps it (ids)."""
    return filters_mod.map_values(
        token, lambda c, v: v if v is None or c not in dicts else dicts[c].ids_by_name.get(v, v))


def values_text(f, dicts: dict[str, Dictionary]) -> str:
    """A filter's values as a person reads them: names for ids, Unknown for
    null. On a level, or a column with no dictionary, the values themselves."""
    d = dicts.get(f.column)
    if d is None or f.op == "between":
        return f.values_text
    return ", ".join(d.label(v) for v in f.values)
