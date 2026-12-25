import polars as pl
import pytest

from fireflyer import calcs as M


# --- format_value -------------------------------------------------------------


@pytest.mark.parametrize(
    "value, token, expected",
    [
        (1234.0, "", "1,234"),          # default: thousands, whole number
        (1234.5, "", "1,234.5"),        # default: trimmed decimals
        (None, "", ""),                 # empty result -> blank
        (1234.4, "0", "1234"),          # integer, no grouping (no comma in pattern)
        (1234.5, "0.00", "1234.50"),    # 2 decimals, no grouping
        (1234.5, "0,0.00", "1,234.50"), # grouping + 2 decimals
        (1234.5, "0.00$", "1234.50$"),  # suffix
        (1234.4, "$0,0", "$1,234"),     # prefix + grouping
        (0.25, "0.0%", "0.2%"),         # `%` is a literal suffix — no auto-scaling
        (25.0, "0.0%", "25.0%"),        # scaling is done in the formula, not here
        (23400, "0<k> $", "23k $"),     # `<k>` shortens + literal suffix
        (23400, "0.0<k> $", "23.4k $"), # the pattern's decimals are the max shown
        (23400, "$0.0<k>", "$23.4k"),   # prefix + scale
        (1500000, "0.0<k>", "1.5m"),    # millions
        (276, "0<k> $", "276 $"),       # under 1000 stays plain
        (1971, "0.0<k>", "1.9k"),       # cut (not rounded) to 1 decimal
        (2000, "0.0<k>", "2k"),         # trailing .0 dropped
        (2000, "0<k>", "2k"),           # 0 decimals, whole
        (2300, "0.0<k>", "2.3k"),       # no binary-float cut artifact
        (1999, "0.0<k>", "1.9k"),       # cut, not rounding up
        (276, "0.0<k> $", "276 $"),     # trailing .0 dropped under 1000 too
        (1.5e15, "0,0<k>", "1,500t"),   # `,` groups past the biggest unit
        (23400, "0.0 <k>", "23.4 k"),   # a space before `<` is a space before the unit
        (999, "0.0 <k>", "999"),        # ... and no unit, no trailing space
        (-23400, "0.0<k>", "-23.4k"),
        (9, "0<k>am", "9am"),           # text straight after a unit
        (23400, "0a", "23400a"),        # `a` is plain text now
        (9, "0am", "9am"),
        (1234.5, "0 (m)", "1234 (m)"),  # `(…)` is plain text
        (1234.5, "n/a", "n/a"),         # no pattern: the token itself
        (512, "0.0 <B>", "512 B"),      # bytes: 1024 a step
        (1300000, "0.0 <B>", "1.2 MB"),
        (1024**4 * 4096, "0,0 <B>", "4,096 TB"),
        (850, "0.0 <m>", "850 m"),      # metres
        (12400, "0.0 <m>", "12.4 km"),
        (900, "0.0 <ft>", "900 ft"),    # feet: 5280 a mile
        (12000, "0.0 <ft>", "2.2 mi"),
    ],
)
def test_format_value(value, token, expected):
    assert M.format_value(value, token) == expected


# A duration (`<s>`): each decimal is one more part. A zero part is dropped,
# the last part shown is cut.
@pytest.mark.parametrize(
    "seconds, one, two, three, four",
    [
        (0, "0s", "0s", "0s", "0s"),
        (0.4, "0s", "0s", "0s", "0s"),
        (45, "45s", "45s", "45s", "45s"),
        (90, "1m", "1m 30s", "1m 30s", "1m 30s"),
        (3605, "1h", "1h", "1h 5s", "1h 5s"),
        (3725, "1h", "1h 2m", "1h 2m 5s", "1h 2m 5s"),
        (7199, "1h", "1h 59m", "1h 59m 59s", "1h 59m 59s"),
        (93784, "1d", "1d 2h", "1d 2h 3m", "1d 2h 3m 4s"),
        (1000000, "11d", "11d 13h", "11d 13h 46m", "11d 13h 46m 40s"),
        (-3725, "-1h", "-1h 2m", "-1h 2m 5s", "-1h 2m 5s"),
        (-0.4, "0s", "0s", "0s", "0s"),
    ],
)
def test_format_duration(seconds, one, two, three, four):
    shown = [M.format_value(seconds, t) for t in ("0<s>", "0.0<s>", "0.00<s>", "0.000<s>")]
    assert shown == [one, two, three, four]


@pytest.mark.parametrize(
    "value, token, expected",
    [
        (100000000, "0,0.0<s>", "1,157d 9h"),
        (3725, "0.0 <s>", "1 h 2 m"),
        (3725, "~0.0<s> avg", "~1h 2m avg"),
    ],
)
def test_format_duration_text(value, token, expected):
    assert M.format_value(value, token) == expected


@pytest.mark.parametrize(
    "token, error",
    [
        ("0<sec>", "unknown unit <sec>"),
        ("0 <x>", "unknown unit <x>"),
        ("<s>", "a unit needs a number pattern"),
    ],
)
def test_format_error(token, error):
    assert error in M.format_error(token)
    with pytest.raises(M.CalcError, match=error):
        M.CalcSet.from_defs({"c": {"agg": "count", "format": token}})


@pytest.mark.parametrize("token", ["", "0", "0.0<k>", "0 (m)", "0am", "n/a", "0 <k> (est.)"])
def test_format_ok(token):
    assert M.format_error(token) == ""


def test_date_difference_is_seconds():
    """A date difference is a Duration; as a calc's value it is seconds, not
    the microseconds a plain cast gives."""
    import datetime as dt

    opened = dt.datetime(2026, 1, 1, 10)
    lf = pl.LazyFrame({
        "opened_at": [opened, opened],
        "closed_at": [opened + dt.timedelta(seconds=3725), opened + dt.timedelta(seconds=3726)],
    })
    calcs = M.CalcSet.from_defs({
        "avg_close": {"agg": "avg", "formula": "closed_at - opened_at", "format": "0.0<s>"},
        "max_close": {"agg": "max", "formula": "closed_at - opened_at"},
    })
    row = calcs.aggregate_many(lf, [], ["avg_close", "max_close"]).row(0, named=True)
    assert row == {"avg_close": 3725.5, "max_close": 3726.0}
    assert calcs.fmt("avg_close", row["avg_close"]) == "1h 2m"


# --- expression parser --------------------------------------------------------


@pytest.mark.parametrize(
    "value, expected",
    [
        (333.0, "333"),                          # whole -> integer, no ".0"
        (5400.0, "5,400"),                       # grouped: someone reads these digits
        (1234567.0, "1,234,567"),
        (276 / 333 * 100, "82.8828828829"),      # 12 significant digits
        (1742.3000000000002, "1,742.3"),         # a float's noise goes
        (0.1 + 0.2, "0.3"),
        (1234.5678, "1,234.5678"),               # grouped *and* unrounded
        (None, ""),
        (0.0, "0"),
    ],
)
def test_exact_value(value, expected):
    assert M.exact_value(value) == expected


def test_compile_formula_names():
    _, names = M.compile_formula("a + b * 2 - (c / a)", pl.col)
    assert names == {"a", "b", "c"}


@pytest.mark.parametrize("bad", ["", "a +", "a + * b", "(a", "a )", "a @ b"])
def test_compile_formula_rejects_bad(bad):
    with pytest.raises(M.CalcError):
        M.compile_formula(bad, pl.col)


# --- CalcSet aggregation ---------------------------------------------------


@pytest.fixture
def lf():
    return pl.scan_parquet("tests/data/orders.parquet")


def test_aggregate_sum_by_group(lf):
    ms = M.CalcSet.from_defs({"revenue": {"agg": "sum", "formula": "amount"}})
    out = ms.aggregate(lf, ["status"], "revenue").sort("status")
    assert out["status"].to_list() == ["cancelled", "paid", "pending"]
    assert out[M.VALUE].to_list() == [30.0, 276.0, 27.0]


def test_aggregate_row_level_calculation(lf):
    """A row-level formula (`amount * 2`) is computed before the reduction."""
    ms = M.CalcSet.from_defs({"m": {"agg": "sum", "formula": "amount * 2"}})
    assert ms.scalar(lf, "m") == 666.0


def test_derived_ratio_per_group(lf):
    ms = M.CalcSet.from_defs({
        "revenue": {"agg": "sum", "formula": "amount"},
        "n": {"agg": "count"},
        "aov": {"formula": "revenue / n"},
    })
    out = ms.aggregate(lf, ["status"], "aov").sort("status")
    # cancelled: 30/1, paid: 276/4, pending: 27/2
    assert out[M.VALUE].to_list() == [30.0, 69.0, 13.5]


def test_conditional_aggregation_via_filters(lf):
    """A calc's own `filters` narrow the rows it sees — count of paid only."""
    ms = M.CalcSet.from_defs({
        "paid": {
            "agg": "count",
            "filters": [{"column": "status", "op": "in", "values": ["paid"]}],
        },
    })
    assert ms.scalar(lf, "paid") == 4.0


def test_divide_by_zero_is_null(lf):
    ms = M.CalcSet.from_defs({
        "z": {"agg": "sum", "formula": "amount", "filters": [
            {"column": "status", "op": "in", "values": ["nonexistent"]}]},
        "n": {"agg": "count"},
        "ratio": {"formula": "n / z"},   # z is 0/absent -> undefined
    })
    assert ms.scalar(lf, "ratio") is None


def test_scalar_dcount_is_distinct_over_all(lf):
    ms = M.CalcSet.from_defs({"d": {"agg": "dcount", "formula": "day"}})
    assert ms.scalar(lf, "d") == 4.0


# --- validation ---------------------------------------------------------------


def test_rejects_unknown_agg():
    with pytest.raises(M.CalcError, match="agg"):
        M.CalcSet.from_defs({"m": {"agg": "median", "formula": "amount"}})


def test_rejects_non_count_agg_without_formula():
    with pytest.raises(M.CalcError, match="formula"):
        M.CalcSet.from_defs({"m": {"agg": "sum"}})


def test_rejects_calc_with_neither_agg_nor_formula():
    with pytest.raises(M.CalcError, match="agg.*formula|formula"):
        M.CalcSet.from_defs({"m": {"name": "x"}})


def test_name_that_is_not_a_calc_reads_as_a_column():
    """Without a `kind:` marker a typo'd calc reference is indistinguishable from
    a dataset column, so it becomes a column calc and fails at read time (when
    the schema is known) rather than at parse time."""
    cs = M.CalcSet.from_defs({"m": {"formula": "ghost / 2"}})
    assert cs.get("m").is_column


def test_rejects_derived_of_derived():
    with pytest.raises(M.CalcError, match="derived"):
        M.CalcSet.from_defs({
            "a": {"agg": "count"},
            "b": {"formula": "a * 2"},
            "c": {"formula": "b + 1"},   # references a derived calc
        })


def test_rejects_filters_on_derived():
    with pytest.raises(M.CalcError, match="filters"):
        M.CalcSet.from_defs({
            "a": {"agg": "count"},
            "b": {"formula": "a * 2", "filters": [
                {"column": "status", "op": "in", "values": ["paid"]}]},
        })


def test_parse_block_keyed_by_dataset():
    block = M.parse_block({"orders": {"n": {"agg": "count"}}})
    assert "orders" in block
    assert "n" in block["orders"]


def test_parse_block_rejects_non_mapping():
    with pytest.raises(M.CalcError):
        M.parse_block([1, 2, 3])


# --- str2dt() -------------------------------------------------------------------


@pytest.mark.parametrize(
    "pattern, raw, expected",
    [
        ("YYYYMMDD", "20240115", "2024-01-15 00:00:00+00:00"),
        ("YYYY-MM-DD", "2024-01-15", "2024-01-15 00:00:00+00:00"),
        ("DD/MM/YYYY", "15/01/2024", "2024-01-15 00:00:00+00:00"),
        ("YY-MM-DD", "24-01-15", "2024-01-15 00:00:00+00:00"),
    ],
)
def test_str2dt_parses_pattern(pattern, raw, expected):
    df = pl.DataFrame({"d": [raw]})
    expr, _ = M.compile_formula(f"str2dt(d, {pattern})", pl.col)
    assert str(df.select(expr.alias("out"))["out"][0]) == expected


def test_str2dt_on_integer_column():
    """A `YYYYMMDD` column stored as an integer parses too (cast to text first)."""
    df = pl.DataFrame({"d": [20240115]})
    expr, _ = M.compile_formula("str2dt(d, YYYYMMDD)", pl.col)
    assert str(df.select(expr.alias("out"))["out"][0]) == "2024-01-15 00:00:00+00:00"


def test_str2dt_yields_an_instant_in_utc():
    """One type: a date and a time, in UTC — a date alone is 00:00."""
    df = pl.DataFrame({"t": ["2024-01-15 10:30:05"]})
    expr, _ = M.compile_formula("str2dt(t, YYYY-MM-DD HH:mm:ss)", pl.col)
    out = df.select(expr.alias("out"))["out"]
    assert out.dtype == pl.Datetime("us", "UTC")
    assert str(out[0]) == "2024-01-15 10:30:05+00:00"


def test_str2dt_takes_the_zone_of_the_text():
    """Text with no offset is UTC unless the pattern names its zone, in
    brackets (RFC 9557). A time the clocks skip moves on by the gap; one
    they pass twice takes the earlier."""
    df = pl.DataFrame({"t": ["2026-12-10 09:00", "2027-03-28 03:30", "2026-10-25 03:30"]})
    expr, _ = M.compile_formula("str2dt(t, YYYY-MM-DD HH:mm[Europe/Kyiv])", pl.col)
    out = df.select(expr.alias("out"))["out"].to_list()
    assert [str(v) for v in out] == [
        "2026-12-10 07:00:00+00:00", "2027-03-28 01:30:00+00:00", "2026-10-25 00:30:00+00:00",
    ]
    with pytest.raises(M.CalcError, match="takes no zone"):
        M.compile_formula("str2dt(t, YYYY-MM-DD HH:mmZ[Europe/Kyiv])", pl.col)
    # The third argument of 0.38.0's first form: the message gives the new one.
    with pytest.raises(M.CalcError, match=r"in brackets after the pattern: YYYY-MM-DD HH:mm\[Europe/Kyiv\]"):
        M.compile_formula("str2dt(t, YYYY-MM-DD HH:mm, Europe/Kyiv)", pl.col)
    with pytest.raises(M.CalcError, match="not a time zone"):
        M.compile_formula("str2dt(t, YYYY-MM-DD[Mars/Base])", pl.col)


def test_str2dt_reads_a_relative_cell():
    """Inline data that stays recent: `day-3d` is read on every render, in the
    zone of the call."""
    import datetime

    from fireflyer import when

    df = pl.DataFrame({"d": ["day-3d", "2026-06-01", "now-2h", "nope"]})
    with when.viewing("UTC", datetime.datetime(2026, 6, 17, 9, 30, tzinfo=datetime.timezone.utc)):
        expr, _ = M.compile_formula("str2dt(d, YYYY-MM-DD[Europe/Kyiv])", pl.col)
        out = df.select(expr.alias("out"))["out"].to_list()
    assert [str(v) if v else v for v in out] == [
        "2026-06-13 21:00:00+00:00", "2026-05-31 21:00:00+00:00", "2026-06-17 07:30:00+00:00", None,
    ]


def test_str2dt_parses_a_utc_offset():
    """`Z` reads the offset (with or without the colon) and the result is
    normalized to UTC — 17:14:03+03:00 is 14:14:03Z."""
    df = pl.DataFrame({"t": ["2024-06-26 17:14:03+03:00", "2024-06-26 17:14:03+0300"]})
    expr, _ = M.compile_formula("str2dt(t, YYYY-MM-DD HH:mm:ssZ)", pl.col)
    out = df.select(expr.alias("out"))["out"]
    assert out.dtype == pl.Datetime(time_unit="us", time_zone="UTC")
    assert [str(v) for v in out.to_list()] == [
        "2024-06-26 14:14:03+00:00", "2024-06-26 14:14:03+00:00",
    ]


def test_str2dt_tolerates_optional_fractional_seconds():
    """`ss` maps to `%S%.f`, so one pattern covers both plain and fractional
    seconds — an export detail people rarely know about, and which otherwise
    silently nulls every row."""
    df = pl.DataFrame({"t": [
        "2024-06-26 17:14:03+03:00",
        "2024-06-26 17:14:03.123+03:00",
        "2024-06-26 17:14:03.123456+03:00",
    ]})
    expr, _ = M.compile_formula("str2dt(t, YYYY-MM-DD HH:mm:ssZ)", pl.col)
    assert df.select(expr.alias("out"))["out"].null_count() == 0

    # And with no offset in the pattern at all.
    plain = pl.DataFrame({"t": ["2024-06-26 17:14:03", "2024-06-26 17:14:03.5"]})
    expr2, _ = M.compile_formula("str2dt(t, YYYY-MM-DD HH:mm:ss)", pl.col)
    assert plain.select(expr2.alias("out"))["out"].null_count() == 0


def test_str2dt_accepts_a_bare_zulu_offset():
    """`Z` maps to `%#z`, which takes `+03:00`, `+0300` and a bare `Z` alike."""
    df = pl.DataFrame({"t": ["2024-06-26 17:14:03Z", "2024-06-26 17:14:03+0300"]})
    expr, _ = M.compile_formula("str2dt(t, YYYY-MM-DD HH:mm:ssZ)", pl.col)
    out = df.select(expr.alias("out"))["out"]
    assert out.null_count() == 0
    assert str(out[0]) == "2024-06-26 17:14:03+00:00"   # Zulu is already UTC


def test_str2dt_offset_with_iso_t_separator():
    """Everything that isn't a token is a literal separator, so an ISO `T`
    just works."""
    df = pl.DataFrame({"t": ["2024-06-26T17:14:03+03:00"]})
    expr, _ = M.compile_formula("str2dt(t, YYYY-MM-DDTHH:mm:ssZ)", pl.col)
    assert str(df.select(expr.alias("out"))["out"][0]) == "2024-06-26 14:14:03+00:00"


def test_str2dt_offset_counts_as_a_time_token():
    """`Z` is in _TIME_CODES, so an offset pattern parses to a Datetime rather
    than being sent down the to_date path."""
    assert "Z" in M._TIME_CODES


def test_str2dt_unparseable_row_is_null():
    """One malformed value becomes null instead of failing the whole render."""
    df = pl.DataFrame({"d": ["20240115", "not a date"]})
    expr, _ = M.compile_formula("str2dt(d, YYYYMMDD)", pl.col)
    assert df.select(expr.alias("out"))["out"].to_list()[1] is None


def test_str2dt_reports_its_column():
    _, names = M.compile_formula("str2dt(day, YYYYMMDD)", pl.col)
    assert names == {"day"}


@pytest.mark.parametrize(
    "bad, message",
    [
        ("str2dt(d)", "second argument"),
        ("str2dt(d,)", "needs a pattern"),
        ("str2dt(d, nope)", "no YYYY"),
        ("str2dt(1, YYYYMMDD)", "column name"),
        ("str2dt(d, YYYYMMDD", "missing"),
        ("month(d)", "unknown function"),
    ],
)
def test_str2dt_rejects_bad_calls(bad, message):
    with pytest.raises(M.CalcError, match=message):
        M.compile_formula(bad, pl.col)


# --- column calcs -------------------------------------------------------------


def test_column_calc_attaches_to_scan(lf):
    """A no-`agg` formula over dataset columns is a **column calc**: it's
    materialized onto the scan, so it can be grouped by like a real column."""
    cs = M.CalcSet.from_defs({
        "order_day": {"formula": "str2dt(day, YYYY-MM-DD)"},
        "revenue": {"agg": "sum", "formula": "amount"},
    })
    assert cs.get("order_day").is_column
    out = cs.aggregate(cs.attach(lf), ["order_day"], "revenue").sort("order_day")
    assert out["order_day"].dtype == pl.Datetime("us", "UTC")
    assert [str(d)[:10] for d in out["order_day"].to_list()] == [
        "2026-06-01", "2026-06-02", "2026-06-03", "2026-06-04",
    ]


def test_formula_over_calcs_is_derived_not_a_column():
    """The same shape of definition reads as derived when every name it
    references is another calc that produces a value."""
    cs = M.CalcSet.from_defs({
        "revenue": {"agg": "sum", "formula": "amount"},
        "n": {"agg": "count"},
        "aov": {"formula": "revenue / n"},
    })
    assert cs.get("aov").kind == "derived"
    assert cs.column_keys() == []


def test_column_calc_can_build_on_an_earlier_one(lf):
    """Column calcs attach in declaration order, so a later one may use an
    earlier one's key — and referencing a column calc keeps it row-level."""
    cs = M.CalcSet.from_defs({
        "doubled": {"formula": "amount * 2"},
        "quadrupled": {"formula": "doubled * 2"},
        "total": {"agg": "sum", "formula": "quadrupled"},
    })
    assert cs.column_keys() == ["doubled", "quadrupled"]
    assert cs.scalar(cs.attach(lf), "total") == 333.0 * 4


def test_str2dt_call_is_row_level_even_when_its_column_shadows_a_calc():
    """A `str2dt()` call always yields a date, so the formula is a column calc
    however its argument is named."""
    cs = M.CalcSet.from_defs({
        "day": {"agg": "count"},
        "order_day": {"formula": "str2dt(day, YYYY-MM-DD)"},
    })
    assert cs.get("order_day").is_column


def test_column_keys_lists_only_column_calcs():
    cs = M.CalcSet.from_defs({
        "n": {"agg": "count"},
        "day": {"formula": "str2dt(day, YYYY-MM-DD)"},
    })
    assert cs.column_keys() == ["day"]


def test_column_calc_is_not_a_value(lf):
    """Aggregating a column calc is a mistake — it's a dimension."""
    cs = M.CalcSet.from_defs({"d": {"formula": "amount * 2"}})
    with pytest.raises(M.CalcError, match="dimension"):
        cs.scalar(cs.attach(lf), "d")


def test_rejects_filters_on_a_formula_calc():
    with pytest.raises(M.CalcError, match="filters"):
        M.CalcSet.from_defs({"d": {
            "formula": "amount",
            "filters": [{"column": "status", "op": "in", "values": ["paid"]}],
        }})


def test_rejects_empty_formula():
    with pytest.raises(M.CalcError, match="`formula` is empty"):
        M.CalcSet.from_defs({"d": {"formula": "   "}})


def test_every_chart_tooltip_uses_the_same_exact_value(csv_to_parquet):
    """One rule across the charts: a tooltip shows the unrounded,
    thousands-separated figure, never the abbreviated one it labels the chart
    with. Pinned together because the pie drifted from it."""
    import re

    import fireflyer as ff

    parquet = csv_to_parquet("cat,grp,v\na,x,1234567\nb,y,987654\n", "exact_all")
    yaml = f"""
name: Exact
calcs:
  {parquet}:
    revenue: {{name: Revenue, description: Booked, agg: sum, formula: v,
               format: '0.0<k> $'}}
charts:
  b: {{type: bar, dataset: {parquet}, title: Bar, x: cat, y: grp, calc: revenue}}
  p: {{type: pie, dataset: {parquet}, title: Pie, column: cat, calc: revenue}}
  n: {{type: number, dataset: {parquet}, title: KPI, calc: revenue}}
  h: {{type: heat, dataset: {parquet}, title: Heat, y: cat, x: grp, calc: revenue}}
layout:
  - ["@30", "b", "p", "n", "h"]
"""
    html = ff.Dashboard.from_yaml(yaml).to_html()
    grand = M.exact_value(1234567 + 987654)

    assert re.search(r'bar-tooltip-val">1,234,567<', html)
    assert re.search(r'pie-tooltip-val">1,234,567<', html)
    assert re.search(rf'pie-total-tip-value">{grand}<', html)
    assert re.search(rf'number-tip-value">{grand}<', html)
    assert re.search(r'heat-tip-val">1,234,567<', html)


# --- relabelling a column (overlay) -------------------------------------------


def test_a_column_calc_may_alias_its_own_column():
    """`status: {name: Order status, formula: status}` — the whole point of an
    overlay. A calc cannot reference itself, so the self-reference is the
    dataset column; without that rule the classifier read it as a *derived*
    calc referencing a derived calc and rejected the definition outright."""
    calcs = M.CalcSet.from_defs({
        "status": {"name": "Order status", "description": "Where it got to",
                   "formula": "status"},
    })
    calc = calcs.get("status")
    assert calc.is_column
    assert calcs.column_label("status") == "Order status"
    assert calcs.describe_column("status") == "Where it got to"


def test_an_overlay_reads_the_underlying_column():
    """The overlay computes from the raw column, so it can transform as well as
    relabel — and materializes under the same key."""
    calcs = M.CalcSet.from_defs({"amount": {"name": "Doubled", "formula": "amount * 2"}})
    frame = pl.LazyFrame({"amount": [1, 2, 3]})
    assert calcs.attach(frame).collect()["amount"].to_list() == [2, 4, 6]


def test_column_label_passes_through_a_plain_column():
    """Callers hand it any column name, calc or not."""
    calcs = M.CalcSet.from_defs({"x": {"name": "Ex", "formula": "x"}})
    assert calcs.column_label("nope") == "nope"
    assert calcs.describe_column("nope") == ""


def test_a_calc_key_still_shadows_a_column_for_other_formulas():
    """Only a calc's *own* formula treats the name as the raw column. Elsewhere
    a calc key still shadows a dataset column, which is what lets one column
    calc build on another."""
    calcs = M.CalcSet.from_defs({
        "amount": {"name": "Doubled", "formula": "amount * 2"},
        "quad": {"formula": "amount * 2"},          # refers to the calc above
    })
    frame = pl.LazyFrame({"amount": [1, 2, 3]})
    out = calcs.attach(frame).collect()
    assert out["amount"].to_list() == [2, 4, 6]
    assert out["quad"].to_list() == [4, 8, 12]      # 2x the *overlaid* amount
