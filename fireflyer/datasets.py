"""Datasets — named, versioned uploads, read by charts as Parquet.

A dataset is keyed by a **unique name** (no id): charts reference it by that name
and, per project preference, a rename cascades to dashboards while a delete is
guarded when dashboards still use it (both handled a layer up, in the web app).

**Versions** are `major.minor` — `orders:3.4`:

- every upload is a new **major**, and its original file is kept;
- the **minor** counts changes to the **column mapping** (each column a formula
  over the uploaded ones, `column_map.py`) — one counter for the dataset, never
  reset: an upload keeps it (1.3 → 2.3) unless the mapping it carries forward
  changed (new columns: 2.4), and saving a mapping is the next one (2.5);
- only the **latest** computed Parquet is kept — the one charts read. Older
  versions keep just their mapping: any two can be compared, and any one is
  built again from its upload's file when restored, so storing its data would
  only cost space;
- a major can be deleted (with all its minors), except the current one;
- a dataset keeps `history:` (a mapping key, `column_map`) majors before the
  current one — 0 by default: when a version is built, the older ones past
  that count go, their file and versions.

Computing a version is a **build** (`build()`), which the web app runs in the
background: until it finishes, charts keep reading the previous file, and if a
column won't read as its type the version is dropped and the previous one
stays, with the error recorded for the page to show.

Everything about a dataset but its files is one **YAML document** — name,
description, versions with their mappings — kept by a catalog: as a file next
to the data in local mode (`ObjectCatalog`, the default), in the portal's
database in portal mode (`SqlCatalog`).

A dataset's data can also come from a **database**: its mapping's `source:`
names a connection and the SQL (`connections.py`), and each **refresh** is the
next major — the query's result kept as `raw/<major>.parquet`, typed, where an
upload keeps its CSV. From there it's the same: the mapping reads it, `build()`
computes it. The first mapping of a query keeps the result's types
(`column_map.typed_formula`), and a column a later refresh brings does too.

A mapping also carries the dataset's **permissions** (`permissions:`, see
`column_map`): who may read it, and which rows. So they're versioned with the
columns — a change is the next minor — and the published version's are the
ones in force.
"""

from __future__ import annotations

import dataclasses
import copy
import functools
import io
import json
import re
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import polars as pl
import yaml

from fireflyer import column_map
from fireflyer import dictionaries
from fireflyer import filters as filters_mod
from fireflyer import pg
from fireflyer import groups
from fireflyer import period
from fireflyer import storage
from fireflyer.storage import ObjectStore, PrefixedStore, move_keys


class DatasetError(Exception):
    """Bad dataset input (unknown name, duplicate, unreadable CSV, bad mapping)."""


@dataclass
class Column:
    name: str
    dtype: str  # Polars dtype string, e.g. "Int64", "String", "Float64"
    label: str = ""        # the mapping's `name:` — shown in place of `name`
    description: str = ""  # the mapping's `description:` — shown on hover


@dataclass
class Dataset:
    name: str
    description: str
    delimiter: str
    columns: list[Column]
    rows: int
    author: str
    updated_at: str
    version: str = ""        # the published version, "3.4"; "" until the first build
    building: str = ""       # the version being built, if any
    error: str = ""          # why the last build failed, if it did
    # Service columns: in the dataset, never in the data charts read — so not in
    # `columns`, which is what dashboards and their editors are offered.
    service: list[Column] = field(default_factory=list)
    size: int = 0            # bytes kept: every upload's original and the built Parquet
    data_size: int = 0       # bytes of the built Parquet — the version in use's
    history: int = 0         # how many uploads before the one in use it keeps (the mapping's)
    kind: str = column_map.REGULAR   # `type:` — regular, or a dictionary (`dictionaries.py`)
    # Column -> the dictionary its `lookup()` names, as written in the mapping
    # (a bare name is in this dataset's group).
    lookups: dict = field(default_factory=dict)
    # Column -> the list column of its dictionary that gives the tree, for a
    # `lookup(unit_id, units, path)` (`dictionaries.py`).
    paths: dict = field(default_factory=dict)


@dataclass
class Version:
    major: int
    minor: int
    created_at: int          # unix seconds
    author: str
    status: str              # "ready" or "building"
    rows: int = 0
    mapping: str = ""
    sources: list[str] = field(default_factory=list)
    size: int = 0            # bytes of the upload it was built from
    from_query: bool = False  # its upload is a query's result, not a file

    @property
    def label(self) -> str:
        return f"{self.major}.{self.minor}"


def _now() -> int:
    return int(time.time())


def _iso(unix: int) -> str:
    return datetime.fromtimestamp(unix, timezone.utc).isoformat(timespec="seconds")


# Files, per dataset, under `datasets/<name>/`: each major's original, the
# latest computed Parquet and (locally) the YAML. Their own folder, so nothing
# else kept in the same place — a path's dashboard history — can collide with a
# dataset's name.
_ROOT = "datasets/"
# A role's permission that narrows nothing.
FULL = "full"


def _folder(name: str) -> str:
    return f"{_ROOT}{name}/"


def _raw_key(name: str, major: int, ext: str) -> str:
    return f"{_folder(name)}raw/{major}.{ext}"


def _data_key(name: str) -> str:
    return f"{_folder(name)}data.parquet"


def _check_name(name: str) -> str:
    try:
        return groups.check_name(name, "dataset")
    except groups.GroupError as exc:
        raise DatasetError(str(exc)) from exc


def fit_name(name: str) -> str:
    """The nearest valid dataset name to `name` — for a dataset from before
    the rule, renamed once when it moves into its group."""
    return re.sub(r"[^A-Za-z0-9_-]+", "-", name).strip("-") or "dataset"


# Each group's files sit in a folder of the one object store.
def group_prefix(group: str) -> str:
    return f"groups/{group}/"


# --- catalogs: where a dataset's YAML document lives ----------------------------


class ObjectCatalog:
    """Local mode: `<name>/dataset.yaml`, beside the dataset's files."""

    def __init__(self, store: ObjectStore):
        self._store = store

    def names(self) -> list[str]:
        return [
            k[len(_ROOT):].removesuffix("/dataset.yaml")
            for k in self._store.list_keys()
            if k.startswith(_ROOT) and k.endswith("/dataset.yaml")
        ]

    def load(self, name: str) -> str | None:
        key = f"{_folder(name)}dataset.yaml"
        return self._store.get(key).decode("utf-8") if self._store.exists(key) else None

    def save(self, name: str, text: str) -> None:
        self._store.put(f"{_folder(name)}dataset.yaml", text.encode("utf-8"))

    def delete(self, name: str) -> None:
        self._store.delete(f"{_folder(name)}dataset.yaml")


_CATALOG_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS datasets ("
    " group_name TEXT NOT NULL, name TEXT NOT NULL, doc TEXT NOT NULL,"
    " PRIMARY KEY (group_name, name))"
)


class SqlCatalog:
    """Portal mode: a `datasets` table in the portal's database — sqlite (a file,
    or `:memory:` for tests) or Postgres (a `postgresql://` DSN; `psycopg` is
    imported only then). Keyed by group and name; one catalog reads one group
    (`scoped` gives another's, over the same connection)."""

    def __init__(self, dsn: str, group: str = groups.ADMIN_GROUP, _shared: tuple | None = None):
        self._group = group
        if _shared is not None:
            self._pg, self._conn, self._lock = _shared
            return
        self._pg = dsn.startswith(("postgres://", "postgresql://"))
        if self._pg:
            self._conn = pg.connect(dsn)
        else:
            if dsn != ":memory:":
                Path(dsn).parent.mkdir(parents=True, exist_ok=True)
            # Builds run on a worker thread; the lock keeps one statement at a time.
            self._conn = sqlite3.connect(dsn, check_same_thread=False)
        self._lock = threading.Lock()
        self._migrate_groups()
        self._run(_CATALOG_SCHEMA)

    def scoped(self, group: str) -> "SqlCatalog":
        return SqlCatalog("", group, _shared=(self._pg, self._conn, self._lock))

    def _run(self, sql: str, params: tuple = ()) -> list[tuple]:
        if self._pg:
            sql = sql.replace("?", "%s")
        with self._lock:
            cur = self._conn.execute(sql, params)
            rows = cur.fetchall() if cur.description else []
            if not self._pg:
                self._conn.commit()
            return rows

    def _migrate_groups(self) -> None:
        """Datasets were once keyed by name alone: those rows move into the
        admin's group, where everything from before groups went."""
        try:
            self._run("SELECT group_name FROM datasets LIMIT 1")
            return
        except Exception:
            pass
        try:
            old = self._run("SELECT name, doc FROM datasets")
        except Exception:
            return                                   # no table yet
        self._run("DROP TABLE datasets")
        self._run(_CATALOG_SCHEMA)
        for name, doc in old:
            self._run("INSERT INTO datasets (group_name, name, doc) VALUES (?, ?, ?)",
                      (groups.ADMIN_GROUP, name, doc))

    def names(self) -> list[str]:
        return [r[0] for r in self._run("SELECT name FROM datasets WHERE group_name = ?", (self._group,))]

    def load(self, name: str) -> str | None:
        rows = self._run("SELECT doc FROM datasets WHERE group_name = ? AND name = ?", (self._group, name))
        return rows[0][0] if rows else None

    def save(self, name: str, text: str) -> None:
        if self.load(name) is None:
            self._run("INSERT INTO datasets (group_name, name, doc) VALUES (?, ?, ?)", (self._group, name, text))
        else:
            self._run("UPDATE datasets SET doc = ? WHERE group_name = ? AND name = ?", (text, self._group, name))

    def delete(self, name: str) -> None:
        self._run("DELETE FROM datasets WHERE group_name = ? AND name = ?", (self._group, name))

    def every(self) -> list[tuple[str, str, str]]:
        """`(group, name, document)` of every dataset in every group."""
        return self._run("SELECT group_name, name, doc FROM datasets")

    def move_group(self, old: str, new: str) -> None:
        self._run("UPDATE datasets SET group_name = ? WHERE group_name = ?", (new, old))

    def drop_group(self, group: str) -> None:
        self._run("DELETE FROM datasets WHERE group_name = ?", (group,))


# --- the store ---------------------------------------------------------------------


class DatasetStore:
    """Datasets over an `ObjectStore` (the files) and a catalog (their YAML).
    Pure logic — unit-tested with a `LocalObjectStore` in a tmp dir, no live S3."""

    def __init__(self, store: ObjectStore, catalog=None, *, migrate: bool = True):
        self._store = store
        self._catalog = catalog or ObjectCatalog(store)
        self._groups: dict[str, DatasetStore] = {}
        if migrate:
            self._migrate_unversioned()

    def check(self) -> None:
        """The object store can be reached (the readiness probe) — no dataset
        read, listed or written."""
        storage.check(self._store)

    # --- groups: each a store of its own, in a folder of this one --------------

    def group(self, name: str) -> "DatasetStore":
        """Group `name`'s datasets: their files under `groups/<name>/`, their
        documents in the catalog's rows for it. Made once per group."""
        if name not in self._groups:
            scoped = getattr(self._catalog, "scoped", None)
            prefixed = PrefixedStore(self._store, group_prefix(name))
            self._groups[name] = DatasetStore(prefixed, scoped(name) if scoped else None, migrate=False)
        return self._groups[name]

    def move_into_group(self, name: str) -> None:
        """Datasets from before groups — `datasets/…` at the top — moved into
        group `name`'s folder (the catalog's rows went there on open)."""
        move_keys(self._store, _ROOT, group_prefix(name) + _ROOT)

    def rename_group(self, old: str, new: str) -> None:
        move_keys(self._store, group_prefix(old), group_prefix(new))
        if hasattr(self._catalog, "move_group"):
            self._catalog.move_group(old, new)
        self._groups.pop(old, None)
        self._groups.pop(new, None)

    def drop_group(self, name: str) -> None:
        """Every dataset of group `name`, files and documents, gone."""
        for key in [k for k in self._store.list_keys() if k.startswith(group_prefix(name))]:
            self._store.delete(key)
        if hasattr(self._catalog, "drop_group"):
            self._catalog.drop_group(name)
        self._groups.pop(name, None)

    # --- reads ---------------------------------------------------------------

    def names(self) -> list[str]:
        """Just the names — no document read."""
        return list(self._catalog.names())

    def list(self) -> list[Dataset]:
        out = [self.get(n) for n in self._catalog.names()]
        return sorted((d for d in out if d), key=lambda d: d.name.lower())

    def get(self, name: str) -> Dataset | None:
        doc = self._load(name)
        if doc is None:
            return None
        current = _find(doc, doc.get("current"))
        building = next((v for v in doc["versions"] if v["status"] == "building"), None)
        mapping = (current or {}).get("mapping", "")
        labels, history, row_limit, lookups = column_map.details(mapping)

        def column(c: dict) -> Column:
            return Column(c["name"], c["dtype"], *labels.get(c["name"], ("", "")))

        return Dataset(
            name=doc["name"],
            description=doc.get("description", ""),
            delimiter=doc.get("delimiter", ","),
            columns=[column(c) for c in (current or {}).get("columns", []) if not c.get("service")],
            service=[column(c) for c in (current or {}).get("columns", []) if c.get("service")],
            rows=(current or {}).get("rows", 0),
            author=doc.get("author", ""),
            updated_at=_iso(doc.get("updated_at", 0)),
            version=doc.get("current") or "",
            building=_label(building) if building else "",
            error=doc.get("error", ""),
            size=_stored(doc),
            data_size=doc.get("data_size", 0),
            history=history,
            kind=column_map.REGULAR if row_limit is None else column_map.DICTIONARY,
            lookups={c: found.dictionary for c, found in lookups.items()},
            paths={c: found.path for c, found in lookups.items() if found.path},
        )

    def versions(self, name: str) -> list[Version]:
        """Newest first, mappings included."""
        doc = self._require(name)
        return [_version(v) for v in sorted(doc["versions"], key=_order, reverse=True)]

    def version(self, name: str, label: str) -> Version | None:
        v = _find(self._require(name), label)
        return _version(v) if v else None

    def restored(self, name: str, label: str) -> str:
        """Version `label`'s mapping, fitted to the latest upload — what saving
        it again would build: its columns whose formulas still find what they
        read, then the upload's columns that are new since (as a re-upload
        carries a mapping forward). Going back is a new version, not a rewind:
        history only grows, so going back can be undone."""
        doc = self._require(name)
        old = _find(doc, label)
        if old is None:
            raise DatasetError(f"{name!r} has no version {label}")
        latest = _latest(doc)
        rules = column_map.parse(old["mapping"], old["sources"])
        return column_map.dump(_default(latest["sources"], rules, old["sources"]),
                               column_map.permissions(old["mapping"]), column_map.source(old["mapping"]),
                               column_map.history(old["mapping"]), column_map.dictionary(old["mapping"]))

    # --- permissions -----------------------------------------------------------

    def permissions(self, name: str) -> dict[str, list[dict]]:
        """Role name -> its filters on dataset `name` (`[]`: full), for each
        role that may read it — the published version's (`column_map`)."""
        doc = self._require(name)
        return column_map.permissions((_find(doc, doc.get("current")) or _latest(doc))["mapping"])

    def grants(self, role: str) -> dict[str, list[dict]]:
        """Dataset -> `role`'s filters on it (`[]`: full), for each dataset it
        may read — what viewing a dashboard as `role` applies."""
        out = {}
        for name in self._catalog.names():
            try:
                perms = self.permissions(name)
            except DatasetError:
                continue
            if role in perms:
                out[name] = perms[role]
        return out

    def rows_seen(self, name: str, filters: list[dict]) -> int | None:
        """How many of `name`'s rows `filters` let through — what a role with
        them sees. None when one names a column the data lacks: viewing as that
        role locks the dataset rather than skip the filter (`Dashboard.as_role`)."""
        uri, options = self.source(name)
        lf = pl.scan_parquet(uri, storage_options=options)
        wanted = filters_mod.normalize(filters)
        if any(f.column not in lf.collect_schema().names() for f in wanted):
            return None
        preds = filters_mod.predicates(wanted, lf.collect_schema())
        return lf.filter(*preds).select(pl.len()).collect().item() if preds else lf.select(pl.len()).collect().item()

    def rename_role(self, old: str, new: str, author: str = "") -> None:
        """A role renamed: every dataset naming it names it anew — a new version
        of each one's mapping."""
        self._edit_permissions(lambda p: {new if r == old else r: fs for r, fs in p.items()}, author)

    def drop_role(self, role: str, author: str = "") -> None:
        """A role removed: no dataset names it any more."""
        self._edit_permissions(lambda p: {r: fs for r, fs in p.items() if r != role}, author)

    def _edit_permissions(self, change, author: str) -> None:
        for name in self._catalog.names():
            doc = self._load(name)
            if not doc or not doc.get("versions"):
                continue
            latest = _latest(doc)["mapping"]
            before = column_map.permissions(latest)
            after = change(before)
            if after != before:
                self.remap(name, column_map.with_permissions(latest, after), author=author)

    def query_source(self, name: str) -> dict | None:
        """Where `name`'s data comes from — `{connection, query}` — or None
        for an uploaded file. The latest version's: what a refresh runs."""
        return column_map.source(self.mapping(name))

    def mapping(self, name: str) -> str:
        """The YAML of the version being built, or else of the published one."""
        doc = self._require(name)
        return _latest(doc)["mapping"]

    def examples(self, name: str, n: int = 5, rows: list[dict] | None = None) -> dict[str, list[str]]:
        """Up to `n` distinct values per column, from the data charts read (its
        first thousand rows) — computed columns included; shown beside each
        column. Before the first build, the upload's own columns.

        `rows`: someone reading another's dataset sees the values of the rows
        their role lets through (its filters), and none of its service columns
        — what a chart of theirs would read."""
        if rows is not None:
            return self._examples_seen(name, n, rows)
        doc = self._require(name)
        latest = _latest(doc)
        raw = _read(self._store.get(_raw_key(name, latest["major"], latest["raw"])),
                    doc.get("delimiter", ","), latest["raw"], rows=1000)
        if not self._store.exists(_data_key(name)):
            return column_map.examples(raw, n)
        uri, opts = self._store.source(_data_key(name))
        data = period.rebuild(pl.scan_parquet(uri, storage_options=opts))
        out = column_map.examples(data.select(period.shown(data.collect_schema().names())).head(1000).collect(), n)
        # Service columns aren't in that file: worked out from the upload here.
        current = _find(doc, doc.get("current")) or latest
        try:
            service = [r for r in column_map.parse(current["mapping"], current["sources"]) if r.service]
        except column_map.MappingError:
            service = []                # a mapping from before a rule: the page says why
        if service:
            try:
                out.update(column_map.examples(column_map.apply(column_map.as_text(raw), service), n))
            except column_map.MappingError:
                pass
        return out

    def distinct(self, name: str, rows: list[dict] | None = None) -> dict[str, int]:
        """Column -> how many distinct values it has, counted when the version
        in use was built (none for a version built before the count). `rows`:
        a role's filters — the count of the rows that role sees, made at the
        same build (`_distinct_seen`)."""
        doc = self._require(name)
        version = _find(doc, doc.get("current")) or {}
        if not rows:
            return {c["name"]: c["distinct"] for c in version.get("columns", []) if "distinct" in c}
        return dict((version.get("distinct_seen") or {}).get(_filters_key(rows), {}))

    def profile(self, name: str) -> dict[str, dict]:
        """Column -> its profile (`_profile`), from when the version in use was
        built; none for a version built before profiles."""
        doc = self._require(name)
        version = _find(doc, doc.get("current")) or {}
        return {c["name"]: c["profile"] for c in version.get("columns", []) if "profile" in c}

    def preview(self, name: str, mapping: str, column: str) -> dict:
        """What `column` of an unsaved `mapping` gives over the upload's first
        thousand rows — its dtype, how many values and empties, the most
        frequent ones and a number's or a date's range — so the page can say
        what a formula makes before it is saved. A MappingError says why it
        doesn't build."""
        latest = _latest(self._require(name))
        rules = {r.name: r for r in column_map.parse(mapping, latest["sources"])}
        rule = rules.get(column)
        if rule is None:
            raise column_map.MappingError(f"no column {column!r} in the mapping")
        parts = [rules[p] for p in column_map.period_of(rule.formula) or ()]
        raw = _read(self._store.get(_raw_key(name, latest["major"], latest["raw"])),
                    self._require(name).get("delimiter", ","), latest["raw"], rows=1000)
        out = column_map.apply(column_map.as_text(raw), parts + [rule]).select(column)
        found = _profile(out).get(column, {})
        return {"dtype": str(out.schema[column]), "rows": out.height, "distinct": _distinct(out)[column],
                **found, "top": (found.get("top") or [])[:3]}

    def tags(self) -> dict[str, int]:
        """Tag -> how many columns have it, over every dataset here (the published
        mappings) — what a tag field offers."""
        out: dict[str, int] = {}
        for name in self._catalog.names():
            try:
                found = column_map.rules(self.mapping(name))
            except (DatasetError, column_map.MappingError):
                continue
            for r in found:
                for tag in r.tags:
                    out[tag] = out.get(tag, 0) + 1
        return dict(sorted(out.items()))

    def _examples_seen(self, name: str, n: int, rows: list[dict]) -> dict[str, list[str]]:
        from fireflyer.scan import NoAccess, narrow

        try:
            uri, opts = self.source(name)
            lf = period.rebuild(narrow(pl.scan_parquet(uri, storage_options=opts), rows))
        except (DatasetError, NoAccess):
            return {}
        return column_map.examples(lf.select(period.shown(lf.collect_schema().names())).head(1000).collect(), n)

    def source(self, name: str) -> tuple[str, dict | None]:
        """`(uri, storage_options)` for `pl.scan_parquet` — how charts read it."""
        if not self._store.exists(_data_key(name)):
            doc = self._load(name)
            if doc is not None:
                raise DatasetError(f"dataset {name!r} is still being built")
            raise DatasetError(f"unknown dataset {name!r}")
        return self._store.source(_data_key(name))

    # --- writes: each starts a version; `build` makes it real ----------------

    def create(
        self,
        name: str,
        csv_bytes: bytes,
        *,
        description: str = "",
        delimiter: str = ",",
        author: str = "",
        build: bool = True,
        dictionary: int | None = None,
    ) -> Dataset:
        """A new dataset, version 1.0, every column as text. `build=False`
        leaves the build to the caller (the web app runs it in the background).
        `dictionary`: its row limit, for a dictionary — checked now, so a file
        that can't be one is refused before anything is kept."""
        name = _check_name(name)
        if self._load(name) is not None:
            raise DatasetError(f"a dataset named {name!r} already exists")
        raw = _read(csv_bytes, delimiter, "csv")
        sources = raw.columns
        rules = _default(sources)
        if dictionary is not None:
            _check_dictionary(raw, rules, dictionary)
        now = _now()
        doc = {
            "name": name, "description": description, "delimiter": delimiter,
            "author": author, "created_at": now, "updated_at": now,
            "current": None, "error": "", "versions": [],
        }
        self._store.put(_raw_key(name, 1, "csv"), csv_bytes)
        doc["versions"].append(_new_version(1, 0, sources, rules, author, "csv",
                                            size=len(csv_bytes), dictionary=dictionary))
        self._save(doc)
        return self._finish(name, build)

    def replace(
        self,
        name: str,
        csv_bytes: bytes,
        *,
        description: str | None = None,
        delimiter: str = ",",
        author: str = "",
        build: bool = True,
    ) -> Dataset:
        """A new upload: the next major, its mapping carried forward from the
        latest one. `description=None` keeps the current one."""
        doc = self._require(name)
        sources = _read(csv_bytes, delimiter, "csv").columns
        latest = _latest(doc)
        try:
            previous = column_map.parse(latest["mapping"], latest["sources"])
        except column_map.MappingError as exc:
            raise DatasetError(str(exc)) from exc
        rules = _default(sources, previous, latest["sources"])
        perms = column_map.permissions(latest["mapping"])       # who may read it carries over too
        keep = column_map.history(latest["mapping"])             # and how many uploads to keep
        kind = column_map.dictionary(latest["mapping"])          # and whether it's a dictionary
        major = max(v["major"] for v in doc["versions"]) + 1
        self._store.put(_raw_key(name, major, "csv"), csv_bytes)
        _drop_building(doc)
        minor = _next_minor(doc, column_map.dump(rules, perms, history=keep, dictionary=kind))
        doc["versions"].append(_new_version(major, minor, sources, rules, author, "csv", perms,
                                            size=len(csv_bytes), history=keep, dictionary=kind))
        doc["delimiter"] = delimiter
        doc["error"] = ""                        # a new try: the last failure is history
        if description is not None:
            doc["description"] = description
        self._save(doc)
        return self._finish(name, build)

    def create_query(self, name: str, frame: pl.DataFrame, source: dict, *, description: str = "",
                     author: str = "", build: bool = True, dictionary: int | None = None,
                     zone: str = "", columns: dict[str, tuple[str, str]] | None = None) -> Dataset:
        """A new dataset from a query's result (`frame`), version 1.0: each
        column read back as its type (a date with no zone in `zone`, the
        connection's), `source` — `{connection, query}` — kept in the
        mapping for the next refresh. `dictionary`: as `create`'s — a
        dictionary's columns stay text. `columns`: column -> `(name,
        description)`, what people read for it."""
        name = _check_name(name)
        if self._load(name) is not None:
            raise DatasetError(f"a dataset named {name!r} already exists")
        rules = _default(frame.columns, dtypes=None if dictionary is not None else _dtypes(frame), zone=zone)
        rules = [dataclasses.replace(r, label=columns[r.name][0], description=columns[r.name][1])
                 if r.name in (columns or {}) else r for r in rules]
        if dictionary is not None:
            _check_dictionary(frame, rules, dictionary)
        data = _parquet(frame)
        now = _now()
        doc = {
            "name": name, "description": description, "delimiter": ",",
            "author": author, "created_at": now, "updated_at": now,
            "current": None, "error": "", "versions": [],
        }
        self._store.put(_raw_key(name, 1, "parquet"), data)
        doc["versions"].append(_new_version(1, 0, frame.columns, rules, author, "parquet",
                                            size=len(data), source=source, dictionary=dictionary))
        self._save(doc)
        return self._finish(name, build)

    def refresh(self, name: str, frame: pl.DataFrame, *, mapping: str | None = None,
                author: str = "", build: bool = True, zone: str = "") -> Dataset:
        """A query's new result (`frame`): the next major, as an upload is.
        `mapping`: the YAML to carry forward — the latest version's unless a
        changed one comes with it (a new query, saved with its columns); its
        columns whose formulas still find what they read are kept, the
        result's new ones read back as their type (a date with no zone in
        `zone`, the connection's)."""
        doc = self._require(name)
        latest = _latest(doc)
        text = mapping if mapping is not None else latest["mapping"]
        try:
            previous = column_map.rules(text)
            perms = column_map.permissions(text)
            source = column_map.source(text)
            keep = column_map.history(text)
            kind = column_map.dictionary(text)
        except column_map.MappingError as exc:
            raise DatasetError(str(exc)) from exc
        rules = _default(frame.columns, previous, latest["sources"], None if kind is not None else _dtypes(frame),
                         zone=zone)
        if not rules:
            raise DatasetError("none of the mapping's columns are in the query's result")
        data = _parquet(frame)
        major = max(v["major"] for v in doc["versions"]) + 1
        self._store.put(_raw_key(name, major, "parquet"), data)
        _drop_building(doc)
        minor = _next_minor(doc, column_map.dump(rules, perms, source, keep, kind))
        doc["versions"].append(_new_version(major, minor, frame.columns, rules, author, "parquet", perms,
                                            len(data), source, keep, kind))
        doc["error"] = ""
        self._save(doc)
        return self._finish(name, build)

    def record_error(self, name: str, error: str) -> None:
        """A refresh that failed before there was a version to build — the
        database refused: shown as a failed build is, the data kept."""
        doc = self._require(name)
        doc["error"] = error
        self._save(doc)

    def every_version(self) -> list[dict]:
        """One row per version of every dataset, in every group the catalog
        holds — the `internal` connection's `dataset_versions` table."""
        every = getattr(self._catalog, "every", None)
        docs = every() if every else [("", n, self._catalog.load(n)) for n in self._catalog.names()]
        return [row for group, _, text in docs if text for row in _version_rows(group, column_map.safe_load(text))]

    def remap(self, name: str, mapping: str, *, author: str = "", build: bool = True) -> Dataset:
        """A new column mapping: the next minor (the dataset's one counter), on
        the latest major. Raises `DatasetError` when the YAML doesn't read or
        doesn't fit the upload."""
        doc = self._require(name)
        latest = _latest(doc)
        try:
            rules = column_map.parse(mapping, latest["sources"])
            perms = column_map.permissions(mapping)
            source = column_map.source(mapping)
            keep = column_map.history(mapping)       # `parse` refused a bad one
            kind = column_map.dictionary(mapping)
        except column_map.MappingError as exc:
            raise DatasetError(str(exc)) from exc
        text = column_map.dump(rules, perms, source, keep, kind)
        if text == latest["mapping"]:
            raise DatasetError("the mapping hasn't changed")
        if latest["status"] == "building":
            # Not built yet: this edit replaces it. Its number follows the same
            # rule against what's built — and an edit back to exactly that is
            # nothing to build at all.
            doc["versions"].remove(latest)
            base = _latest(doc) if doc["versions"] else None
            if base is not None and base["major"] == latest["major"] and base["mapping"] == text:
                self._save(doc)
                return self.get(name)
            minor = _next_minor(doc, text) if doc["versions"] else latest["minor"]
            doc["versions"].append(_new_version(latest["major"], minor, latest["sources"],
                                                rules, author, latest["raw"], perms, latest.get("size", 0),
                                                source, keep, kind))
        else:
            minor = max(v["minor"] for v in doc["versions"]) + 1
            doc["versions"].append(
                _new_version(latest["major"], minor, latest["sources"], rules, author, latest["raw"], perms,
                             latest.get("size", 0), source, keep, kind)
            )
        doc["error"] = ""
        self._save(doc)
        return self._finish(name, build)

    def build(self, name: str) -> dict[str, str] | None:
        """Compute the version waiting to be built, if any. On success it's
        published — the Parquet replaced, the version current — and the column
        renames it made are returned (old -> new), for the dashboards that need
        rewriting. On failure it's dropped, the previous version stays, and the
        error is recorded on the dataset. None when there was nothing to build."""
        doc = self._load(name)
        pending = next((v for v in (doc or {}).get("versions", []) if v["status"] == "building"), None)
        if pending is None:
            return None
        before = _find(doc, doc.get("current"))
        if _same_data(before, pending):
            return self._relabel(name, doc, before, pending)
        try:
            raw = _read(self._store.get(_raw_key(name, pending["major"], pending["raw"])),
                        doc.get("delimiter", ","), pending["raw"])
            rules = column_map.parse(pending["mapping"], pending["sources"])
            out = column_map.apply(column_map.as_text(raw), rules)
            row_limit = column_map.dictionary(pending["mapping"])
            if row_limit is not None:
                dictionaries.check(out, row_limit)
        except (DatasetError, column_map.MappingError, dictionaries.DictionaryError) as exc:
            return self._fail(name, pending, str(exc))
        # Service columns are built (a formula can fail on them too) and kept in
        # the schema, but left out of the file charts read — but for a period's
        # parts, which stay in it, hidden (`_for_charts`).
        service = [r.name for r in rules if r.service]
        buf = io.BytesIO()
        _for_charts(out, rules).write_parquet(buf)
        # Re-read: a newer edit may have replaced this version while it built.
        doc = self._load(name)
        mine = _find(doc, _label(pending))
        if mine is None or mine["status"] != "building":
            return None
        self._store.put(_data_key(name), buf.getvalue())
        counts, profile = _distinct(out), _profile(out)
        mine.update(status="ready", rows=out.height, columns=[
            {"name": n, "dtype": str(t), **({"service": True} if n in service else {}), "distinct": counts[n],
             **({"profile": profile[n]} if n in profile else {})}
            for n, t in out.schema.items()
        ])
        seen = _distinct_seen(out.drop(service), column_map.permissions(pending["mapping"]))
        if seen:
            mine["distinct_seen"] = seen
        doc.update(current=_label(mine), error="", updated_at=_now(), data_size=len(buf.getvalue()))
        self._prune(name, doc)
        self._save(doc)
        if before is None:
            return {}
        return column_map.renames(column_map.parse(before["mapping"], before["sources"]), rules)

    def _relabel(self, name: str, doc: dict, before: dict, pending: dict) -> dict[str, str]:
        """Publish `pending`, which builds what `before` built (only names and
        descriptions differ): its data, counts and columns are `before`'s, and
        the Parquet stays as it is."""
        kept = {k: before[k] for k in ("rows", "columns", "distinct_seen") if k in before}
        pending.update(status="ready", **kept)
        doc.update(current=_label(pending), error="", updated_at=_now())
        self._prune(name, doc)
        self._save(doc)
        return {}

    def rename(self, old: str, new: str, description: str | None = None) -> Dataset:
        """Edit a dataset's name and/or description. `description=None` keeps the
        current one."""
        doc = self._require(old)
        new = _check_name(new)
        if new != old and self._load(new) is not None:
            raise DatasetError(f"a dataset named {new!r} already exists")
        if description is not None:
            doc["description"] = description
        doc["updated_at"] = _now()
        if new != old:
            for key in self._keys(old):
                self._store.put(_folder(new) + key[len(_folder(old)):], self._store.get(key))
                self._store.delete(key)
            self._catalog.delete(old)
            doc["name"] = new
        self._save(doc)
        return self.get(new)

    def delete_major(self, name: str, major: int) -> None:
        """Drop an upload — its original file and every version made from it.
        Never the one in use, nor one being built."""
        doc = self._require(name)
        latest = _latest(doc)
        current = _find(doc, doc.get("current"))
        if major in (latest["major"], (current or {}).get("major")):
            raise DatasetError(f"version {major} is the one in use; upload a newer file first")
        gone = [v for v in doc["versions"] if v["major"] == major]
        if not gone:
            raise DatasetError(f"{name!r} has no version {major}")
        self._store.delete(_raw_key(name, major, gone[0]["raw"]))
        doc["versions"] = [v for v in doc["versions"] if v["major"] != major]
        self._save(doc)

    def delete(self, name: str) -> None:
        for key in self._keys(name):
            self._store.delete(key)
        self._catalog.delete(name)

    # --- internals -----------------------------------------------------------

    def _finish(self, name: str, build: bool) -> Dataset:
        if build:
            self.build(name)
            error = self.get(name).error
            if error:
                raise DatasetError(error)
        return self.get(name)

    def _fail(self, name: str, pending: dict, error: str) -> None:
        doc = self._load(name)
        doc["versions"] = [v for v in doc["versions"] if _label(v) != _label(pending)]
        doc["error"] = f"{_label(pending)}: {error}"
        if not doc["versions"]:                  # a first upload that never built
            self.delete(name)
            return None
        self._save(doc)
        return None

    def _prune(self, name: str, doc: dict) -> None:
        """Drop the uploads before the one in use past the newest its mapping's
        `history:` keeps — each one's file and versions. Uploads after it (one
        building) stay."""
        current = _find(doc, doc.get("current"))
        if current is None:
            return
        older = sorted({v["major"] for v in doc["versions"] if v["major"] < current["major"]}, reverse=True)
        for major in older[column_map.history(current["mapping"]):]:
            gone = next(v for v in doc["versions"] if v["major"] == major)
            self._store.delete(_raw_key(name, major, gone["raw"]))
            doc["versions"] = [v for v in doc["versions"] if v["major"] != major]

    def _keys(self, name: str) -> list[str]:
        return [k for k in self._store.list_keys() if k.startswith(_folder(name))]

    def _load(self, name: str) -> dict | None:
        text = self._catalog.load(name)
        if not text:
            return None
        doc = copy.deepcopy(_parsed(text))     # the caller may change it and save
        # Mappings saved under the earlier, wider set of types read as today's.
        for v in doc.get("versions", []):
            v["mapping"] = column_map.upgrade(v.get("mapping", ""))
        # Permissions kept beside the versions, before they were part of the
        # mapping: into the published and the latest mapping, as they stood.
        loose = doc.pop("permissions", None)
        if loose is not None and doc.get("versions"):
            grants = {r: [] if spec == FULL else list(spec) for r, spec in loose.items()}
            for v in {id(v): v for v in (_find(doc, doc.get("current")), _latest(doc)) if v}.values():
                v["mapping"] = column_map.with_permissions(v["mapping"], grants)
            self._save(doc)
        if self._measure(name, doc):
            self._save(doc)
        return doc

    def _measure(self, name: str, doc: dict) -> bool:
        """Documents from before sizes were kept get them from the files
        themselves, once. True when one was added."""
        added = False
        for v in doc.get("versions", []):
            if "size" not in v:
                v["size"] = self._size(_raw_key(name, v["major"], v["raw"]))
                added = True
        if "data_size" not in doc and doc.get("current"):
            doc["data_size"] = self._size(_data_key(name))
            added = True
        return added

    def _size(self, key: str) -> int:
        try:
            return self._store.size(key)
        except Exception:                        # gone, or the store can't say
            return 0

    def _require(self, name: str) -> dict:
        doc = self._load(name)
        if doc is None:
            raise DatasetError(f"unknown dataset {name!r}")
        return doc

    def _save(self, doc: dict) -> None:
        self._catalog.save(doc["name"], _dump(doc))

    def _migrate_unversioned(self) -> None:
        """Datasets from before versions — `<name>.parquet` + `<name>.yaml` with
        guessed types — become version 1.0, their file kept as the original and
        their types as the mapping, so dashboards read them exactly as before."""
        keys = set(self._store.list_keys())
        for meta_key in [k for k in keys if "/" not in k and k.endswith(".yaml")]:
            name = meta_key.removesuffix(".yaml")
            if f"{name}.parquet" not in keys or self._catalog.load(name) is not None:
                continue
            old = column_map.safe_load(self._store.get(meta_key).decode("utf-8"))
            data = self._store.get(f"{name}.parquet")
            columns = [(c["name"], c["dtype"]) for c in old.get("columns", [])]
            version = _new_version(1, 0, [c for c, _ in columns], column_map.from_dtypes(columns),
                                   old.get("author", ""), "parquet", size=len(data))
            version.update(status="ready", rows=old.get("rows", 0),
                           columns=[{"name": c, "dtype": t} for c, t in columns])
            updated = _unix(old.get("updated_at", ""))
            self._store.put(_raw_key(name, 1, "parquet"), data)
            self._store.put(_data_key(name), data)
            self._save({
                "name": name, "description": old.get("description", ""),
                "delimiter": old.get("delimiter", ","), "author": old.get("author", ""),
                "created_at": updated, "updated_at": updated,
                "current": "1.0", "error": "", "versions": [version], "data_size": len(data),
            })
            self._store.delete(f"{name}.parquet")
            self._store.delete(meta_key)


# --- version records (plain dicts in the YAML document) -----------------------------


def _same_data(before: dict | None, pending: dict) -> bool:
    """`pending` builds what `before` (the version in use) built: the same
    upload, and a mapping that differs only in columns' names and descriptions."""
    if before is None or before.get("status") != "ready":
        return False
    same_upload = all(before.get(k) == pending.get(k) for k in ("major", "raw", "sources"))
    return same_upload and column_map.only_labels_differ(before["mapping"], pending["mapping"])


def _new_version(major: int, minor: int, sources: list[str], rules, author: str, raw: str,
                 permissions: dict | None = None, size: int = 0, source: dict | None = None,
                 history: int = 0, dictionary: int | None = None) -> dict:
    """`size`: the upload's bytes — every version of a major is built from
    the same file, so each carries it."""
    return {
        "major": major, "minor": minor, "status": "building",
        "created_at": _now(), "author": author, "rows": 0,
        "raw": raw, "size": size, "sources": list(sources), "columns": [],
        "mapping": column_map.dump(rules, permissions, source, history, dictionary),
    }


def _check_dictionary(raw: pl.DataFrame, rules, row_limit: int) -> None:
    """Refuse a new dictionary its data can't make, as its build would."""
    try:
        dictionaries.check(column_map.apply(column_map.as_text(raw), rules), row_limit)
    except (column_map.MappingError, dictionaries.DictionaryError) as exc:
        raise DatasetError(str(exc)) from exc


def _default(*args, **kwargs) -> list:
    """`column_map.default`, its refusal (a header name a column can't take) as
    the dataset's error."""
    try:
        return column_map.default(*args, **kwargs)
    except column_map.MappingError as exc:
        raise DatasetError(str(exc)) from exc


def _label(v: dict) -> str:
    return f"{v['major']}.{v['minor']}"


def _order(v: dict) -> tuple[int, int]:
    return v["major"], v["minor"]


def _find(doc: dict, label: str | None) -> dict | None:
    return next((v for v in doc["versions"] if _label(v) == label), None) if label else None


# A dataset's document is read on every render (its details), and parsing it is
# most of that: each version keeps its columns, profile and mapping. Kept by its
# text, which the catalog gives each time, so a changed document is parsed
# again; `_load` hands out a copy, never this one.
@functools.lru_cache(maxsize=64)
def _parsed(text: str) -> dict:
    return column_map.safe_load(text)


def _latest(doc: dict) -> dict:
    return max(doc["versions"], key=_order)


def _next_minor(doc: dict, mapping: str) -> int:
    """The minor for a new version with `mapping`: the latest version's when the
    mapping is the same (an upload that changed nothing in it), else the next
    of the dataset's one counter."""
    latest = _latest(doc)
    if latest["mapping"] == mapping:
        return latest["minor"]
    return max(v["minor"] for v in doc["versions"]) + 1


def _drop_building(doc: dict) -> None:
    """A new upload supersedes a version still waiting to be built."""
    doc["versions"] = [v for v in doc["versions"] if v["status"] != "building"]


def _version(v: dict) -> Version:
    return Version(v["major"], v["minor"], v["created_at"], v.get("author", ""), v["status"],
                   v.get("rows", 0), v["mapping"], list(v["sources"]), v.get("size", 0),
                   v.get("raw") == "parquet" and column_map.source(v["mapping"]) is not None)


def _version_rows(group: str, doc: dict) -> list[dict]:
    """A dataset's versions as rows — no mappings, no columns: what usage
    analytics reads."""
    current = doc.get("current")
    return [{
        "group_name": group, "dataset": doc.get("name", ""), "version": _label(v),
        "current": _label(v) == current, "status": v.get("status", ""), "author": v.get("author", ""),
        "created_at": v.get("created_at", 0), "rows": v.get("rows", 0), "size": v.get("size", 0),
        "data_size": doc.get("data_size", 0) if _label(v) == current else 0,
        "error": doc.get("error", "") if _label(v) == current else "",
    } for v in doc.get("versions", [])]


def _dtypes(frame: pl.DataFrame) -> dict[str, str]:
    return {c: str(t) for c, t in frame.schema.items()}


def _parquet(frame: pl.DataFrame) -> bytes:
    buf = io.BytesIO()
    frame.write_parquet(buf)
    return buf.getvalue()


def _stored(doc: dict) -> int:
    """Bytes a dataset keeps: each upload's original once, and the built
    Parquet charts read."""
    uploads = {v["major"]: v.get("size", 0) for v in doc.get("versions", [])}
    return sum(uploads.values()) + doc.get("data_size", 0)


def _for_charts(out: pl.DataFrame, rules: list) -> pl.DataFrame:
    """The built columns as `data.parquet` keeps them: no service column, but
    a period's part, which is kept under its hidden name (`period.hidden`);
    and each period as its marker, with no values — a scan builds it from its
    parts (`period.py`)."""
    parts = {p for r in rules for p in (column_map.period_of(r.formula) or ())}
    names = {r.name: period.hidden(r.name) if r.service and r.name in parts else r.name for r in rules}
    columns = []
    for r in rules:
        if r.service and r.name not in parts:
            continue
        found = column_map.period_of(r.formula)
        if found:
            dtype = pl.Struct({names[p]: out.schema[p] for p in found})
            columns.append(period.marker(r.name, dtype, out.height))
        else:
            columns.append(out.get_column(r.name).alias(names[r.name]))
    return pl.DataFrame(columns)


def _distinct(frame: pl.DataFrame) -> dict[str, int]:
    """Column -> its number of distinct values, no value not counted. A list
    column counts the distinct items of all its lists."""
    out = {}
    for column, dtype in frame.schema.items():
        values = frame.get_column(column)
        if isinstance(dtype, pl.List):
            values = values.explode()
        out[column] = values.drop_nulls().n_unique()
    return out


TOP_VALUES = 10


def _profile(frame: pl.DataFrame) -> dict[str, dict]:
    """Column -> what its values are like, counted at build for the dataset's
    page: `empty` (rows with no value — an empty list too), `top` (the most
    frequent values with their counts, when a value is there more than once)
    and `min` / `max` (a number's or a date's). A period has none: its parts
    have theirs. Values are text, as the page shows them."""
    out = {}
    for column, dtype in frame.schema.items():
        if isinstance(dtype, pl.Struct):
            continue
        values = frame.get_column(column)
        entry = {"empty": values.null_count()}
        if isinstance(dtype, pl.List):
            entry["empty"] = int((values.list.len().fill_null(0) == 0).sum())
            values = values.explode()
        present = values.drop_nulls()
        if present.len() and (dtype.is_numeric() or dtype.is_temporal()):
            entry["min"], entry["max"] = _shown(present.min()), _shown(present.max())
        # Renamed: a column may be called anything, `n` too.
        counts = (present.alias("value").value_counts(name="n")
                  .sort(["n", "value"], descending=[True, False]).head(TOP_VALUES))
        if counts.height and counts.get_column("n").max() > 1:
            entry["top"] = [[_shown(v), int(n)] for v, n in counts.iter_rows()]
        out[column] = entry
    return out


def _shown(value) -> str:
    """A value as the page shows it: a date to the minute, a number as
    written, yes / no as true / false."""
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M") + (" UTC" if value.tzinfo else "")
    if isinstance(value, float):
        return f"{value:.10g}"
    return str(value)


def _distinct_seen(frame: pl.DataFrame, permissions: dict[str, list[dict]]) -> dict[str, dict[str, int]]:
    """For each role with filters (`permissions`), the count of the rows it
    sees (`_distinct`), keyed by its filters (`_filters_key`): a reader is
    known by their grant. Counted at build, so the dataset's page doesn't
    read the data for it. A role whose filters name a column the data lacks
    sees nothing: no count."""
    from fireflyer.scan import NoAccess, narrow

    out = {}
    for filters in permissions.values():
        key = _filters_key(filters)
        if not filters or key in out:
            continue
        try:
            out[key] = _distinct(narrow(frame.lazy(), filters).collect())
        except NoAccess:
            continue
    return out


def _filters_key(filters: list[dict]) -> str:
    """A role's filters as one text, the same for the same filters."""
    return json.dumps(filters, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _read(data: bytes, delimiter: str, kind: str, rows: int | None = None) -> pl.DataFrame:
    """An original file — every CSV column as text; the mapping types them."""
    try:
        if kind == "parquet":
            return pl.read_parquet(io.BytesIO(data), n_rows=rows)
        return pl.read_csv(io.BytesIO(data), separator=delimiter, infer_schema=False, n_rows=rows)
    except Exception as exc:
        raise DatasetError(f"could not read CSV: {exc}") from exc


def _unix(iso: str) -> int:
    try:
        return int(datetime.fromisoformat(iso).timestamp())
    except (TypeError, ValueError):
        return _now()


def _dump(doc: dict) -> str:
    # Mappings are YAML themselves: kept as block text so the document reads well.
    return yaml.dump(doc, Dumper=_Dumper, sort_keys=False, allow_unicode=True)


class _Dumper(yaml.SafeDumper):
    pass


def _str(dumper, text: str):
    style = "|" if "\n" in text else None
    return dumper.represent_scalar("tag:yaml.org,2002:str", text, style=style)


_Dumper.add_representer(str, _str)
