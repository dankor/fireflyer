"""`filter_value()` and `filter_operator()` read the filters that narrow a
chart's rows; `greater()` / `lesser()` give the largest / smallest of two or
more values; `stay[0]` / `stay[1]` are a period's start and end. Together they
give the part of each period inside the filter's range:

    lesser(filter_value(stay)[1], stay[1]) - greater(filter_value(stay)[0], stay[0])
"""

import re
from datetime import datetime, timezone

import polars as pl
import pytest

from fireflyer import column_map as cm
from fireflyer import filters, when
from fireflyer.calcs import CalcError, CalcSet, compile_formula
from fireflyer.chart.number.chart import Number
from fireflyer.dashboard import Dashboard
from fireflyer.datasets import DatasetError, DatasetStore
from fireflyer.scan import scan_chart
from fireflyer.storage import LocalObjectStore

CSV = b"""guest,room,check_in,check_out
Ann,103,2026-12-02 14:00,2026-12-06 11:00
Hal,104,2026-12-05 14:00,2026-12-10 11:00
Lea,102,2026-12-07 14:00,2026-12-12 11:00
Quinn,101,2026-12-08 14:00,2026-12-13 11:00
Uma,103,2026-12-09 14:00,2026-12-11 11:00
Sam,106,2026-12-10 14:00,2026-12-13 11:00
Kim,105,2026-12-12 14:00,2026-12-13 11:00
Wes,105,2026-12-19 14:00,
"""
MAPPING = """columns:
  guest: guest
  room: room
  check_in: {formula: 'str2dt(check_in, YYYY-MM-DD HH:mm)', service: true}
  check_out: {formula: 'str2dt(check_out, YYYY-MM-DD HH:mm)', service: true}
  stay: {formula: 'to_period(check_in, check_out)'}
"""
INSIDE = "lesser(filter_value(stay)[1], stay[1]) - greater(filter_value(stay)[0], stay[0])"
CALCS = {
    "stay_time": {"agg": "sum", "formula": INSIDE, "format": "0.00<s>"},
    "inside": {"formula": INSIDE, "format": "0.00<s>"},
}
HOUR = 3600


def _range(low: str, high: str, column: str = "stay") -> dict:
    return {"column": column, "op": "between", "values": [f"2026-12-{low}+00:00", f"2026-12-{high}+00:00"]}


DEC_10_TO_12 = _range("10 00:00", "12 23:59")


@pytest.fixture
def store(tmp_path):
    s = DatasetStore(LocalObjectStore(str(tmp_path / "objects")))
    s.create("stays", CSV)
    s.remap("stays", MAPPING)
    return s


def _value(store, *chart_filters, calcs=None, resolve=None, key="stay_time"):
    """The calc `key` as a number chart computes it."""
    chart = Number(dataset="stays", title="T", calc=key, filters=list(chart_filters))
    chart._resolve = resolve or store.source
    chart._calcs = CalcSet.from_defs(calcs or CALCS)
    lf = scan_chart(chart)
    preds = filters.predicates(chart.filters, lf.collect_schema())
    return chart._calcs.scalar(lf.filter(*preds) if preds else lf, key)


# --- filters.merged -------------------------------------------------------------


def test_ranges_meet_at_the_latest_start_and_the_earliest_end():
    found = filters.normalize([_range("01 00:00", "12 23:59"), _range("10 00:00", "15 23:59")])
    op, (low, high) = filters.merged(found, "stay")
    assert op == "between"
    assert (low, high) == (datetime(2026, 12, 10, tzinfo=timezone.utc), datetime(2026, 12, 12, 23, 59, tzinfo=timezone.utc))
    assert filters.merged(found, "room") is None


def test_number_ranges_compare_as_numbers():
    found = filters.normalize([{"column": "n", "op": "between", "values": [9, 100]},
                               {"column": "n", "op": "between", "values": [10, 50]}])
    assert filters.merged(found, "n") == ("between", ("10", "50"))


def test_value_lists_keep_what_every_filter_lets_through():
    def merged(*raw):
        return filters.merged(filters.normalize(list(raw)), "room")
    a = {"column": "room", "op": "in", "values": ["101", "102", "103"]}
    b = {"column": "room", "op": "in", "values": ["102", "103", "104"]}
    out = {"column": "room", "op": "ni", "values": ["103"]}
    assert merged(a, b) == ("in", ("102", "103"))
    assert merged(a, b, out) == ("in", ("102",))
    assert merged(out, {"column": "room", "op": "ni", "values": ["104", None]}) == ("ni", ("103", "104", None))


def test_a_dictionary_key_gives_its_id():
    found = filters.normalize([{"column": "city", "op": "in", "values": [f"Kyiv{filters.KEY_SEP}7"]}])
    assert filters.merged(found, "city") == ("in", ("7",))


# --- the part of a period inside the range ------------------------------------------


def test_the_part_of_each_stay_inside_the_range(store):
    # 11 h + 59 h + 71 h 59 min + 35 h + 57 h 59 min + 9 h 59 min: the filter's
    # end is 23:59, as the filter holds it.
    assert _value(store, DEC_10_TO_12) == 244 * HOUR + 57 * 60


def test_with_no_filter_it_is_each_whole_stay(store):
    # Wes has no end, so null - x is null, and `sum` leaves it out.
    whole = [93, 117, 117, 117, 45, 69, 21]
    assert _value(store) == sum(whole) * HOUR


def test_an_open_end_counts_to_the_filter_end(store):
    # Wes, from 12-19 14:00, no end: from 12-20 00:00 to 12-31 23:59.
    assert _value(store, _range("20 00:00", "31 23:59")) == (11 * 24 + 23) * HOUR + 59 * 60


def test_two_filters_on_the_period_meet(store):
    assert _value(store, _range("01 00:00", "12 23:59"), _range("10 00:00", "31 23:59")) == 244 * HOUR + 57 * 60


def test_a_role_filter_counts(store):
    def resolve(name):
        return (*store.source(name), [DEC_10_TO_12])
    assert _value(store, resolve=resolve) == 244 * HOUR + 57 * 60


def test_the_calc_own_filters_count_for_it_alone(store):
    calcs = dict(CALCS, own={"agg": "sum", "formula": INSIDE, "filters": [_range("12 00:00", "12 23:59")]})
    # Only the 12th: Lea to 11:00, Quinn and Sam to 23:59, Kim from 14:00.
    to_23_59 = 23 * HOUR + 59 * 60
    assert _value(store, key="own", calcs=calcs) == 11 * HOUR + 2 * to_23_59 + (to_23_59 - 14 * HOUR)
    assert _value(store, key="stay_time", calcs=calcs) == _value(store)


def test_a_relative_range_moves_with_the_clock(store):
    with when.viewing("UTC", datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)):
        value = _value(store, {"column": "stay", "op": "between", "values": ["day", "now"]})
    # 12-12 00:00 to 12:00: Lea to 11:00, Quinn and Sam 12 h each; Kim not yet in.
    assert value == (11 + 12 + 12) * HOUR


def test_a_dashboard_shows_it_with_its_format(store):
    text = f"""name: Stays
filters:
  - {{column: stay, op: between, values: ['2026-12-01 00:00+00:00', '2026-12-12 23:59+00:00']}}
calcs:
  stays:
    stay_time: {{agg: sum, formula: '{INSIDE}', format: '0.00<s>'}}
charts:
  n:
    type: number
    dataset: stays
    title: Time stayed
    calc: stay_time
    filters: [{{column: stay, op: between, values: ['2026-12-10 00:00+00:00', '2026-12-31 23:59+00:00']}}]
layout:
  - ["@20", n]
"""
    html = Dashboard.from_yaml(text, datasets=store).to_html()
    assert "10d 4h 57m" in html


# --- a column calc ---------------------------------------------------------------------


def _table(store, *chart_filters, columns=("guest", "inside")):
    text = f"""name: Stays
calcs:
  stays:
    inside: {{formula: '{INSIDE}', format: '0.00<s>'}}
    op: {{formula: 'filter_operator(room)'}}
    rooms: {{formula: 'filter_value(room)'}}
    first_room: {{formula: 'filter_value(room)[0]'}}
charts:
  t:
    type: table
    dataset: stays
    title: Stays
    columns: [{", ".join(columns)}]
    sort: [guest]
    filters: {[dict(f) for f in chart_filters]}
layout:
  - ["@60", t]
"""
    html = Dashboard.from_yaml(text, datasets=store).to_html()
    body = html.split('fireflyer-table-scroll', 1)[1].split("<tbody>", 1)[1].split("</tbody>", 1)[0]
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", body, re.S)
    cells = [[re.sub(r"<[^>]+>", "", c).strip() for c in re.findall(r"<td[^>]*>(.*?)</td>", r, re.S)] for r in rows]
    return [c for c in cells if c]


def test_a_column_calc_reads_the_filters_and_a_table_shows_its_format(store):
    rows = _table(store, DEC_10_TO_12)
    assert ["Hal", "11h"] in rows
    assert ["Kim", "9h 59m"] in rows


def test_a_filter_on_that_column_calc_comes_after_the_others(store):
    short = {"column": "inside", "op": "between", "values": [0, 12 * HOUR]}
    assert [r[0] for r in _table(store, DEC_10_TO_12, short)] == ["Hal", "Kim"]


def test_filter_value_of_a_value_list_is_text_and_filter_operator_its_op(store):
    rooms = {"column": "room", "op": "in", "values": ["104", "105"]}
    rows = _table(store, rooms, columns=("guest", "op", "rooms", "first_room"))
    assert ["Hal", "in", "104, 105", "104"] in rows
    unfiltered = _table(store, columns=("guest", "op", "first_room"))
    assert ["Hal", "Unknown", "Unknown"] in unfiltered


# --- the grammar --------------------------------------------------------------------------


SCHEMA = pl.Schema({"guest": pl.String, "n": pl.Int64,
                    "at": pl.Datetime("us", "UTC"),
                    "stay": pl.Struct({"a": pl.Datetime("us", "UTC"), "b": pl.Datetime("us", "UTC")})})


def _compile(text: str):
    return compile_formula(text, pl.col, schema=SCHEMA)[0]


def test_an_index_reads_a_period_or_a_filter_value_only():
    _compile("stay[1] - stay[0]")
    with pytest.raises(CalcError, match="only a period, or filter_value"):
        _compile("guest[0]")
    with pytest.raises(CalcError, match=r"\[0\], its start, and \[1\], its end"):
        _compile("stay[2]")
    with pytest.raises(CalcError, match="takes no index"):
        _compile("to_number(guest)[0]")
    with pytest.raises(CalcError, match="whole number"):
        _compile("stay[a]")


def test_greater_and_lesser_take_dates_or_numbers_of_one_kind():
    _compile("greater(n, 0, 2)")
    _compile("lesser(at, stay[1])")
    with pytest.raises(CalcError, match="one of its values is text"):
        _compile("greater(guest, n)")
    with pytest.raises(CalcError, match="one kind, and these are dates and numbers"):
        _compile("lesser(at, n)")
    with pytest.raises(CalcError, match="two values or more"):
        _compile("greater(n)")


def test_greater_and_lesser_leave_a_null_out():
    frame = pl.DataFrame({"a": [1, None, None], "b": [5, 3, None]})
    expr = compile_formula("greater(a, b) + lesser(a, b)", pl.col, schema=frame.schema)[0]
    assert frame.select(expr.alias("v"))["v"].to_list() == [6, 6, None]


def test_filter_value_is_null_without_a_filter():
    frame = pl.DataFrame({"at": [datetime(2026, 1, 1, tzinfo=timezone.utc)]})
    expr = compile_formula("greater(filter_value(at)[0], at)", pl.col, schema=frame.schema)[0]
    assert frame.select(expr.alias("v"))["v"].to_list() == [datetime(2026, 1, 1, tzinfo=timezone.utc)]


# --- a dataset's mapping ----------------------------------------------------------------


def test_a_mapping_refuses_filter_value():
    text = MAPPING + "  since: {formula: 'filter_value(stay)'}\n"
    with pytest.raises(cm.MappingError, match="a dataset's mapping can't have it"):
        cm.parse(text, ["guest", "room", "check_in", "check_out"])


def test_a_mapping_takes_greater_and_a_date_difference_is_seconds(store):
    text = MAPPING + ("  nights: {formula: 'str2dt(check_out, YYYY-MM-DD HH:mm) - str2dt(check_in, YYYY-MM-DD HH:mm)'}\n"
                      "  later: {formula: 'greater(to_number(room), 104)'}\n")
    store.remap("stays", text)
    frame = pl.read_parquet(store.source("stays")[0])
    assert frame.schema["nights"] == pl.Int64
    assert frame["nights"][0] == (3 * 24 + 21) * HOUR
    assert frame["later"].to_list()[:3] == [104, 104, 104]


def test_a_mapping_refuses_greater_over_text(store):
    with pytest.raises(DatasetError, match="one of its values is text"):
        store.remap("stays", MAPPING + "  later: {formula: 'greater(room, guest)'}\n")
