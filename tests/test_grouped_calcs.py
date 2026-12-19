"""Calcs grouped: a group of the rows given stays a group for every calc,
a conditional count of none is 0, an undefined ratio stays null, and the
table and the number widget agree (`CalcSet.aggregate_many`)."""

import re

import polars as pl

import fireflyer as ff
from fireflyer import calcs as calcs_mod
from fireflyer import filters as filters_mod

_CALCS = {
    "total": {"agg": "dcount", "formula": "event_id"},
    "successful": {"agg": "dcount", "formula": "event_id",
                   "filters": [{"column": "status", "op": "in", "values": ["success"]}]},
    "failed": {"agg": "count", "filters": [{"column": "status", "op": "in", "values": ["failed"]}]},
    "success_pct": {"formula": "100 * successful / total"},
    "success_per_failure": {"formula": "successful / failed"},
}
_EVENTS = pl.DataFrame({"unit": ["A", "A", "B"], "event_id": ["e1", "e2", "e3"],
                        "status": ["success", "failed", "failed"]})


def _calcs() -> calcs_mod.CalcSet:
    return calcs_mod.parse_block({"events": _CALCS})["events"]


def _by_unit(frame: pl.DataFrame, key: str, values=None) -> dict:
    frame = frame if values is None else frame
    return dict(zip(frame["unit"].to_list(), frame[key].to_list()))


def _grouped(df: pl.DataFrame, *keys: str) -> pl.DataFrame:
    return _calcs().aggregate_many(df.lazy(), ["unit"], list(keys))


def test_a_group_with_no_matching_row_counts_zero():
    out = _grouped(_EVENTS, "total", "successful", "success_pct")
    assert _by_unit(out, "total") == {"A": 2, "B": 1}
    assert _by_unit(out, "successful") == {"A": 1, "B": 0}
    assert _by_unit(out, "success_pct") == {"A": 50, "B": 0}


def test_all_rows_unsuccessful():
    failed = _EVENTS.with_columns(pl.lit("failed").alias("status"))
    out = _grouped(failed, "successful", "success_pct")
    assert _by_unit(out, "successful") == {"A": 0, "B": 0}
    assert _by_unit(out, "success_pct") == {"A": 0, "B": 0}


def test_a_repeated_event_counts_once():
    repeated = pl.concat([_EVENTS, pl.DataFrame({"unit": ["A"], "event_id": ["e1"], "status": ["success"]})])
    out = _grouped(repeated, "total", "successful", "success_pct")
    assert _by_unit(out, "total") == {"A": 2, "B": 1}
    assert _by_unit(out, "successful") == {"A": 1, "B": 0}


def test_the_numerator_alone_keeps_every_group():
    out = _calcs().aggregate(_EVENTS.lazy(), ["unit"], "successful")
    assert _by_unit(out, calcs_mod.VALUE) == {"A": 1, "B": 0}


def test_a_zero_denominator_stays_null():
    """B has no success and A one failure: A's ratio is 1, B's 0 / 1 = 0. A
    unit with no failure divides by 0, which is undefined: null, not 0."""
    df = pl.concat([_EVENTS, pl.DataFrame({"unit": ["C"], "event_id": ["e4"], "status": ["success"]})])
    out = _grouped(df, "success_per_failure")
    assert _by_unit(out, "success_per_failure") == {"A": 1, "B": 0, "C": None}


def test_a_null_key_is_one_group_not_a_row_per_aggregate():
    df = pl.DataFrame({"unit": ["A", None, None], "event_id": ["e1", "e2", "e3"],
                       "status": ["success", "success", "failed"]})
    out = _grouped(df, "total", "successful", "failed")
    assert out.height == 2
    row = out.filter(pl.col("unit").is_null()).row(0, named=True)
    assert (row["total"], row["successful"], row["failed"]) == (2, 1, 1)


def test_the_whole_frame_and_the_groups_agree():
    calcs = _calcs()
    only_b = _EVENTS.filter(pl.col("unit") == "B").lazy()
    assert calcs.scalar(only_b, "success_pct") == 0
    assert _by_unit(_grouped(_EVENTS, "success_pct"), "success_pct")["B"] == 0


def test_a_true_in_yaml_matches_a_yes_no_column():
    df = pl.DataFrame({"gift": [True, False, None]})
    for values in ([True], ["true"]):
        f = filters_mod.normalize([{"column": "gift", "op": "in", "values": values}])
        assert filters_mod.apply(df, f)["gift"].to_list() == [True]


_DASHBOARD = """name: Reports
calcs:
  events:
    total: {agg: dcount, formula: event_id}
    successful:
      agg: dcount
      formula: event_id
      filters: [{column: status, op: in, values: [success]}]
    success_pct: {formula: 100 * successful / total, format: '0%'}
charts:
  t: {type: table, dataset: events, title: T, columns: [unit], measures: [total, successful, success_pct]}
  n: {type: number, dataset: events, title: N, calc: success_pct, filters: [{column: unit, op: in, values: [B]}]}
layout:
  - ["@40", t, n]
datasets:
  events: |
    unit,event_id,status
    A,e1,success
    A,e2,failed
    B,e3,failed
"""


def test_the_table_and_the_number_widget_agree():
    dash = ff.Dashboard.from_yaml(_DASHBOARD)
    table = dash.render_cell("t")
    rows = re.findall(r"<tr[^>]*>\s*(.*?)</tr>", table, re.S)
    b_row = next(r for r in rows if ">B<" in r)
    cells = re.findall(r"<td[^>]*>\s*(?:<[^>]+>\s*)*([^<\s][^<]*?)\s*<", b_row)
    assert cells[:4] == ["B", "1", "0", "0%"]
    assert re.search(r">\s*0%\s*<", dash.render_cell("n"))
