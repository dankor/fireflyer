"""Unit tests for the shared editor param widgets."""

import json
import re
from html import unescape

import polars as pl
import pytest

from fireflyer import when

from fireflyer.params import (
    BoolParam,
    ChoiceParam,
    ColumnParam,
    DatasetParam,
    FilterListParam,
    IntParam,
    ListParam,
    ParamContext,
    TextParam,
)


class FakeForm:
    """Stand-in for Starlette's FormData in unit tests."""

    def __init__(self, single=None, multi=None):
        self._single = single or {}
        self._multi = multi or {}

    def get(self, key, default=None):
        return self._single.get(key, default)

    def getlist(self, key):
        return self._multi.get(key, [])

    def multi_items(self):
        """Fields in document order, as a browser submits them: parallel lists
        interleave, so each filter row's column, op and values stay together."""
        items = list(self._single.items())
        longest = max((len(v) for v in self._multi.values()), default=0)
        for i in range(longest):
            items += [(k, v[i]) for k, v in self._multi.items() if i < len(v)]
        return items


CTX = ParamContext(
    datasets={"orders": "o.csv", "events": "e.csv"},
    dataset_id="orders",
    columns=["id", "status", "amount"],
)


def test_text_param_render_and_parse():
    p = TextParam("title", "Title")
    html = p.render("Revenue", CTX)
    assert 'name="title"' in html and 'value="Revenue"' in html
    assert p.parse(FakeForm({"title": "  Sales "})) == "Sales"


def test_dataset_param_offers_the_datasets_as_you_type():
    # A searchable field over the names there are (a native datalist), each
    # with its description; the current value stays, listed or not.
    p = DatasetParam("dataset", "Dataset")
    html = p.render("orders", ParamContext(datasets={"orders": "All orders", "events": ""}))
    assert 'name="dataset"' in html and 'value="orders"' in html
    assert 'role="combobox"' in html
    assert html.index('data-value="events"') < html.index('data-value="orders"')
    assert '<span class="ff-combo-about">All orders</span>' in html


def test_dataset_param_without_a_list_is_a_text_field():
    html = DatasetParam("dataset", "Dataset").render("orders", ParamContext())
    assert 'type="text"' in html and 'value="orders"' in html and "ff-combo" not in html


def test_column_param_options_from_context():
    p = ColumnParam("column", "Column")
    html = p.render("status", CTX)
    assert 'name="column" value="status" hidden' in html
    assert 'class="ff-colpick-item is-selected" data-column="status"' in html
    assert 'data-column="amount"' in html


def test_column_param_keeps_unknown_current_value():
    """A column not present in the CSV header is still offered, so editing a
    chart never silently drops a hand-written column name."""
    p = ColumnParam("column", "Column")
    html = p.render("ghost", CTX)
    assert 'name="column" value="ghost" hidden' in html and 'data-column="ghost"' in html


def test_choice_param_render_and_parse():
    p = ChoiceParam("agg", "Aggregation", ["count", "sum", "max"])
    html = p.render("sum", CTX)
    assert '<option value="sum" selected>' in html
    assert p.parse(FakeForm({"agg": "max"})) == "max"


def test_int_param_parses_int():
    p = IntParam("pagination", "Rows", minimum=0)
    assert p.parse(FakeForm({"pagination": "25"})) == 25


def test_int_param_nullable_blank_is_none():
    p = IntParam("zoom", "Zoom", nullable=True)
    assert p.parse(FakeForm({"zoom": ""})) is None
    # to_yaml passes None through; the emitter drops it.
    assert p.to_yaml(None) is None
    assert '<input class="ff-input" type="number"' in p.render(None, CTX)


def test_bool_param_present_is_true_absent_is_false():
    p = BoolParam("search", "Search box")
    assert p.parse(FakeForm({"search": "true"})) is True
    assert p.parse(FakeForm({})) is False
    assert "checkbox" in p.render(True, CTX) and "checked" in p.render(True, CTX)
    assert "checked" not in p.render(False, CTX)


def test_filter_list_renders_rows_and_template():
    p = FilterListParam("filters", "Filters")
    html = p.render([{"column": "status", "op": "in", "values": ["paid", "pending"]}], CTX)
    assert "ff-filter-add" in html and "ff-filter-tpl" in html
    assert 'value="paid, pending"' in html
    assert '<input name="filter_column" value="status" hidden>' in html


def test_filter_list_parse_zips_and_skips_empty():
    p = FilterListParam("filters", "Filters")
    form = FakeForm(multi={
        "filter_column": ["status", "", "amount"],   # middle row has no column
        "filter_op": ["in", "ni", "ni"],
        "filter_values": ["paid, pending", "x", ""],  # last row has no values
    })
    assert p.parse(form) == [
        {"column": "status", "op": "in", "values": ["paid", "pending"]},
    ]


# --- filter value picker ------------------------------------------------------

from fireflyer.params import ValueChoices, filter_fields, parse_filters, value_list


class OrderedForm:
    """A form as the browser submits it: an ordered list of (name, value)."""

    def __init__(self, items):
        self._items = items

    def multi_items(self):
        return list(self._items)


def test_in_and_not_in_list_the_columns_values_as_checkboxes():
    """With the values known, nobody has to remember or retype them."""
    for op in ("in", "ni"):
        html = filter_fields(["status"], "status", op, ["paid"],
                             choices=ValueChoices(["paid", "pending"]))
        assert 'type="text"' not in html
        assert '<input type="checkbox" name="filter_value" value="paid" checked>' in html
        assert '<input type="checkbox" name="filter_value" value="pending">' in html


def test_between_and_unknown_values_stay_a_text_input():
    """`between` takes two free bounds; and with no column (or too many values)
    there is nothing to list."""
    assert 'name="filter_values"' in filter_fields(["d"], "d", "between", ["a", "b"], choices=["a"])
    assert 'name="filter_values"' in filter_fields(["status"], "status", "in", ["x"], choices=None)
    assert 'value="x"' in filter_fields(["status"], "status", "in", ["x"], choices=None)


def test_a_chosen_value_the_data_no_longer_has_is_still_shown_ticked():
    """Opening an old filter shows what it says instead of quietly losing it."""
    html = filter_fields(["status"], "status", "in", ["gone"], choices=ValueChoices(["paid"]))
    assert html.index('value="gone" checked') < html.index('value="paid"')


def test_parse_keeps_each_rows_ticked_values_with_that_row():
    """Checkbox rows submit as many values as are ticked, or none, so rows are
    read in document order — not paired up by position."""
    form = OrderedForm([
        ("filter_column", "status"), ("filter_op", "in"),
        ("filter_value", "paid"), ("filter_value", "a, b"),
        ("filter_column", "region"), ("filter_op", "ni"),           # nothing ticked
        ("filter_column", "day"), ("filter_op", "between"),
        ("filter_values", "2026-01-01, 2026-02-01"),
    ])
    assert parse_filters(form) == [
        # A ticked value is taken whole — commas and all.
        {"column": "status", "op": "in", "values": ["paid", "a, b"]},
        {"column": "day", "op": "between", "values": ["2026-01-01", "2026-02-01"]},
    ]


# --- ops by column kind + date picker ---------------------------------------

from fireflyer.params import DATE_KIND, filter_ops


def _ops(kind, column="c", op=""):
    return [value for value, _ in filter_ops(kind, column, op)]


def test_between_is_offered_only_on_a_date_column():
    assert _ops(DATE_KIND) == ["between"]                   # a date takes a range only
    assert _ops("number") == ["in", "ni", "between"]
    assert _ops("other") == ["in", "ni"]
    assert _ops(None, column="") == ["in", "ni"]            # nothing picked yet
    assert _ops(None) == ["in", "ni", "between"]            # unreadable: withhold nothing


def test_an_existing_op_is_never_dropped_from_the_list():
    """A YAML `between` on a text column still shows as what it says."""
    assert _ops("other", op="between") == ["in", "ni", "between"]


def test_between_on_a_date_column_is_one_range_field():
    """The field shows the range; the picker's fields hold its bounds as written."""
    html = filter_fields(["d"], "d", "between", ["2026-06-01 00:00+00:00", "2026-06-30 23:59+00:00"],
                         types={"d": DATE_KIND})
    assert re.search(r'<span class="ff-range-label" id="[^"]+">Jun 1 – Jun 30, 2026</span>', html)
    assert 'name="filter_from" value="2026-06-01 00:00+00:00"' in html
    assert 'name="filter_to" value="2026-06-30 23:59+00:00"' in html
    assert 'name="filter_values"' not in html


def test_a_relative_range_shows_its_name_and_keeps_its_zone():
    html = filter_fields(["d"], "d", "between", ["day-6d", "now"], types={"d": DATE_KIND}, zone="Asia/Tokyo")
    assert re.search(r'<span class="ff-range-label" id="[^"]+">day-6d – now<span class="ff-range-dates">', html)
    assert 'name="filter_zone" value="Asia/Tokyo"' in html


def test_picked_ranges_parse_back():
    """A date alone is its first minute, or its last for the end, in the zone
    picked, else the viewer's (Auto). A zone picked stays with the filter;
    Auto (empty, or the word) is none."""
    form = OrderedForm([
        ("filter_column", "d"), ("filter_op", "between"),
        ("filter_from", "2026-06-01"), ("filter_to", "2026-06-30"), ("filter_zone", "Europe/Kyiv"),
        ("filter_column", "e"), ("filter_op", "between"),
        ("filter_from", "2026-06-01"), ("filter_to", ""),          # unfinished
        ("filter_column", "f"), ("filter_op", "between"),
        ("filter_from", "day-6d"), ("filter_to", "now"), ("filter_zone", ""),
        ("filter_column", "g"), ("filter_op", "between"),
        ("filter_from", "2026-06-01"), ("filter_to", "2026-06-01"), ("filter_zone", "Auto"),
    ])
    with when.viewing("Asia/Tokyo"):
        parsed = parse_filters(form)
    assert parsed == [
        {"column": "d", "op": "between", "values": ["2026-06-01 00:00+03:00", "2026-06-30 23:59+03:00"],
         "zone": "Europe/Kyiv"},
        {"column": "f", "op": "between", "values": ["day-6d", "now"]},
        {"column": "g", "op": "between", "values": ["2026-06-01 00:00+09:00", "2026-06-01 23:59+09:00"]},
    ]


# --- column type glyphs -------------------------------------------------------

from fireflyer.params import COLUMN_TYPES, column_type, type_glyph


@pytest.mark.parametrize("dtype, kind", [
    (pl.Int64, "number"), (pl.Float32, "number"), (pl.Decimal(10, 2), "number"),
    (pl.Boolean, "boolean"),
    (pl.Date, "date"), (pl.Datetime("us", "UTC"), "date"),
    (pl.String, "text"), (pl.Categorical, "text"),
    # A duration's name mentions a time unit; it is still no date.
    (pl.Duration("us"), "other"),
])
def test_column_type(dtype, kind):
    assert column_type(dtype) == kind
    assert column_type(str(dtype)) == kind          # the dataset page has strings


def _column_items(html):
    return re.findall(r'<button type="button" class="ff-colpick-item[^"]*" data-column="([^"]*)"[^>]*>(.*?)</button>', html, re.S)


def test_each_column_is_led_by_its_type_icon():
    """Buttons, not <option>s: a native <select> drops an option's icon in every
    browser but Chrome/Edge 135+; a button shows it everywhere."""
    html = filter_fields(["status", "amount", "x"], types={"status": "text", "amount": "number"})
    items = dict(_column_items(html))
    assert items["status"] == f'{type_glyph("text")}<span class="ff-colpick-name">status</span>'
    assert items["amount"] == f'{type_glyph("number")}<span class="ff-colpick-name">amount</span>'
    assert items["x"] == '<span class="ff-colpick-name">x</span>'          # unknown type: no icon, never a wrong one
    assert html.count("<select") == 1 and '<select class="ff-input ff-op-select" name="filter_op"' in html   # only the op


def test_the_field_shows_the_chosen_column_and_submits_it():
    html = filter_fields(["status", "amount"], column="amount", types={"amount": "number"})
    field = re.search(r'<summary class="ff-input ff-colpick-field"[^>]*>(.*?)</summary>', html, re.S).group(1)
    assert type_glyph("number") in field and '<span class="ff-colpick-name">amount</span>' in field
    assert '<input name="filter_column" value="amount" hidden>' in html
    assert 'class="ff-colpick-item is-selected" data-column="amount"' in html


def test_the_column_placeholder_is_never_a_choice():
    """Shown in the empty field, absent from the list."""
    html = filter_fields(["id"])
    assert '<span class="ff-placeholder">Column</span>' in html.split("</summary>")[0]
    assert [c for c, _ in _column_items(html)] == ["id"]


def test_in_the_panel_each_column_is_a_refetch_carrying_the_pick():
    html = filter_fields(["id", "status"], live="orders")
    status = re.search(r'<button[^>]*data-column="status"[^>]*>', html).group(0)
    assert 'hx-post="/filter/fields"' in status and 'hx-target="closest .ff-filter-fields"' in status
    vals = json.loads(unescape(re.search(r'hx-vals="([^"]*)"', status).group(1)))
    assert vals == {"filter_dataset": "orders", "live": "1", "filter_column": "status"}
    # The pick is required there, which holds the panel's + back until it's made.
    assert '<input name="filter_column" value="" hidden required>' in html
    assert "hx-post" not in "".join(b for _, b in _column_items(filter_fields(["id"])))   # builder: editor JS


def test_each_type_icon_is_drawn_and_says_what_it_means():
    """Drawn, not a text glyph — `◷` and a boxed `T` were unreadable at 14px."""
    for kind, (_, name) in COLUMN_TYPES.items():
        glyph = type_glyph(kind)
        assert '<svg viewBox="0 0 16 16"' in glyph and 'stroke="currentColor"' in glyph
        assert f'title="{name}"' in glyph


# --- value search -------------------------------------------------------------

from fireflyer.params import SEARCH_FROM


def test_a_short_list_has_no_search_box():
    short = ValueChoices([str(i) for i in range(SEARCH_FROM)])
    assert 'name="filter_q"' not in filter_fields(["c"], "c", "in", choices=short)
    long = ValueChoices([str(i) for i in range(SEARCH_FROM + 1)])
    assert 'name="filter_q"' in filter_fields(["c"], "c", "in", choices=long)
    # "More than a page" always earns one, however few are shown.
    assert 'name="filter_q"' in filter_fields(["c"], "c", "in", choices=ValueChoices(["a"], more=True))


def test_the_search_box_is_outside_the_form():
    """Enter in it must not submit the panel's +, and its text is never saved."""
    many = ValueChoices([str(i) for i in range(20)])
    html = filter_fields(["c"], "c", "in", choices=many)
    box = re.search(r'<input[^>]*name="filter_q"[^>]*>', html).group(0)
    assert 'form="ff-none"' in box and 'type="search"' in box
    assert "hx-post" not in box                                  # builder: editor JS
    live = filter_fields(["c"], "c", "in", choices=many, live="orders")
    box = re.search(r'<input[^>]*name="filter_q"[^>]*>', live).group(0)
    assert 'hx-post="/filter/values"' in box and 'hx-target="next .ff-filter-choices"' in box


# --- ordered lists (a table's columns, measures, sort) ---------------------------


def _rows(html):
    return re.findall(r'<li class="ff-list-item" draggable="true" data-value="([^"]*)">', html)


def test_a_list_is_a_row_per_entry_submitting_the_same_text():
    """Rows to drag, remove and add to — the hidden input holds what the text
    field did, so parsing is unchanged."""
    p = ListParam("columns", "Columns", reads="columns", placeholder="all columns")
    ctx = ParamContext(columns=["name", "zone", "age"], column_types={"age": "number"})
    html = p.render(["zone", "age"], ctx)
    assert _rows(html.split("<template")[0]) == ["zone", "age"]
    assert '<input type="hidden" name="columns" value="zone, age">' in html
    assert re.findall(r'class="ff-colpick-item ff-list-option" data-value="([^"]+)"', html) == ["name", "zone", "age"]
    assert 'class="ff-type-glyph" title="number"' in html          # a column's type icon
    assert '<span class="ff-list-empty">all columns</span>' in html
    assert p.parse(FakeForm(single={"columns": "zone, age"})) == ["zone", "age"]


def test_measures_offer_the_value_calcs():
    p = ListParam("measures", "Measures", reads="calcs")
    html = p.render([], ParamContext(columns=["name"], calcs=["n", "avg_age"]))
    assert re.findall(r'ff-list-option" data-value="([^"]+)"', html) == ["n", "avg_age"]
    assert _rows(html.split("<template")[0]) == []


def test_sort_rows_carry_their_direction_and_offer_the_tables_output():
    """`-name` is descending; the choices come from the columns and measures
    lists (`data-from`), which the script narrows to their entries."""
    p = ListParam("sort", "Sort", reads="none", options_from=("columns", "measures"), directions=True)
    html = p.render(["-age", "+name"], ParamContext(columns=["name", "age"], calcs=["n"]))
    assert _rows(html.split("<template")[0]) == ["-age", "+name"]
    assert html.count('class="ff-list-dir is-desc"') == 1 and 'title="Ascending — click for descending"' in html
    assert '<span class="ff-list-name">age</span>' in html          # the name, not its sign
    assert 'data-from="columns measures"' in html
    assert p.parse(FakeForm(single={"sort": "-age, +name"})) == ["-age", "+name"]


def test_a_list_holding_every_choice_has_no_plus():
    """Nothing left to add, no + (the script keeps it so as the list changes)."""
    p = ListParam("columns", "Columns", reads="columns")
    ctx = ParamContext(columns=["name", "zone"])
    assert '<details class="ff-colpick ff-list-add" hidden>' in p.render(["zone", "name"], ctx)
    assert '<details class="ff-colpick ff-list-add">' in p.render(["zone"], ctx)
    # Sort's choices follow its siblings, which only the page knows: the script decides.
    sort = ListParam("sort", "Sort", reads="none", options_from=("columns",), directions=True)
    assert '<details class="ff-colpick ff-list-add">' in sort.render(["-name", "zone"], ctx)
