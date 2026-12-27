"""Dashboard calcs — named aggregations over a dataset.

A dashboard declares a top-level `calcs:` block **keyed by dataset**; each
calc has a stable key, a definition, and display metadata. Charts no longer
carry an `agg`/`value` pair — they name a calc and supply the dimension to
break it down by. See architecture.md, "Calcs".

A calc is one of three kinds:

- **Aggregate** — `agg` + a row-level `formula` (an expression over *columns*),
  reduced per group. A bare column (`amount`) is the trivial case; `price * qty`
  is the pre-aggregate case. Optional `filters` pre-narrow the rows this calc
  sees (that's how conditional aggregation is expressed).
- **Derived** — a `formula` over *other calc keys*, no `agg`. Computed per
  group after the aggregates, so `revenue / orders_count` is a true per-group
  ratio. Its leaves must be aggregate calcs (no derived-of-derived).
- **Column** — a row-level `formula`, no `agg`. Not a value but a **dimension**:
  `attach` materializes it onto the scan, so it can be a chart's `x`/`column`
  (or feed a filter or another calc) exactly like a real dataset column. This is
  how `str2dt(order_date, YYYYMMDD)` puts a string date on an axis.

Nothing in the YAML names the kind. `agg` means aggregate; a bare formula is
sorted into derived vs column by **what it references** — sibling calcs make it
derived, dataset columns make it a column (see `_classify`). All three share the
same tiny expression grammar (`+ - * /`, parens, numeric literals, and the
`str2dt()`, `to_number()`, `to_bool()` and `to_list()` functions); the only difference is
what a bare name resolves to. A column calc can also be a whole `lookup()`
formula: the ids of a dictionary (`dictionaries.py`).
"""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass, replace
from decimal import ROUND_DOWN, Decimal

import polars as pl

from fireflyer import filters as filters_mod
from fireflyer import period, when

# The reductions a calc's `agg` may name. `count` needs no formula (row
# count); the rest reduce the calc's row-level formula. Deliberately small —
# no median/percentile (non-trivial, pushdown-hostile).
AGGS = ("count", "sum", "dcount", "min", "max", "avg")

# A calc's kind — never written in the YAML. `agg` means "aggregate"; a bare
# formula is sorted into "derived" vs "column" by what it references, which needs
# the whole set, so `_parse_calc` leaves it `_UNCLASSIFIED` for `_classify`.
_UNCLASSIFIED = "formula"

# Internal column name for the computed calc value in an aggregated frame.
VALUE = "__value__"


class CalcError(ValueError):
    """Raised for any malformed calc — message is shown to the user."""


# --- Expression grammar -------------------------------------------------------
#
# One recursive-descent parser turns a formula string into a polars expression.
# Identifiers are handed to a `resolve` callback: for a row-level formula they
# become `pl.col(<column>)`, for a derived formula `pl.col(<leaf calc>)` —
# same grammar, different leaf meaning. Numbers are literals; `+ - * /`, parens
# and unary minus compose them. No comparisons — aggregation is expressed by
# `agg:`, not inside the formula. The functions are `str2dt()`, `to_number()`,
# `to_bool()`, `to_list()` (see their `_expr`s), `greater()` / `lesser()` (the
# largest / smallest of two or more values), and `filter_value()` /
# `filter_operator()`, which read the filters that narrow the rows (`Seen`).
# An index — `stay[0]` — reads a period's start or end, or an item of a
# `filter_value()`. Anything else is rejected.

_TOKEN_RE = re.compile(r"\d+(?:\.\d+)?|[A-Za-z_]\w*|\S")
_NAME_RE = re.compile(r"[A-Za-z_]\w*")

# Both ways a `str2dt()` call can arrive malformed are overwhelmingly the same
# mistake: written inline as `{formula: str2dt(day, YYYYMMDD)}`, YAML splits the
# flow mapping on str2dt()'s comma and the formula reaches us truncated to
# `str2dt(day`. Worth saying out loud — the raw parse error is baffling otherwise.
_FLOW_MAPPING_HINT = (
    " If the calc is written inline as `{...}`, quote the formula "
    "(`{formula: 'str2dt(day, YYYYMMDD)'}`) — the comma otherwise splits the "
    "YAML flow mapping."
)


def _tokenize(text: str) -> list[tuple[str, int]]:
    """`(token, offset)` pairs — the offset lets the parser slice a `str2dt()`
    pattern straight out of the source. Nothing is rejected here: a character
    the grammar doesn't accept is reported by the parser, which knows what it
    was expecting (a pattern's `-`, `:` and `+` are ordinary text inside
    `str2dt()` and a syntax error anywhere else)."""
    return [(m.group(), m.start()) for m in _TOKEN_RE.finditer(text)]


class _Parser:
    """expr := term (('+'|'-') term)* ; term := factor (('*'|'/') factor)* ;
    factor := number | call | name [index] | '(' expr ')' | '-' factor ;
    call := 'str2dt' '(' name ',' <raw pattern> ')' | 'to_number' '(' expr ')'
          | 'to_bool' '(' expr ')' | 'to_list' '(' name [',' <raw separator>] ')'
          | ('greater' | 'lesser') '(' expr (',' expr)+ ')'
          | 'filter_value' '(' name ')' [index] | 'filter_operator' '(' name ')' ;
    index := '[' digits ']'.

    `schema` (the frame's, when known) lets it check what a value is: a
    period's index, `greater()`'s kinds, `filter_value()`'s type. `filters`
    are what `filter_value()` reads; `in_mapping` refuses it — a dataset's
    mapping is built before any filter exists."""

    def __init__(self, text: str, tokens: list[tuple[str, int]], resolve,
                 schema=None, filters=(), in_mapping: bool = False):
        self.text = text
        self.tokens = tokens
        self.pos = 0
        self.resolve = resolve
        self.schema = schema
        self.filters = filters
        self.in_mapping = in_mapping
        self.names: set[str] = set()

    def _peek(self) -> str | None:
        return self.tokens[self.pos][0] if self.pos < len(self.tokens) else None

    def _eat(self) -> str:
        tok = self.tokens[self.pos][0]
        self.pos += 1
        return tok

    def _offset(self, index: int) -> int:
        """Where token `index` starts in the source (end of text if past it)."""
        return self.tokens[index][1] if index < len(self.tokens) else len(self.text)

    def parse(self) -> pl.Expr:
        if not self.tokens:
            raise CalcError("empty formula")
        expr = self._expr()
        if self.pos != len(self.tokens):
            raise CalcError(f"unexpected {self._peek()!r} in formula")
        return expr

    def _expr(self) -> pl.Expr:
        expr = self._term()
        while self._peek() in ("+", "-"):
            op = self._eat()
            rhs = self._term()
            expr = expr + rhs if op == "+" else expr - rhs
        return expr

    def _term(self) -> pl.Expr:
        expr = self._factor()
        while self._peek() in ("*", "/"):
            op = self._eat()
            rhs = self._factor()
            expr = expr * rhs if op == "*" else expr / rhs
        return expr

    def _factor(self) -> pl.Expr:
        tok = self._peek()
        if tok is None:
            raise CalcError("unexpected end of formula")
        if tok == "-":
            self._eat()
            return -self._factor()
        if tok == "(":
            self._eat()
            expr = self._expr()
            if self._peek() != ")":
                raise CalcError("missing ')' in formula")
            self._eat()
            return expr
        if re.fullmatch(r"\d+(?:\.\d+)?", tok):
            self._eat()
            return pl.lit(float(tok))
        if _NAME_RE.fullmatch(tok):
            self._eat()
            if self._peek() == "(":
                expr = self._call(tok)
                if self._peek() == "[":
                    raise CalcError(f"{tok}() takes no index: only a period, or filter_value(), takes one")
                return expr
            self.names.add(tok)
            expr = self.resolve(tok)
            index = self._index()
            return expr if index is None else self._part(tok, expr, index)
        raise CalcError(f"unexpected {tok!r} in formula")

    def _index(self) -> int | None:
        """`[<digits>]` after a value, or None when there is none."""
        if self._peek() != "[":
            return None
        self._eat()
        tok = self._peek()
        if tok is None or not tok.isdigit():
            raise CalcError("an index is a whole number in brackets, e.g. stay[0]")
        self._eat()
        if self._peek() != "]":
            raise CalcError("missing ']' after the index")
        self._eat()
        return int(tok)

    def _part(self, name: str, expr: pl.Expr, index: int) -> pl.Expr:
        """`stay[0]` / `stay[1]`: a period's start / end, for each row — a
        hidden part (`service: true`) is read this way."""
        dtype = self.schema.get(name) if self.schema is not None else None
        if dtype is not None and not period.is_period(dtype):
            raise CalcError(f"{name}[{index}]: only a period, or filter_value(), takes an index — "
                            f"{name!r} is {_kind(dtype)}")
        if index > 1:
            raise CalcError(f"{name}[{index}]: a period has [0], its start, and [1], its end")
        return expr.struct[index]

    def _call(self, name: str) -> pl.Expr:
        """`str2dt(<column>, <pattern>)` or `to_number(<expr>)`. A str2dt
        pattern is a literal like `YYYY-MM-DD HH:mm:ssZ`, whose `-`, `:`, `+`
        and spaces are not expression syntax, so it's taken as the **raw
        source** between the comma and the closing paren rather than re-joined
        from tokens."""
        if name in ("to_number", "to_bool"):
            self._eat()  # '('
            inner = self._expr()
            if self._peek() != ")":
                raise CalcError(f"missing ')' in {name}()")
            self._eat()
            return to_number_expr(inner) if name == "to_number" else to_bool_expr(inner)
        if name == "to_list":
            return self._to_list()
        if name in ("greater", "lesser"):
            return self._extreme(name)
        if name in ("filter_value", "filter_operator"):
            return self._filter(name)
        if name == "lookup":
            # Cut short at its comma, it's the inline-YAML mistake str2dt() has.
            hint = "" if ")" in self.text else _FLOW_MAPPING_HINT.replace(
                "str2dt(day, YYYYMMDD)", "lookup(city_id, cities)")
            raise CalcError(
                f"lookup() is a whole formula on its own, e.g. lookup(city_id, cities).{hint}"
            )
        if name == "to_period":
            raise CalcError("to_period() is a whole formula on its own, of two column names, "
                            "e.g. to_period(check_in, check_out)")
        if name != "str2dt":
            raise CalcError(
                f"unknown function {name!r} in formula — there are str2dt(), to_number(), "
                "to_bool(), to_list(), greater(), lesser(), filter_value(), filter_operator(), "
                "lookup() and to_period()"
            )
        self._eat()  # '('
        column = self._peek()
        if column is None or not _NAME_RE.fullmatch(column):
            raise CalcError("str2dt() takes a column name as its first argument")
        self._eat()
        if self._peek() != ",":
            raise CalcError(
                "str2dt() takes a pattern as its second argument, "
                f"e.g. str2dt(order_date, YYYYMMDD).{_FLOW_MAPPING_HINT}"
            )
        self._eat()  # ','
        close = self._find_close()
        pattern = self.text[self._offset(self.pos) : self._offset(close)].strip()
        self.pos = close + 1
        self.names.add(column)
        return _str2dt_expr(column, pattern)

    def _extreme(self, name: str) -> pl.Expr:
        """`greater(a, b, …)` / `lesser(a, b, …)`: the largest / smallest of
        two or more dates or numbers, for each row. A null is left out; all
        null gives null."""
        self._eat()  # '('
        values = [self._expr()]
        while self._peek() == ",":
            self._eat()
            values.append(self._expr())
        if self._peek() != ")":
            raise CalcError(f"missing ')' in {name}()")
        self._eat()
        if len(values) < 2:
            raise CalcError(f"{name}() takes two values or more, e.g. {name}(closed_at, deadline)")
        self._check_kinds(name, values)
        return pl.max_horizontal(*values) if name == "greater" else pl.min_horizontal(*values)

    def _check_kinds(self, name: str, values: list[pl.Expr]) -> None:
        """`greater()` / `lesser()` compare dates, or numbers, or durations —
        one kind. Polars would compare text too, as text: `"10" < "9"`."""
        if self.schema is None:
            return
        try:
            types = pl.LazyFrame(schema=self.schema).select(
                [v.alias(f"_{i}") for i, v in enumerate(values)]).collect_schema()
        except pl.exceptions.PolarsError:
            return                  # a value Polars can't make: it says why when it runs
        kinds = set()
        for dtype in types.values():
            if dtype == pl.Null:
                continue
            if dtype in (pl.Date, pl.Datetime):
                kinds.add("dates")
            elif dtype == pl.Duration:
                kinds.add("durations")
            elif dtype.is_numeric():
                kinds.add("numbers")
            else:
                raise CalcError(f"{name}() takes dates or numbers, and one of its values is {_kind(dtype)} — "
                                "read it with to_number() or str2dt() first")
        if len(kinds) > 1:
            raise CalcError(f"{name}() takes values of one kind, and these are {' and '.join(sorted(kinds))}")

    def _filter(self, name: str) -> pl.Expr:
        """`filter_value(<column>)` / `filter_operator(<column>)`: the
        filters on the column that narrow these rows, as one
        (`filters.merged`) — a literal, the same for each row."""
        self._eat()  # '('
        column = self._peek()
        if column is None or not _NAME_RE.fullmatch(column):
            raise CalcError(f"{name}() takes a column name, e.g. {name}(stay)")
        self._eat()
        if self._peek() != ")":
            raise CalcError(f"missing ')' in {name}()")
        self._eat()
        if self.in_mapping:
            raise CalcError(f"{name}() reads a dashboard's filters, so a dataset's mapping can't have it")
        self.names.add(column)
        found = filters_mod.merged(self.filters, column)
        if name == "filter_operator":
            return pl.lit(found[0] if found else None, dtype=pl.String)
        dtype = self.schema.get(column) if self.schema is not None else None
        return _filter_value(found, dtype, self._index())

    def _to_list(self) -> pl.Expr:
        """`to_list(<column>)` or `to_list(<column>, <separator>)`. Like a
        str2dt pattern, the separator is the raw source up to the `)` — `;`,
        `|` and `/` aren't expression syntax — quoted when it's a space or
        starts or ends with one (`to_list(words, ' ')`)."""
        self._eat()  # '('
        column = self._peek()
        if column is None or not _NAME_RE.fullmatch(column):
            raise CalcError("to_list() takes a column name, e.g. to_list(tags)")
        self._eat()
        self.names.add(column)
        if self._peek() == ")":
            self._eat()
            return to_list_expr(column)
        if self._peek() != ",":
            raise CalcError("missing ')' in to_list()")
        self._eat()  # ','
        close = self._find_close("to_list")
        separator = self.text[self._offset(self.pos) : self._offset(close)].strip()
        self.pos = close + 1
        if len(separator) >= 2 and separator[0] == separator[-1] and separator[0] in "'\"":
            separator = separator[1:-1]
        if not separator:
            raise CalcError("to_list() needs a separator after its comma, e.g. to_list(tags, ;)")
        return to_list_expr(column, separator)

    def _find_close(self, function: str = "str2dt") -> int:
        """Index of the `)` token closing the current call."""
        for i in range(self.pos, len(self.tokens)):
            if self.tokens[i][0] == ")":
                return i
        raise CalcError(f"missing ')' in {function}().{_FLOW_MAPPING_HINT}")


def _kind(dtype) -> str:
    """A type as a message names it."""
    if dtype == pl.String:
        return "text"
    if period.is_period(dtype):
        return "a period"
    return str(dtype)


def _filter_value(found: tuple | None, dtype, index: int | None) -> pl.Expr:
    """`filter_value()`'s literal, from the merged filter `found`. A date or
    a period column: its range, two instants in the column's zone (null
    without a range). Any other column: the filter's values as text. With
    `index`, one item, null when there is none."""
    op, values = found or (None, ())
    moment = _moment_type(dtype)
    if moment is not None:
        if found is None and index is None:
            return pl.lit(None, dtype=pl.List(moment))
        pair = [period.literal(v, moment.time_zone) for v in (values if op == "between" else (None, None))]
        if index is None:
            return pl.concat_list(pair)
        return pair[index] if index < 2 else pl.lit(None, dtype=moment)
    texts = list(values) if found else None
    if index is None:
        return pl.lit(texts, dtype=pl.List(pl.String))
    return pl.lit(texts[index] if texts and index < len(texts) else None, dtype=pl.String)


def _moment_type(dtype):
    """The Datetime type of a date column, or of a period's parts; else None."""
    if isinstance(dtype, pl.Datetime):
        return dtype
    if dtype == pl.Date:
        return pl.Datetime("us", "UTC")
    if period.is_period(dtype):
        return dtype.fields[0].dtype
    return None


def compile_formula(text: str, resolve, *, schema=None, filters=(), in_mapping: bool = False) -> tuple[pl.Expr, set[str]]:
    """Compile a formula to `(expr, referenced_names)`. `resolve(name)` maps a
    bare identifier to a polars expression. `schema`, `filters` and
    `in_mapping`: see `_Parser`."""
    def parser_of(source: str) -> _Parser:
        return _Parser(source, _tokenize(source), resolve, schema, filters, in_mapping)

    parts = period_of(text)
    if parts is not None:
        # The fields are named after the parts: the schema says what a
        # period is made of (`period.py`).
        return pl.struct(*(resolve(p).alias(p) for p in parts)), set(parts)
    found = lookup_of(text)
    if found is not None:
        if found.source == found.column:
            # Not cast to text here: the column may be a list already. A chart
            # reads it through `dictionaries.with_names`, which casts.
            return resolve(found.column), {found.column}
        parser = parser_of(found.source)
        return parser.parse(), parser.names
    parser = parser_of(text)
    return parser.parse(), parser.names


# `to_period(<start>, <end>)` makes a period of two date-and-time columns
# (`period.py`). Only a whole formula, and only of two column names: a period
# is filtered on its parts, which must be real columns.
_PERIOD_RE = re.compile(r"\s*to_period\s*\(\s*([^\W\d]\w*)\s*,\s*([^\W\d]\w*)\s*\)\s*")


def period_of(text: str) -> tuple[str, str] | None:
    """`(start, end)` when `text` is a `to_period()` formula, else None."""
    m = _PERIOD_RE.fullmatch(text or "")
    return (m.group(1), m.group(2)) if m else None


# `lookup(<column>, <dictionary>)` marks a column as the ids of a dictionary
# (`dictionaries.py`): its values stay the ids, and charts show the
# dictionary's names for them. Only a whole formula: an id in arithmetic means
# nothing. The dictionary is a dataset reference, `cities` or `common:cities`.
#
# A **tree column** (`dictionaries.py`): the column is a list of ids, from the
# row's own item to the root — `lookup(to_list(unit_ids), units)` — or the
# third argument names a list column of the dictionary that holds that list
# for each item — `lookup(unit_id, units, path)`.
_LOOKUP_RE = re.compile(
    r"\s*lookup\s*\(\s*(to_list\s*\(\s*([^\W\d]\w*)[^)]*\)|[^\W\d]\w*)\s*,"
    r"\s*([A-Za-z0-9_.:-]+)\s*(?:,\s*([^\W\d]\w*)\s*)?\)\s*"
)


@dataclass(frozen=True)
class Lookup:
    """A `lookup()` formula. `source` is its first argument as written — a
    column, or `to_list(<column>…)`; `column` the column it reads."""

    source: str
    column: str
    dictionary: str
    path: str | None = None


def lookup_order_error(found: Lookup, columns) -> str:
    """The message for a `lookup()` written in the order of 0.34 and before,
    `lookup(<dictionary>, <column>)` — its column is not one of `columns`, but
    its dictionary is. "" when the order is right, or can't be told."""
    names = set(columns)
    if found.column in names or found.dictionary not in names or found.path:
        return ""
    return (f"lookup() takes the column first: lookup({found.dictionary}, {found.column})"
            f" — not lookup({found.column}, {found.dictionary})")


# A column's name: letters (any script), digits and `_`, not starting with a
# digit — the names a database takes unquoted. No dot, so `city.region` can
# only mean the `region` of the dictionary behind `city`; no spaces or signs.
_COLUMN_NAME_RE = re.compile(r"[^\W\d]\w*")


def column_name_error(name: str) -> str:
    """Why `name` can't be a column's name, or "" when it can."""
    if _COLUMN_NAME_RE.fullmatch(name):
        return ""
    return (f"{name!r} can't be a column name: use letters, digits and _, and "
            "start with a letter or _ (rename it)")


def lookup_of(text: str) -> Lookup | None:
    """The `Lookup` when `text` is a `lookup()` formula, else None."""
    m = _LOOKUP_RE.fullmatch(text or "")
    if not m:
        return None
    source = m.group(1).strip()
    return Lookup(source, m.group(2) or source, m.group(3), m.group(4))


# `str2dt(<column>, <pattern>[<zone>])` turns a string (or integer) column
# into an instant (a UTC Datetime), so a `YYYYMMDD` column can be a chart's axis. The pattern is
# written the way people write dates; these tokens map to strptime codes and
# every other character passes through as a literal separator.
_PATTERN_CODES = {
    "YYYY": "%Y",
    "YY": "%y",
    "MM": "%m",   # month; lowercase `mm` is minutes
    "DD": "%d",
    "HH": "%H",
    "mm": "%M",
    # `%.f` makes fractional seconds **optional**, so one pattern covers both
    # `17:14:03` and `17:14:03.123456` — a distinction most people don't know
    # their export makes, and which otherwise silently nulls every row.
    "ss": "%S%.f",
    # `%#z` accepts `+03:00`, `+0300` and a bare `Z` (Zulu) alike.
    "Z": "%#z",
}
_PATTERN_CODE_RE = re.compile("|".join(sorted(_PATTERN_CODES, key=len, reverse=True)))
# Any of these makes the text carry a time. `Z` counts: an offset is only
# meaningful on a value that carries a time.
_TIME_CODES = ("HH", "mm", "ss", "Z")
_UTC = pl.Datetime("us", "UTC")
# The zone of the text, after the pattern: `YYYY-MM-DD[Europe/Kyiv]`.
_ZONE_SUFFIX_RE = re.compile(r"\[([^\[\]]*)\]$")


def _pattern_zone(raw: str) -> tuple[str, str]:
    """`YYYY-MM-DD[Europe/Kyiv]` -> the pattern and the zone ("" for none).
    The zone goes in brackets after the pattern, as RFC 9557 writes it after
    a time (`2026-06-01T10:00+03:00[Europe/Kyiv]`)."""
    raw = raw.strip()
    before, comma, tail = raw.rpartition(",")
    if comma and when.zone_info(tail.strip()):
        raise CalcError(f"str2dt() takes the zone in brackets after the pattern: "
                        f"{before.strip()}[{tail.strip()}]")
    found = _ZONE_SUFFIX_RE.search(raw)
    if not found:
        return raw, ""
    zone = found.group(1).strip()
    if not when.zone_info(zone):
        raise CalcError(f"str2dt(): {zone!r} is not a time zone — write one such as Europe/Kyiv or UTC")
    return raw[:found.start()].rstrip(), zone


def _str2dt_expr(column: str, pattern: str) -> pl.Expr:
    """Parse `column` with `pattern` into an instant, in UTC. Values that
    don't match become null (`strict=False`) — one malformed row shouldn't
    blow up a dashboard — and the column is cast to text first so an integer
    `20240115` parses too. A date with no time is 00:00.

    The zone of the text: a pattern ending in `Z` reads the offset from each
    value (`2024-06-26 17:14:03+03:00` is `14:14:03` UTC); else the zone in
    brackets after the pattern, `str2dt(day, YYYY-MM-DD[Europe/Kyiv])`; else UTC. A local
    time the clocks skip moves forward by the gap (an hour), one they pass
    twice takes the earlier (`when.localize`).

    A cell may also hold a relative value (`now-3d`, `day-1d+9h`), resolved
    in that zone on every read — inline data that stays recent."""
    pattern, zone = _pattern_zone(pattern)
    if not pattern:
        raise CalcError("str2dt() needs a pattern, e.g. str2dt(order_date, YYYYMMDD)")
    fmt, _ = date_pattern(pattern)
    if zone and "Z" in pattern:
        raise CalcError(f"str2dt() reads the offset from the text (Z), so it takes no zone: drop [{zone}]")
    text = pl.col(column).cast(pl.String, strict=False)
    parsed = text.str.to_datetime(fmt, strict=False, time_unit="us")
    if "Z" not in pattern:
        local = zone or when.UTC
        parsed = pl.coalesce(
            parsed.dt.replace_time_zone(local, ambiguous="earliest", non_existent="null"),
            # Skipped by the clocks: an hour later is the same instant.
            (parsed + pl.duration(hours=1)).dt.replace_time_zone(local, ambiguous="earliest", non_existent="null"),
        )
    # Polars runs this in a thread of its own: the clock is read here.
    at = when.now()
    relative = text.map_batches(lambda cells: _relative_cells(cells, zone or when.UTC, at), return_dtype=_UTC)
    return pl.coalesce(parsed.dt.convert_time_zone(when.UTC), relative)


def _relative_cells(cells: pl.Series, zone: str, at) -> pl.Series:
    """Each cell that is a relative value, as its instant; null elsewhere.
    Most columns hold none, so one vectorised look comes first."""
    found = cells.str.contains(when.RELATIVE_PATTERN).fill_null(False)
    if not found.any():
        return pl.Series(cells.name, [None] * len(cells), dtype=_UTC)
    resolved = {v: when.resolve(v, zone, at) for v in cells.filter(found).unique().to_list()}
    return pl.Series(cells.name, [resolved.get(v) for v in cells.to_list()], dtype=_UTC)


def to_number_expr(expr: pl.Expr) -> pl.Expr:
    """`to_number(x)`: text read as a number — spaces trimmed, an empty cell
    missing. A value that isn't a number becomes null here; a dataset mapping
    checks for those first and says which (`column_map.apply`)."""
    text = expr.cast(pl.String).str.strip_chars()
    return pl.when(text == "").then(None).otherwise(text).cast(pl.Float64, strict=False)


# What `to_bool()` reads as yes and as no, after trimming and lower-casing:
# how databases, spreadsheets and people write it. Anything else is missing.
_TRUE = ("true", "t", "yes", "y", "1")
_FALSE = ("false", "f", "no", "n", "0")


def to_bool_expr(expr: pl.Expr) -> pl.Expr:
    """`to_bool(x)`: text read as yes / no — `true`, `yes`, `1` and the like
    one way, `false`, `no`, `0` the other; an empty cell or anything else
    missing."""
    text = expr.cast(pl.String).str.strip_chars().str.to_lowercase()
    return (pl.when(text.is_in(_TRUE)).then(pl.lit(True))
            .when(text.is_in(_FALSE)).then(pl.lit(False))
            .otherwise(pl.lit(None, dtype=pl.Boolean)))


# What `to_list()` strips: brackets or braces around the whole value (a JSON
# array `[…]`, a Postgres one `{…}`, a tuple `(…)`), and around each item the
# spaces and quotes that wrap it. So one call reads every common way a list is
# written into a text column, and the plain `a, b, c` too.
_LIST_OPEN, _LIST_CLOSE = "[{(", "]})"
_ITEM_WRAP = " \t\r\n\"'"


def to_list_expr(column: str, separator: str = ",") -> pl.Expr:
    """`to_list(x)`: text read as a list of text — `["a", "b"]`, `[a, b]`,
    `{a,b}` and `a, b` all give `a`, `b`. Split on `separator` (a comma unless
    given), each item trimmed of spaces and quotes, empty ones dropped; an
    empty or missing cell is an empty list, like `[]` — a row that lists
    nothing, which "doesn't contain" keeps. An item can't hold the separator
    itself — this reads lists, not quoted CSV.

    Best applied in a dataset's column mapping: the list is then built once,
    stored as a list column, and filters test membership on it without
    re-reading any text (`filters.predicates`)."""
    # A missing cell splits like an empty one: one empty item, then none.
    text = pl.col(column).cast(pl.String, strict=False).fill_null("").str.strip_chars()
    inner = text.str.strip_chars_start(_LIST_OPEN).str.strip_chars_end(_LIST_CLOSE)
    return (
        inner.str.split(separator)
        .list.eval(pl.element().str.strip_chars(_ITEM_WRAP))
        .list.eval(pl.element().filter(pl.element() != ""))
    )


def date_pattern(pattern: str) -> tuple[str, bool]:
    """A pattern as people write it (`YYYY-MM-DD HH:mm`) -> the strptime format
    Polars takes, and whether it carries a time (so parses to a Datetime). Shared
    with dataset column mappings, so a date reads the same way in both."""
    if not _PATTERN_CODE_RE.search(pattern):
        raise CalcError(f"date pattern {pattern!r} has no YYYY/YY/MM/DD/HH/mm/ss/Z token")
    fmt = _PATTERN_CODE_RE.sub(lambda m: _PATTERN_CODES[m.group()], pattern)
    return fmt, any(code in pattern for code in _TIME_CODES)


def formula_names(text: str) -> set[str]:
    """The bare identifiers a formula references, without building an expr."""
    _, names = compile_formula(text, pl.col)
    return names


# --- Calc model ------------------------------------------------------------


@dataclass(frozen=True)
class Calc:
    key: str
    name: str            # display label; falls back to the key
    description: str
    format: str          # `<prefix><0,.pattern><suffix>` token, or "" for default
    kind: str            # "aggregate" | "derived" | "column" (see `_classify`)
    agg: str | None      # one of AGGS; None unless the kind is "aggregate"
    formula: str         # row expr (aggregate/column) or calc expr (derived)
    filters: tuple       # tuple[Filter, ...] — only meaningful for aggregate calcs

    @property
    def is_aggregate(self) -> bool:
        return self.kind == "aggregate"

    @property
    def is_column(self) -> bool:
        return self.kind == "column"


def _parse_calc(key: str, raw) -> Calc:
    if not isinstance(raw, dict):
        raise CalcError(f"calc {key!r}: must be a mapping")
    name = str(raw.get("name") or key)
    description = str(raw.get("description") or "")
    fmt = str(raw.get("format") or "")
    if format_error(fmt):
        raise CalcError(f"calc {key!r}: {format_error(fmt)}")

    if "agg" in raw:
        agg = raw["agg"]
        if agg not in AGGS:
            raise CalcError(
                f"calc {key!r}: agg must be one of {list(AGGS)}, got {agg!r}"
            )
        formula = str(raw.get("formula") or "")
        if agg != "count" and not formula.strip():
            raise CalcError(f"calc {key!r}: agg {agg!r} needs a `formula`")
        if formula.strip():
            compile_formula(formula, pl.col)  # syntax check
        filters = tuple(filters_mod.normalize(raw.get("filters")))
        return Calc(key, name, description, fmt, "aggregate", agg, formula, filters)

    if "formula" in raw:
        formula = str(raw["formula"]).strip()
        if not formula:
            raise CalcError(f"calc {key!r}: `formula` is empty")
        if raw.get("filters"):
            raise CalcError(
                f"calc {key!r}: a formula calc can't take `filters` — put them on "
                "the aggregate calcs it references"
            )
        compile_formula(formula, pl.col)  # syntax check
        return Calc(key, name, description, fmt, _UNCLASSIFIED, None, formula, ())

    raise CalcError(f"calc {key!r}: needs either `agg` or `formula`")


# A `str2dt()` call always yields a date, so a formula containing one is
# row-level no matter what its argument is named — checked by text since the name
# it references is a column, which `_classify` can't otherwise tell from a calc
# key.
_STR2DT_CALL_RE = re.compile(r"\bstr2dt\s*\(")


def _classify(calcs: dict[str, Calc]) -> dict[str, Calc]:
    """Decide whether each no-`agg` formula is **derived** (a value combining
    sibling calcs) or a **column** (a row-level expression over dataset
    columns) — the distinction the YAML no longer spells out.

    A formula is derived only when every name it references is another calc that
    itself produces a value. A name that isn't a calc key must be a dataset
    column, a `str2dt()` call is row-level by definition, and a reference to a
    column calc makes the formula row-level too — any of those make it a column.
    One pass in declaration order is enough because column calcs are attached in
    that order, so a chain can only build on an earlier link.

    A calc key therefore **shadows** a dataset column of the same name inside a
    no-`agg` formula — except in its *own* formula, where a self-reference can
    only mean the underlying column. That is what lets a column calc overlay a
    raw column to give it a display name and description.
    """
    out: dict[str, Calc] = {}
    columns: set[str] = set()
    for key, calc in calcs.items():
        if calc.kind != _UNCLASSIFIED:
            out[key] = calc
            continue
        names = formula_names(calc.formula)
        row_level = (
            not names
            or bool(_STR2DT_CALL_RE.search(calc.formula))
            # `n == key`: a calc cannot reference itself, so a self-reference is
            # the **dataset column** of that name. That's what makes an overlay
            # work — `status: {name: Order status, formula: status}` relabels the
            # raw column without renaming it.
            or any(n not in calcs or n == key or n in columns for n in names)
        )
        if row_level:
            columns.add(key)
        out[key] = replace(calc, kind="column" if row_level else "derived")
    return out


class CalcSet:
    """The calcs for a single dataset, keyed by name. Resolves a calc to
    Polars and to display strings; classifies and validates at construction.

    `filters` are the filters that narrow the rows of one chart, which its
    formulas' `filter_value()` reads: `seen_with` gives the set for that
    chart (`scan.scan_chart`)."""

    filters: tuple = ()

    def __init__(self, calcs: dict[str, Calc]):
        self.calcs = _classify(calcs)
        self._validate_refs()
        for key, calc in self.calcs.items():
            problem = column_name_error(key) if calc.is_column else ""
            if problem:
                raise CalcError(f"calc {problem}")

    @classmethod
    def from_defs(cls, defs: dict) -> "CalcSet":
        if not isinstance(defs, dict):
            raise CalcError("calcs for a dataset must be a mapping of key -> calc")
        return cls({key: _parse_calc(key, raw) for key, raw in defs.items()})

    def __contains__(self, key: str) -> bool:
        return key in self.calcs

    def seen_with(self, filters) -> "CalcSet":
        """This set for rows that `filters` narrow."""
        out = copy.copy(self)
        out.filters = tuple(filters)
        return out

    def row_expr(self, formula: str, lf: pl.LazyFrame, extra=()) -> pl.Expr:
        """A row-level `formula` over `lf`, its `filter_value()` reading this
        set's filters and `extra` (an aggregate's own). A date difference is
        seconds (`_in_seconds`)."""
        expr, _ = compile_formula(formula, pl.col, schema=lf.collect_schema(),
                                  filters=self.filters + tuple(extra))
        return _in_seconds(expr, lf)

    def get(self, key: str) -> Calc:
        if key not in self.calcs:
            raise CalcError(f"unknown calc {key!r}")
        return self.calcs[key]

    def _validate_refs(self) -> None:
        for m in self.calcs.values():
            if m.kind != "derived":
                continue  # aggregate/column formulas name columns, not calcs
            for ref in formula_names(m.formula):
                if ref not in self.calcs:
                    raise CalcError(
                        f"calc {m.key!r}: formula references unknown calc {ref!r}"
                    )
                if not self.calcs[ref].is_aggregate:
                    raise CalcError(
                        f"calc {m.key!r}: formula may only reference aggregate "
                        f"calcs, but {ref!r} is {self.calcs[ref].kind}"
                    )

    def attach(self, lf: pl.LazyFrame) -> pl.LazyFrame:
        """Materialize this dataset's **column calcs** onto a scan, so a calc key
        works anywhere a column name does — a chart's `x`, a filter, another
        calc's formula. Added one at a time in declaration order, so a later
        column calc can build on an earlier one; Polars' projection pushdown
        prunes the ones a given chart doesn't touch. A date difference is
        seconds, and `filter_value()` reads this set's `filters`."""
        lookups = self.lookups()
        if lookups:
            have = set(lf.collect_schema().names()) | set(self.calcs)
            for key, found in lookups.items():
                wrong_order = lookup_order_error(found, have)
                if wrong_order:
                    raise CalcError(f"calc {key!r}: {wrong_order}")
        for calc in self.calcs.values():
            if calc.is_column:
                lf = lf.with_columns(self.row_expr(calc.formula, lf).alias(calc.key))
        return lf

    def columns_of(self, key: str) -> set[str]:
        """The names a calc reads from the (attached) frame — dataset columns,
        or column calcs, which are columns there too: an aggregate's formula and
        filters, a derived calc's aggregates' in turn, a column calc's formula
        (its own key when it overlays a column of that name)."""
        calc = self.get(key)
        if calc.kind == "derived":
            return set().union(*(self.columns_of(ref) for ref in formula_names(calc.formula)))
        names = formula_names(calc.formula) if calc.formula.strip() else set()
        return names | {f.column for f in calc.filters}

    def dataset_columns(self, names: set[str]) -> set[str]:
        """`names` (dataset columns and column-calc keys) down to the dataset
        columns behind them — what a chart using them really reads from the
        upload."""
        out: set[str] = set()
        for name in names:
            calc = self.calcs.get(name)
            if calc is not None and calc.is_column:
                refs = formula_names(calc.formula)
                # An overlay names itself: that's the dataset column it relabels.
                out |= {name} if name in refs else set()
                out |= self.dataset_columns(refs - {name})
            else:
                out.add(name)
        return out

    def lookups(self) -> dict[str, Lookup]:
        """Column-calc key -> its `lookup()`, as written."""
        out = {}
        for key, calc in self.calcs.items():
            found = lookup_of(calc.formula) if calc.is_column else None
            if found:
                out[key] = found
        return out

    def column_keys(self) -> list[str]:
        """The column-calc keys, in declaration order — the extra names the
        editor's column dropdowns offer alongside the dataset's real columns."""
        return [k for k, c in self.calcs.items() if c.is_column]

    def _leaves(self, key: str) -> list[str]:
        """The aggregate calcs a key needs computed. An aggregate is its own
        single leaf; a derived calc resolves to the aggregates it references."""
        m = self.get(key)
        if m.is_column:
            raise CalcError(
                f"calc {key!r} is a column calc — a dimension, not a value. Use it "
                "as a chart's `x`/`column`, not its `calc`"
            )
        if m.is_aggregate:
            return [key]
        return sorted(formula_names(m.formula))

    def _agg_expr(self, m: Calc, lf: pl.LazyFrame, flag: str = "") -> pl.Expr:
        """The polars reduction for one aggregate calc over `lf`. `flag`: the
        column that says which rows its `filters` keep — the reduction reads
        those alone, so a group with none of them is still a group (a count of
        0)."""
        if m.agg == "count" and not m.formula.strip():
            rows = pl.col(flag).fill_null(False).sum() if flag else pl.len()
            return rows.cast(pl.Float64)
        base = self.row_expr(m.formula, lf, m.filters)
        if flag:
            base = base.filter(pl.col(flag).fill_null(False))
        reductions = {
            "count": base.count(),
            "sum": base.sum(),
            "dcount": base.drop_nulls().n_unique(),
            "min": base.min(),
            "max": base.max(),
            "avg": base.mean(),
        }
        return reductions[m.agg].cast(pl.Float64)

    def _value_expr(self, key: str) -> pl.Expr:
        """The expression over leaf columns yielding the calc's value."""
        m = self.get(key)
        if m.is_aggregate:
            return pl.col(key)
        expr, _ = compile_formula(m.formula, pl.col)
        return expr

    def aggregate(self, lf: pl.LazyFrame, dims: list[str], key: str) -> pl.DataFrame:
        """Group `lf` by `dims` and compute calc `key` as a `__value__`
        column (beside its aggregates, each named after itself). `dims=[]`
        reduces over the whole frame (one row). See `aggregate_many`."""
        frame = self.aggregate_many(lf, dims, [key])
        return frame.with_columns(pl.col(key).alias(VALUE))

    def aggregate_many(self, lf: pl.LazyFrame, dims: list[str], keys: list[str]) -> pl.DataFrame:
        """Group `lf` by `dims` once and compute each calc of `keys` as a
        column of its name. `dims=[]` reduces over the whole frame (one row).

        **One `group_by`**, every aggregate in it, each reading only the rows
        its own `filters` keep (a flag column, made before any list is
        exploded, so a filter on a list column still reads the list). So the
        groups are those of the rows given — after the dashboard's and the
        chart's filters — and a group with no row a calc's filters keep is
        still there: its `count` / `dcount` / `sum` is 0, its `min` / `max` /
        `avg` null. One pass, no join: a null key is one group, never a row
        per aggregate. Non-finite results — divide-by-zero — become null, so
        an undefined ratio stays undefined."""
        schema = lf.collect_schema()
        leaves = sorted({leaf for key in keys for leaf in self._leaves(key)})
        flags = {}
        for leaf in leaves:
            preds = filters_mod.predicates(self.get(leaf).filters, schema) if self.get(leaf).filters else []
            if preds:
                flags[leaf] = f"__keeps_{leaf}__"
                lf = lf.with_columns(pl.all_horizontal(preds).alias(flags[leaf]))
        # A list grouped by is grouped item by item: a row counts under each
        # item of its list, and an empty list under the group of no value.
        for column in [d for d in dims if isinstance(schema.get(d), pl.List)]:
            lf = lf.explode(column)
        aggs = [self._agg_expr(self.get(leaf), lf, flags.get(leaf, "")).alias(leaf) for leaf in leaves]
        grouped = lf.group_by(dims).agg(aggs) if dims else lf.select(aggs)
        values = []
        for key in keys:
            value = self._value_expr(key)
            values.append(pl.when(value.is_infinite() | value.is_nan()).then(None).otherwise(value).alias(key))
        return grouped.with_columns(values).collect()

    def scalar(self, lf: pl.LazyFrame, key: str):
        """The calc over the whole (ungrouped) frame — a single Python value,
        or None when empty/undefined. Used for the pie's grand-total centre."""
        frame = self.aggregate(lf, [], key)
        if frame.height == 0:
            return None
        return frame[VALUE][0]

    # --- display ------------------------------------------------------------
    def label(self, key: str) -> str:
        return self.get(key).name

    def column_label(self, name: str) -> str:
        """Display name for something used as a **column**: a calc's `name` when
        the key is one, otherwise the name unchanged.

        This is how a column calc relabels a raw column without renaming it —

            order_day: {name: Order date, formula: str2dt(day, YYYY-MM-DD)}

        The key stays what the YAML refers to (`columns: [order_day]`, a filter,
        another formula); only what a viewer reads changes. Takes any string,
        including a plain dataset column that has no calc at all, so callers
        don't have to check first.
        """
        calc = self.calcs.get(name)
        return calc.name if calc is not None else name

    def describe_column(self, name: str) -> str:
        """A column's `description`, or "" — same lookup rules as
        `column_label`."""
        calc = self.calcs.get(name)
        return calc.description if calc is not None else ""

    def fmt(self, key: str, value) -> str:
        return format_value(value, self.get(key).format)


def column_text(columns: dict | None, calcs: "CalcSet | None", key: str) -> tuple[str, str]:
    """What a viewer reads for column `key`: `(name, description)`.

    `columns` is the map a dashboard gives each chart (`Dashboard._column_texts`:
    the dataset's `name:` / `description:`, a dictionary level's, and the
    column calcs over them). A chart outside a dashboard has none: then a
    column calc's `name` and `description`, else the key itself."""
    if columns is not None:
        return columns.get(key) or (key, "")
    if calcs is None:
        return key, ""
    return calcs.column_label(key), calcs.describe_column(key)


def _in_seconds(expr: pl.Expr, lf: pl.LazyFrame) -> pl.Expr:
    """A date difference (`closed_at - opened_at`) is a Polars Duration; as a
    calc's value it is float seconds, so every chart gets a number and a
    `<s>` format reads it. Cast as it is, a Duration would be microseconds."""
    if lf.select(expr.alias("_")).collect_schema()["_"] == pl.Duration:
        return expr.dt.total_microseconds() / 1_000_000
    return expr


def parse_block(raw) -> dict[str, CalcSet]:
    """Parse the top-level `calcs:` block (dataset -> {key -> calc}) into a
    CalcSet per dataset. Absent block -> empty mapping."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise CalcError("`calcs` must be a mapping of dataset name -> calcs")
    return {str(ds): CalcSet.from_defs(defs) for ds, defs in raw.items()}


def single(calc=None) -> tuple[CalcSet, str]:
    """A one-calc set for standalone chart use (no dashboard). `calc` is an
    inline definition dict, or None for a plain row count. Returns the set plus
    the synthetic key charts pass as `calc`."""
    if calc is None:
        calc = {"agg": "count"}
    return CalcSet({"_": _parse_calc("_", calc)}), "_"


# --- Formatting ---------------------------------------------------------------
#
# A format token is `<text><number pattern>[<unit>]<text>`. The number pattern
# is the first run of `0 , .`: the digits after `.` are the decimals, a `,`
# before the `.` turns on thousands. The text before and after is shown as
# written. No auto-scaling of percentages: `%` is plain text, so a 0.25 ratio
# shown as 25% multiplies in the formula.
#
# A **scale** — `<unit>` straight after the pattern, or after one space — names
# the unit of the value, and the number moves up to the biggest unit that fits
# (`0.0<k>`: 23400 -> `23.4k`). A space before `<` puts one between the number
# and its unit (`0.0 <B>` -> `1.2 MB`). The value is cut to the decimals, never
# rounded, and trailing zeros are dropped. For a duration (`<s>`) each decimal
# is one more part instead: `0<s>` -> `1h`, `0.0<s>` -> `1h 2m`.

_PATTERN_RE = re.compile(r"[0,.]+")
_SCALE_RE = re.compile(r"( ?)<(\w+)>")
_ANY_SCALE_RE = re.compile(r"<\w+>")

# Each scale: the value's unit -> its steps, smallest first, each the size of a
# unit in the value's unit and its label. The value's unit is the smallest shown.
SCALES = {
    "k": ((1, ""), (1e3, "k"), (1e6, "m"), (1e9, "b"), (1e12, "t")),
    "s": ((1, "s"), (60, "m"), (3600, "h"), (86400, "d")),
    "B": ((1, "B"), (1024, "KB"), (1024**2, "MB"), (1024**3, "GB"), (1024**4, "TB")),
    "m": ((1, "m"), (1e3, "km")),
    "ft": ((1, "ft"), (5280, "mi")),
}
# The scales shown in parts (`1h 2m`) rather than one unit with decimals.
_PARTS = {"s"}


def format_error(token: str) -> str:
    """Why a format token can't be used, or "" when it can: a unit the scales
    don't know (`<sec>`), or a unit with no number pattern before it."""
    match = _PATTERN_RE.search(token)
    scale = _SCALE_RE.match(token, match.end()) if match else None
    if scale and scale.group(2) not in SCALES:
        known = " ".join(f"<{name}>" for name in SCALES)
        return f"format {token!r}: unknown unit <{scale.group(2)}> (use one of {known})"
    if not match and _ANY_SCALE_RE.search(token):
        return f"format {token!r}: a unit needs a number pattern before it, as in 0.0<k>"
    return ""


def format_value(value, token: str = "") -> str:
    """Render a calc value. Empty/None -> "" (empty results are dropped)."""
    if value is None:
        return ""
    number = float(value)
    if not token:
        return _default_format(number)
    match = _PATTERN_RE.search(token)
    if not match:  # no digits in the token — treat the whole thing as literal-only
        return token
    prefix, pattern, suffix = token[: match.start()], match.group(), token[match.end() :]
    integer, _, frac = pattern.partition(".")
    decimals = len(frac)
    grouping = "," in integer
    scale = _SCALE_RE.match(suffix)
    if scale and scale.group(2) in SCALES:
        space, unit = scale.groups()
        suffix = suffix[scale.end() :]
        if unit in _PARTS:
            body = _parts(number, SCALES[unit], decimals + 1, grouping, space)
        else:
            body = _scaled(number, SCALES[unit], decimals, grouping, space)
    else:
        body = f"{number:,.{decimals}f}" if grouping else f"{number:.{decimals}f}"
    return f"{prefix}{body}{suffix}"


def _scaled(number: float, steps, decimals: int, grouping: bool, space: str) -> str:
    """One unit: the biggest step that fits, the value cut to `decimals`
    (`23400 -> 23.4k`, `1971 -> 1.9k`, `2000 -> 2k`)."""
    size, label = _step(abs(number), steps)
    body = _truncated(number / size, decimals, grouping)
    return f"{body}{space}{label}" if label else body


def _parts(number: float, steps, count: int, grouping: bool, space: str) -> str:
    """Up to `count` parts: the biggest step that fits and the steps under it
    (`3725 -> 1h 2m`). A zero part is dropped; the last one shown is cut."""
    left = abs(number)
    size, _ = _step(left, steps)
    below = [step for step in reversed(steps) if step[0] <= size][:count]
    shown = []
    for size, label in below:
        whole = int(left // size)
        left -= whole * size
        if whole or not shown:
            shown.append((whole, label))
    sign = "-" if number < 0 and any(whole for whole, _ in shown) else ""
    return sign + " ".join(
        f"{whole:,}{space}{label}" if grouping else f"{whole}{space}{label}"
        for whole, label in shown
    )


def _step(magnitude: float, steps):
    """The biggest step not bigger than `magnitude`; the smallest under it."""
    fits = [step for step in steps if magnitude >= step[0]]
    return fits[-1] if fits else steps[0]


def _truncated(value: float, decimals: int, grouping: bool) -> str:
    """Truncate (toward zero, not round) to at most `decimals` places and drop
    trailing zeros. Decimal(str(...)) avoids binary-float artifacts like
    2.3*10 = 22.999… so 2300 doesn't truncate to 2.2k."""
    quantum = Decimal(1).scaleb(-decimals) if decimals else Decimal(1)
    fixed = Decimal(str(value)).quantize(quantum, rounding=ROUND_DOWN)
    body = f"{fixed:,.{decimals}f}" if grouping else f"{fixed:.{decimals}f}"
    return body.rstrip("0").rstrip(".") if "." in body else body


# Significant digits of the tooltip's exact value (`exact_value`).
EXACT_DIGITS = 12


def exact_value(value) -> str:
    """The calc value for the exact-value line in tooltips: no format token,
    but thousands-separated, because the whole point of showing it is that
    someone is reading the digits. Rounded to 12 significant digits — past
    what data holds, but a float's noise goes (`1,742.3`, not
    `1,742.3000000000002`). Whole numbers render as integers (`1,234,567`);
    others keep their digits (`82.8828828829`). Empty/None -> ""."""
    if value is None:
        return ""
    number = float(f"{float(value):.{EXACT_DIGITS}g}")
    return f"{int(number):,}" if number.is_integer() else f"{number:,}"


def _default_format(number: float) -> str:
    """No token given: thousands-separated, whole numbers without decimals, else
    up to two trimmed decimals (`1200 -> 1,200`, `1234.5 -> 1,234.5`)."""
    if number.is_integer():
        return f"{int(number):,}"
    return f"{number:,.2f}".rstrip("0").rstrip(".")
