"""A period: a column with a start and an end, `to_period(<start>, <end>)` over
two date-and-time columns (`period.py`). Filtered with `between`, which keeps
the rows whose period overlaps the dates; shown by a raw table; no chart
groups by it. The data stays in the two parts: the build writes the period as
an empty marker, and each scan builds it again."""

import re
from datetime import datetime, timezone

import polars as pl
import pytest

from fireflyer import column_map as cm
from fireflyer import datasets as datasets_mod
from fireflyer import config_edit, filters, period, when, yaml_assist
from fireflyer.calcs import CalcError, compile_formula
from fireflyer.chart.table.chart import Table
from fireflyer.dashboard import Dashboard
from fireflyer.datasets import DatasetStore
from fireflyer.params import PERIOD_KIND, ColumnParam, ParamContext, column_type, filter_ops
from fireflyer.scan import scan
from fireflyer.storage import LocalObjectStore

CSV = b"""guest,check_in,check_out
Ann,2026-06-01 14:00,2026-06-05 11:00
Bob,2026-06-08 14:00,2026-06-11 11:00
Cy,2026-06-11 09:00,2026-06-11 09:00
Dee,2026-06-05 14:00,2026-06-30 11:00
Eve,2026-06-12 14:00,
Fay,,2026-06-09 11:00
Gus,2026-06-13 14:00,2026-06-20 11:00
"""
MAPPING = """columns:
  guest: guest
  check_in: {formula: 'str2dt(check_in, YYYY-MM-DD HH:mm)', service: true}
  check_out: {formula: 'str2dt(check_out, YYYY-MM-DD HH:mm)', service: true}
  stay:
    formula: to_period(check_in, check_out)
    name: Stay
"""
# The plan's filter: June 10 to 12, both days in.
JUNE_10_TO_12 = {"column": "stay", "op": "between", "values": ["2026-06-10 00:00+00:00", "2026-06-12 23:59+00:00"]}


@pytest.fixture
def store(tmp_path):
    s = DatasetStore(LocalObjectStore(str(tmp_path / "objects")))
    s.create("stays", CSV)
    s.remap("stays", MAPPING)
    return s


def _guests(lf: pl.LazyFrame, *raw) -> list[str]:
    preds = filters.predicates(filters.normalize(list(raw)), lf.collect_schema())
    return sorted(lf.filter(*preds).select("guest").collect()["guest"].to_list())


# --- the mapping and the build ---------------------------------------------------


def test_a_period_is_a_whole_formula_of_two_column_names():
    assert compile_formula("to_period(check_in, check_out)", pl.col)[1] == {"check_in", "check_out"}
    with pytest.raises(CalcError, match="whole formula"):
        compile_formula("to_period(a, b) + 1", pl.col)


def test_a_period_names_two_other_columns_of_its_mapping():
    text = MAPPING.replace("to_period(check_in, check_out)", "to_period(check_in, left)")
    with pytest.raises(cm.MappingError, match="no column 'left'"):
        cm.parse(text, ["guest", "check_in", "check_out"])
    nested = MAPPING + "  again: {formula: 'to_period(stay, check_out)'}\n"
    with pytest.raises(cm.MappingError, match="'stay' is a period"):
        cm.parse(nested, ["guest", "check_in", "check_out"])


def test_the_build_keeps_the_parts_hidden_and_the_period_as_a_marker(store):
    ds = store.get("stays")
    assert [(c.name, column_type(c.dtype)) for c in ds.columns] == [("guest", "text"), ("stay", PERIOD_KIND)]
    assert [c.name for c in ds.service] == ["check_in", "check_out"]
    uri, _ = store.source("stays")
    stored = pl.read_parquet(uri)
    assert stored.columns == ["guest", ".check_in", ".check_out", "stay"]
    assert stored["stay"].null_count() == stored.height             # no values: the parts hold them
    assert period.parts(stored.schema["stay"]) == (".check_in", ".check_out")


def test_a_part_must_be_a_date_and_time(store):
    as_text = MAPPING.replace("'str2dt(check_in, YYYY-MM-DD HH:mm)'", "check_in")
    store.create("texts", CSV)
    with pytest.raises(datasets_mod.DatasetError, match=r"'check_in' is String .*str2dt\(check_in, YYYY-MM-DD HH:mm\)"):
        store.remap("texts", as_text)


def test_a_row_that_ends_before_it_starts_fails_the_build(store):
    store.create("wrong", b"guest,check_in,check_out\nAnn,2026-06-08 14:00,2026-06-05 11:00\n")
    with pytest.raises(datasets_mod.DatasetError, match="row 1 ends before it starts"):
        store.remap("wrong", MAPPING)


def test_an_upload_keeps_a_period_whose_parts_it_keeps(store):
    store.replace("stays", CSV)
    assert "stay" in {c.name for c in store.get("stays").columns}


def test_the_page_shows_a_period_as_its_start_and_end(store):
    found = store.examples("stays")
    assert found["stay"][1] == "2026-06-08 14:00 – 2026-06-11 11:00"
    assert found["stay"][4] == "2026-06-12 14:00 – …"
    assert not any(period.is_hidden(name) for name in found)


# --- the filter -----------------------------------------------------------------------


def test_between_keeps_the_rows_whose_period_overlaps(store):
    lf = scan("stays", store.source)
    # Ann ends before, Gus starts after, Fay has no start but ends before.
    assert _guests(lf, JUNE_10_TO_12) == ["Bob", "Cy", "Dee", "Eve"]


def test_a_period_and_a_moment_overlap_at_both_ends(store):
    lf = scan("stays", store.source)
    def at(moment):
        return _guests(lf, {"column": "stay", "op": "between", "values": [moment, moment]})
    assert at("2026-06-11 11:00+00:00") == ["Bob", "Dee"]           # Bob's last minute
    assert at("2026-06-11 09:00+00:00") == ["Bob", "Cy", "Dee"]     # Cy is that one moment


def test_an_empty_part_is_open(store):
    lf = scan("stays", store.source)
    late = {"column": "stay", "op": "between", "values": ["2027-01-01 00:00+00:00", "2027-01-02 00:00+00:00"]}
    early = {"column": "stay", "op": "between", "values": ["2020-01-01 00:00+00:00", "2020-01-02 00:00+00:00"]}
    assert _guests(lf, late) == ["Eve"]                 # no end yet: still open
    assert _guests(lf, early) == ["Fay"]                # no start: from always


def test_a_relative_range_counts_from_now(store):
    with when.viewing("UTC", datetime(2026, 6, 11, 12, 0, tzinfo=timezone.utc)):
        lf = scan("stays", store.source)
        assert _guests(lf, {"column": "stay", "op": "between", "values": ["day", "now"]}) == ["Bob", "Cy", "Dee"]


def test_a_period_takes_between_only(store):
    lf = scan("stays", store.source)
    with pytest.raises(filters.FilterError, match="a period takes a range"):
        filters.predicates(filters.normalize([{"column": "stay", "op": "in", "values": ["x"]}]),
                           lf.collect_schema())


def test_the_filter_reads_the_parts_so_the_scan_can_skip_row_groups(store):
    lf = scan("stays", store.source)
    [pred] = filters.predicates(filters.normalize([JUNE_10_TO_12]), lf.collect_schema())
    assert 'col(".check_in")' in str(pred) and "struct" not in str(pred)


def test_a_role_filter_on_a_period_narrows_every_read(store):
    lf = scan("stays", lambda name: (*store.source(name), [JUNE_10_TO_12]))
    assert sorted(lf.select("guest").collect()["guest"].to_list()) == ["Bob", "Cy", "Dee", "Eve"]


# --- charts ---------------------------------------------------------------------------


def _table(store, **kw) -> str:
    t = Table(dataset="stays", title="Stays", pagination=10, **kw)
    t._resolve = store.source
    return t.to_html(crossfilter={"emitter": "t", "endpoint": "/x", "target": "#x", "include": "",
                                  "selected": set()})


def _cells(html: str) -> list[str]:
    return [re.sub("<[^>]+>", "", c).strip() for c in re.findall(r"<td[^>]*>.*?</td>", html, re.S)]


def test_a_raw_table_shows_a_period_and_never_its_hidden_parts(store):
    html = _table(store)
    assert _cells(html)[:4] == ["Ann", "2026-06-01 14:00 – 2026-06-05 11:00", "Bob",
                                "2026-06-08 14:00 – 2026-06-11 11:00"]
    assert ".check_in" not in html and "– …" in html


def test_a_table_sorts_a_period_by_its_start(store):
    cells = _cells(_table(store, columns=["guest", "stay"], sort=["stay"]))
    assert cells[0::2] == ["Fay", "Ann", "Dee", "Bob", "Cy", "Eve", "Gus"]     # no start first


def test_a_click_on_a_period_keeps_the_rows_that_overlap_it(store):
    html = _table(store, columns=["guest", "stay"])
    assert "stay~2026-06-08 14:00+00:00~2026-06-11 11:00+00:00" in html
    assert "stay~2026-06-12 14:00+00:00~2026-06-12 14:00+00:00" in html     # still open: its start


def test_a_table_search_does_not_read_a_period(store):
    t = Table(dataset="stays", title="Stays", columns=["guest", "stay"])
    t._resolve = store.source
    assert _cells(t.to_html(query="2026-06-08")) == ["No matching rows."]
    assert _cells(t.to_html(query="Bob"))[0] == "Bob"


@pytest.mark.parametrize("chart", [
    "{type: pie, dataset: stays, title: P, column: stay, calc: guests}",
    "{type: bar, dataset: stays, title: B, x: stay, calc: guests}",
    "{type: heat, dataset: stays, title: H, x: stay, y: guest, calc: guests}",
    "{type: table, dataset: stays, title: T, columns: [stay], measures: [guests]}",
])
def test_no_chart_groups_by_a_period(store, chart):
    text = ("name: d\ncalcs:\n  stays:\n    guests: {agg: count}\n"
            f"charts:\n  c: {chart}\nlayout:\n  - ['@40', c]\n")
    html = Dashboard.from_yaml(text, datasets=store).to_html()
    assert "&#x27;stay&#x27; is a period" in html


def test_a_column_calc_makes_a_period_of_inline_data():
    text = """name: d
filters:
  - {column: stay, op: between, values: ['2026-06-10 00:00+00:00', '2026-06-12 23:59+00:00']}
calcs:
  stays:
    check_in: {formula: 'str2dt(check_in, YYYY-MM-DD HH:mm)'}
    check_out: {formula: 'str2dt(check_out, YYYY-MM-DD HH:mm)'}
    stay: {formula: 'to_period(check_in, check_out)'}
    guests: {agg: count}
charts:
  n: {type: number, dataset: stays, title: N, calc: guests}
layout:
  - ['@40', n]
datasets:
  stays: |
    guest,check_in,check_out
    Bob,2026-06-08 14:00,2026-06-11 11:00
    Hal,2026-06-12 10:00,2026-06-10 10:00
    Gus,2026-06-13 14:00,2026-06-20 11:00
"""
    html = Dashboard.from_yaml(text).to_html()
    # Bob only: Hal ends before he starts (not built, so not refused), Gus is after.
    assert re.search(r'fireflyer-number-value[^>]*>\s*1\s*<', html)


# --- the editor -----------------------------------------------------------------------


def test_a_period_is_a_type_of_its_own_and_takes_the_date_picker(store):
    types = config_edit._types({}, "stays", store.source)
    assert types == {"guest": "text", "stay": PERIOD_KIND}
    assert [op for op, _ in filter_ops(PERIOD_KIND)] == ["between"]
    fields = config_edit.filter_fields_for("", "stays", "stay", "between", resolve=store.source)
    assert "ff-range-label" in fields                  # the date picker


def test_an_axis_picker_leaves_a_period_out(store):
    ctx = ParamContext(datasets={}, dataset_id="stays", columns=["guest", "stay"],
                       column_types={"guest": "text", "stay": PERIOD_KIND})
    html = ColumnParam("column", "Column").render("", ctx)
    assert "guest" in html and "stay" not in html


def test_the_completion_knows_the_periods(store):
    found = yaml_assist.schema("name: t\n", store)
    assert found["periods"] == {"stays": ["stay"]}
    assert found["datasets"]["stays"] == ["guest", "stay"]
