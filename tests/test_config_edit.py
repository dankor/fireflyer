"""Tests for the surgical chart-config edit (build form / emit / replace / apply)."""

import re

import pytest
import yaml

import fireflyer as ff
from fireflyer import config_edit as ce


class FakeForm:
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


def _doc(orders_parquet: str) -> str:
    # Includes comments + two charts so we can prove non-target content survives.
    # The number chart uses a default (count) calc — no calc key needed.
    return f"""name: Test dashboard

charts:
  revenue:
    type: number
    dataset: {orders_parquet}
    title: Revenue        # a comment inside the block

  by_status:              # sibling — must stay byte-for-byte
    type: pie
    dataset: {orders_parquet}
    title: By status
    column: status

layout:
  - ["@20", "revenue:1", "by_status:1"]
"""


def test_build_form_lists_params(orders_parquet):
    html = ce.build_form(_doc(orders_parquet), "revenue")
    assert 'name="calc"' in html      # calc widget
    assert "ff-filter-add" in html       # filter builder
    assert 'data-cid="revenue"' in html


def test_filter_field_scans_share_one_open_only_for_one_request(orders_parquet, monkeypatch):
    import polars as pl
    opens = []
    original = pl.scan_parquet
    monkeypatch.setattr(pl, "scan_parquet", lambda *a, **kw: (opens.append(a[0]), original(*a, **kw))[1])
    for _ in range(2):
        before = len(opens)
        html = ce.filter_fields_for(_doc(orders_parquet), orders_parquet, column="amount", op="between")
        assert "ff-numrange" in html
        assert len(opens) - before == 1


def test_a_chart_form_opens_its_dataset_once(orders_parquet, monkeypatch):
    import polars as pl
    opens = []
    original = pl.scan_parquet
    monkeypatch.setattr(pl, "scan_parquet", lambda *a, **kw: (opens.append(a[0]), original(*a, **kw))[1])
    ce.build_form(_doc(orders_parquet), "revenue")
    assert opens == [orders_parquet]


def test_editor_yaml_cache_isolated_and_invalidated_by_edits():
    first = ce._load("name: Original\ncalcs: {orders: {amount: {formula: price}}}")
    first["calcs"]["orders"]["amount"]["formula"] = "changed"
    again = ce._load("name: Original\ncalcs: {orders: {amount: {formula: price}}}")
    assert again["calcs"]["orders"]["amount"]["formula"] == "price"
    assert ce._load("name: Edited")["name"] == "Edited"


def test_build_form_lists_dataset_calcs(orders_parquet):
    """The calc dropdown lists the keys defined for the chart's dataset in
    the top-level `calcs:` block."""
    doc = f"""name: Test dashboard
calcs:
  {orders_parquet}:
    revenue_m: {{agg: sum, formula: amount}}
    orders_m: {{agg: count}}
charts:
  kpi: {{type: number, dataset: {orders_parquet}, title: KPI, calc: revenue_m}}
layout:
  - ["@20", "kpi:1"]
"""
    html = ce.build_form(doc, "kpi")
    assert 'value="revenue_m" selected' in html
    assert 'value="orders_m"' in html


def test_build_form_splits_column_calcs_into_the_column_dropdowns(orders_parquet):
    """A column calc is a dimension, so it joins the dataset's real columns in
    the `x`/`y` dropdowns and stays out of the calc dropdown."""
    doc = f"""name: Test dashboard
calcs:
  {orders_parquet}:
    revenue_m: {{agg: sum, formula: amount}}
    order_day: {{formula: 'str2dt(day, YYYY-MM-DD)'}}
charts:
  b: {{type: bar, dataset: {orders_parquet}, title: B, x: order_day, y: status,
      calc: revenue_m}}
layout:
  - ["@20", "b:1"]
"""
    html = ce.build_form(doc, "b")
    x_field = html.split('data-param="x"')[1].split("</div>")[0]
    calc_field = html.split('data-param="calc"')[1].split("</div>")[0]
    assert 'name="x" value="order_day" hidden' in x_field and 'data-column="order_day"' in x_field
    assert "order_day" not in calc_field
    assert 'value="revenue_m" selected' in calc_field


def test_build_form_unknown_chart_raises(orders_parquet):
    with pytest.raises(ce.ConfigEditError, match="unknown chart"):
        ce.build_form(_doc(orders_parquet), "ghost")


def test_build_form_has_type_dropdown_with_all_types(orders_parquet):
    html = ce.build_form(_doc(orders_parquet), "revenue")
    assert "data-type-select" in html
    for t in ("number", "pie", "bar", "map", "table"):
        assert f'value="{t}"' in html


def test_type_dropdown_shows_each_charts_icon(orders_parquet):
    """The picker is a customizable select: every option leads with its chart's
    icon, and `<selectedcontent>` mirrors the picked one into the closed control."""
    from fireflyer.dashboard import CHART_TYPES

    html = ce.build_form(_doc(orders_parquet), "revenue")
    assert "<button><selectedcontent></selectedcontent></button>" in html
    for t, cls in CHART_TYPES.items():
        assert f'value="{t}"' in html
        assert f'>{cls.ICON}<span>{t}</span></option>' in html
    assert 'value="number" selected' in html   # revenue is a number chart


def test_build_form_type_override_switches_fields(orders_parquet):
    """Overriding the type re-renders the fields for that type: switching to pie
    shows pie's own fields (column + centre-total toggle) that number lacks."""
    html = ce.build_form(_doc(orders_parquet), "revenue", type_override="pie")
    assert 'value="pie" selected' in html
    assert 'name="column"' in html             # pie-only grouping column
    assert 'name="total"' in html              # pie-only centre-total toggle
    assert 'name="calc"' in html            # shared calc widget


def test_apply_edit_swaps_chart_type(orders_parquet):
    """Submitting a different `type` rewrites the block with the new type's
    params and drops the old ones."""
    form = FakeForm(
        single={"type": "pie", "dataset": orders_parquet, "title": "Revenue",
                "column": "status", "calc": "", "total": "true"},
        multi={"filter_column": [], "filter_op": [], "filter_values": []},
    )
    new_text = ce.apply_edit(_doc(orders_parquet), "revenue", form)
    block = yaml.safe_load(new_text)["charts"]["revenue"]
    assert block["type"] == "pie"
    assert block["column"] == "status"         # pie's grouping column
    assert "agg" not in block                  # no legacy aggregation key
    # Sibling untouched; whole doc still valid.
    assert "title: By status" in new_text
    ff.Dashboard.from_yaml(new_text)


def test_replace_chart_block_preserves_siblings_and_reparses(orders_parquet):
    text = _doc(orders_parquet)
    form = FakeForm(
        single={"dataset": orders_parquet, "title": "Revenue", "calc": ""},
        multi={"filter_column": ["status"], "filter_op": ["in"],
               "filter_values": ["paid, pending"]},
    )
    new_text = ce.apply_edit(text, "revenue", form)

    # Target block changed.
    cfg = yaml.safe_load(new_text)["charts"]["revenue"]
    assert cfg["filters"] == [{"column": "status", "op": "in", "values": ["paid", "pending"]}]

    # Sibling block untouched, verbatim (comment included).
    assert "by_status:              # sibling — must stay byte-for-byte" in new_text
    assert "title: By status" in new_text
    # Datasets + dashboard preserved.
    assert new_text.startswith("name: Test dashboard\n\ncharts:")
    assert '- ["@20", "revenue:1", "by_status:1"]' in new_text
    # Whole doc still parses as a dashboard.
    ff.Dashboard.from_yaml(new_text)


def test_emit_drops_none_and_empty(orders_parquet):
    """An unset nullable int (map zoom) and an empty filter list emit no key."""
    text = f"""name: Test dashboard
charts:
  m:
    type: map
    dataset: {orders_parquet}
    title: M
    lat: lat
    lng: lng
    grid_size: 16
layout:
  - ["@20", "m:1"]
"""
    form = FakeForm(
        single={"dataset": "o", "title": "M", "lat": "lat", "lng": "lng",
                "grid_size": "20", "zoom": ""},  # zoom blank -> None
        multi={"filter_column": [], "filter_op": [], "filter_values": []},  # no filters
    )
    new_text = ce.apply_edit(text, "m", form)
    block = yaml.safe_load(new_text)["charts"]["m"]
    assert "zoom" not in block           # None dropped
    assert "filters" not in block        # empty list dropped
    assert block["grid_size"] == 20


def test_build_add_form_defaults_and_placement(orders_parquet):
    html = ce.build_add_form(_doc(orders_parquet), "table", "row", "end")
    assert "data-type-select" in html
    assert 'name="add_mode" value="row"' in html
    assert 'name="add_index" value="end"' in html
    assert 'name="dataset"' in html              # dataset field (text) present
    assert ">Add<" in html                       # Add button, not Save


def test_add_chart_new_row_at_end(orders_parquet):
    form = FakeForm(
        single={"type": "pie", "dataset": "orders", "title": "By status",
                "column": "status", "agg": "count", "add_mode": "row", "add_index": "end"},
        multi={"filter_column": [], "filter_op": [], "filter_values": []},
    )
    new_text = ce.add_chart(_doc(orders_parquet), form)
    cfg = yaml.safe_load(new_text)
    # New chart added under charts:, id derived from type.
    assert cfg["charts"]["pie"]["type"] == "pie"
    assert cfg["charts"]["pie"]["column"] == "status"
    # New row appended in the layout.
    assert '"pie:1"' in new_text
    ff.Dashboard.from_yaml(new_text)


def test_add_chart_to_existing_row(orders_parquet):
    form = FakeForm(
        single={"type": "table", "dataset": "orders", "title": "Orders",
                "add_mode": "cell", "add_index": "0"},
        multi={"filter_column": [], "filter_op": [], "filter_values": []},
    )
    new_text = ce.add_chart(_doc(orders_parquet), form)
    # The one dashboard row (revenue + by_status) gained a third cell.
    row = [ln for ln in new_text.splitlines() if '"revenue:1"' in ln][0]
    assert '"table:1"' in row
    ff.Dashboard.from_yaml(new_text)


def test_add_chart_generates_unique_id(orders_parquet):
    """Adding a second chart of a type that already exists gets a suffixed id."""
    form = FakeForm(
        single={"type": "pie", "dataset": "orders", "title": "P", "column": "status",
                "agg": "count", "add_mode": "row", "add_index": "end"},
        multi={"filter_column": [], "filter_op": [], "filter_values": []},
    )
    once = ce.add_chart(_doc(orders_parquet), form)
    twice = ce.add_chart(once, form)
    charts = yaml.safe_load(twice)["charts"]
    assert "pie" in charts and "pie_2" in charts


def test_delete_chart_from_shared_row_keeps_siblings(orders_parquet):
    """Deleting one chart in a two-chart row leaves the other in place."""
    new_text = ce.delete_chart(_doc(orders_parquet), "by_status")
    cfg = yaml.safe_load(new_text)
    assert "by_status" not in cfg["charts"]        # block gone
    assert "revenue" in cfg["charts"]              # sibling kept
    row = [ln for ln in new_text.splitlines() if '"revenue:1"' in ln][0]
    assert "by_status" not in row                  # placement gone
    ff.Dashboard.from_yaml(new_text)


def test_delete_chart_drops_now_empty_row(orders_parquet):
    """A chart that is the only cell in its row takes the row with it."""
    text = f"""name: Test dashboard
charts:
  a: {{type: table, dataset: {orders_parquet}, title: A}}
  b: {{type: pie, dataset: {orders_parquet}, title: B, column: status}}
layout:
  - ["@20", "a:1"]
  - ["@20", "b:1"]
"""
    new_text = ce.delete_chart(text, "a")
    assert '"a:1"' not in new_text
    assert '"b:1"' in new_text                     # other row survives
    assert new_text.count("- [") == 1              # a's row dropped
    ff.Dashboard.from_yaml(new_text)


def test_delete_unknown_chart_raises(orders_parquet):
    with pytest.raises(ce.ConfigEditError, match="unknown chart"):
        ce.delete_chart(_doc(orders_parquet), "ghost")


def test_insert_header_before_row(orders_parquet):
    new_text = ce.insert_layout_item(_doc(orders_parquet), "header", "0")
    lines = [ln.strip() for ln in new_text.splitlines()]
    assert "- New header" in lines
    # It lands above the first row (which holds revenue).
    hi = lines.index("- New header")
    ri = next(i for i, ln in enumerate(lines) if '"revenue:1"' in ln)
    assert hi < ri
    ff.Dashboard.from_yaml(new_text)


def test_insert_separator_at_end(orders_parquet):
    new_text = ce.insert_layout_item(_doc(orders_parquet), "separator", "end")
    assert new_text.rstrip().endswith('- "-"')
    ff.Dashboard.from_yaml(new_text)


def test_insert_unknown_kind_raises(orders_parquet):
    with pytest.raises(ce.ConfigEditError, match="unknown layout item"):
        ce.insert_layout_item(_doc(orders_parquet), "widget", "end")


def _headed_doc(orders_parquet: str) -> str:
    return f"""name: Test dashboard
charts:
  a: {{type: table, dataset: {orders_parquet}, title: A}}
  b: {{type: pie, dataset: {orders_parquet}, title: B, column: status}}
layout:
  - Overview
  - ["@20", "a:1"]
  - Details
  - "-"
  - ["@20", "b:1"]
"""


def test_set_header_text_by_index(orders_parquet):
    text = _headed_doc(orders_parquet)
    out = ce.set_header_text(text, 1, "Line items")   # second header = "Details"
    lines = [ln.strip() for ln in out.splitlines()]
    assert "- Overview" in lines                       # first header untouched
    assert "- Line items" in lines
    assert "- Details" not in lines
    assert '- "-"' in lines                            # separator intact
    ff.Dashboard.from_yaml(out)


def test_set_header_text_quotes_when_unsafe(orders_parquet):
    """A colon would otherwise turn the item into a mapping, so it's quoted."""
    out = ce.set_header_text(_headed_doc(orders_parquet), 0, "Revenue: paid")
    assert '- "Revenue: paid"' in out
    ff.Dashboard.from_yaml(out)


def test_set_header_text_validates(orders_parquet):
    with pytest.raises(ce.ConfigEditError, match="header 9 not found"):
        ce.set_header_text(_headed_doc(orders_parquet), 9, "x")
    with pytest.raises(ce.ConfigEditError, match="cannot be empty"):
        ce.set_header_text(_headed_doc(orders_parquet), 0, "   ")


# _headed_doc layout items, by full-list index:
#   0 Overview (header)  1 [a] (row)  2 Details (header)  3 "-" (sep)  4 [b] (row)
def _item_lines(text: str) -> list[str]:
    di = text.splitlines().index("layout:")
    return [ln.strip() for ln in text.splitlines()[di + 1:] if ln.strip()]


def test_move_layout_item_separator_between_rows(orders_parquet):
    # Separator (item 3) up to before the first row (item 1).
    out = ce.move_layout_item(_headed_doc(orders_parquet), 3, "1")
    items = _item_lines(out)
    assert items.index('- "-"') < items.index('- ["@20", "a:1"]')
    assert items.count('- "-"') == 1
    ff.Dashboard.from_yaml(out)


def test_move_layout_item_header_to_end(orders_parquet):
    # "Overview" (item 0) to the end of the layout.
    out = ce.move_layout_item(_headed_doc(orders_parquet), 0, "end")
    assert _item_lines(out)[-1] == "- Overview"
    ff.Dashboard.from_yaml(out)


def test_move_layout_item_rejects_a_row(orders_parquet):
    with pytest.raises(ce.ConfigEditError, match="only headers and separators"):
        ce.move_layout_item(_headed_doc(orders_parquet), 1, "end")


def test_move_layout_item_out_of_range(orders_parquet):
    with pytest.raises(ce.ConfigEditError, match="layout item 9 not found"):
        ce.move_layout_item(_headed_doc(orders_parquet), 9, "end")


def test_delete_layout_item_header(orders_parquet):
    out = ce.delete_layout_item(_headed_doc(orders_parquet), 2)   # "Details"
    items = _item_lines(out)
    assert "- Details" not in items
    assert "- Overview" in items                              # other header intact
    assert '- "-"' in items                                   # separator intact
    ff.Dashboard.from_yaml(out)


def test_delete_layout_item_separator(orders_parquet):
    out = ce.delete_layout_item(_headed_doc(orders_parquet), 3)   # the "-"
    assert '- "-"' not in _item_lines(out)
    ff.Dashboard.from_yaml(out)


def test_delete_layout_item_rejects_a_row(orders_parquet):
    with pytest.raises(ce.ConfigEditError, match="only headers and separators"):
        ce.delete_layout_item(_headed_doc(orders_parquet), 1)


def _move_doc(orders_parquet: str) -> str:
    return f"""name: Test dashboard
charts:
  a: {{type: table, dataset: {orders_parquet}, title: A}}
  b: {{type: pie, dataset: {orders_parquet}, title: B, column: status}}
  c: {{type: number, dataset: {orders_parquet}, title: C}}
layout:
  - ["@20", "a:3", "b:2"]
  - ["@20", "c:1"]
"""


def test_move_reorder_within_row(orders_parquet):
    out = ce.move_placement(_move_doc(orders_parquet), "b", "a", "before")
    row = [ln for ln in out.splitlines() if "@20" in ln][0]
    assert row.strip() == '- ["@20", "b:1", "a:3"]'   # b moved ahead of a, re-inserted at :1
    ff.Dashboard.from_yaml(out)


def test_move_across_rows_drops_empty_source(orders_parquet):
    out = ce.move_placement(_move_doc(orders_parquet), "c", "a", "after")
    rows = [ln.strip() for ln in out.splitlines() if "@20" in ln]
    # c joined row 0 (row 1 gone) as :1; a and b keep their own widths.
    assert rows == ['- ["@20", "a:3", "c:1", "b:2"]']
    ff.Dashboard.from_yaml(out)


def test_move_noop_and_unknown(orders_parquet):
    doc = _move_doc(orders_parquet)
    assert ce.move_placement(doc, "a", "a", "before") == doc      # onto itself
    with pytest.raises(ce.ConfigEditError, match="not in the layout"):
        ce.move_placement(doc, "ghost", "a", "before")


def test_move_to_new_row_between_rows(orders_parquet):
    """Drop into the gap before row 1: b leaves row 0 into its own row there."""
    out = ce.move_to_new_row(_move_doc(orders_parquet), "b", "1")
    rows = [ln.strip() for ln in out.splitlines() if "@" in ln]
    assert rows == ['- ["@20", "a:3"]', '- ["@30", "b:1"]', '- ["@20", "c:1"]']
    ff.Dashboard.from_yaml(out)


def test_move_to_new_row_at_end(orders_parquet):
    out = ce.move_to_new_row(_move_doc(orders_parquet), "a", "end")
    rows = [ln.strip() for ln in out.splitlines() if "@" in ln]
    assert rows[0] == '- ["@20", "b:2"]'       # a left row 0
    assert rows[-1] == '- ["@30", "a:1"]'       # new lone row (width irrelevant)
    ff.Dashboard.from_yaml(out)


def test_move_to_new_row_unknown(orders_parquet):
    with pytest.raises(ce.ConfigEditError, match="not in the layout"):
        ce.move_to_new_row(_move_doc(orders_parquet), "ghost", "end")


def _merge_doc(orders_parquet: str) -> str:
    # `status` spans the first two rows: sized in row 1, repeated bare below.
    return f"""name: Test dashboard
charts:
  orders: {{type: table, dataset: {orders_parquet}, title: O}}
  by_day: {{type: bar, dataset: {orders_parquet}, title: D, x: day, y: status}}
  status: {{type: pie, dataset: {orders_parquet}, title: S, column: status}}
  kpi: {{type: number, dataset: {orders_parquet}, title: K}}
layout:
  - ["@40", "orders:3", "status:2"]
  - ["@30", "by_day", "status"]
  - ["@20", "kpi:1"]
"""


def test_move_next_to_spanning_chart_adopts(orders_parquet):
    """Next to the spanning chart (`status`) the newcomer adopts the span:
    `kpi:1` in the first row, bare `kpi` in the sibling so it inherits and spans."""
    out = ce.move_placement(_merge_doc(orders_parquet), "kpi", "status", "before")
    rows = [ln.strip() for ln in out.splitlines() if "@" in ln]
    assert rows == ['- ["@40", "orders:3", "kpi:1", "status:2"]',
                    '- ["@30", "by_day", "kpi", "status"]']
    assert "grid-row: 1 / span 2" in ff.Dashboard.from_yaml(out).to_html()


def test_move_next_to_merge_member_single_row(orders_parquet):
    """Next to a single-row cell (`orders`), the chart lands in that one row only.
    No spacer — the sibling's `by_day` fills and column-spans the leftover, so
    `status` keeps spanning."""
    out = ce.move_placement(_merge_doc(orders_parquet), "kpi", "orders", "after")
    rows = [ln.strip() for ln in out.splitlines() if "@" in ln]
    assert rows == ['- ["@40", "orders:3", "kpi:1", "status:2"]',
                    '- ["@30", "by_day", "status"]']
    assert "grid-row: 1 / span 2" in ff.Dashboard.from_yaml(out).to_html()


def test_move_merge_member_out_dissolves_span(orders_parquet):
    """Moving a chart out of a merge group (its removal would misalign the
    spanning chart) repairs the layout: the span collapses to its fuller row and
    the result stays valid."""
    out = ce.move_to_new_row(_merge_doc(orders_parquet), "orders", "end")
    rows = [ln.strip() for ln in out.splitlines() if "@" in ln]
    # status keeps its fuller row (with by_day); orders becomes its own row.
    assert '- ["@30", "by_day", "status"]' in rows
    assert '- ["@30", "orders:1"]' in rows
    assert not any("orders" in r and "status" in r for r in rows)
    ff.Dashboard.from_yaml(out)


def test_move_span_across_two_rows(orders_parquet):
    """`move_span` places the chart spanning a row and the row directly below:
    `src:1` in the top row, bare `src` below so it inherits and spans."""
    doc = f"""name: Test dashboard
charts:
  orders: {{type: table, dataset: {orders_parquet}, title: O}}
  by_day: {{type: bar, dataset: {orders_parquet}, title: D, x: day, y: status}}
  status: {{type: pie, dataset: {orders_parquet}, title: S, column: status}}
layout:
  - ["@40", "orders"]
  - ["@30", "by_day"]
  - ["@20", "status:3"]
"""
    out = ce.move_span(doc, "status", "orders", "after")
    rows = [ln.strip() for ln in out.splitlines() if "@" in ln]
    # keeps the chart's own width (3), not reset to 1; bare below so it spans
    assert rows == ['- ["@40", "orders", "status:3"]', '- ["@30", "by_day", "status"]']
    assert "grid-row: 1 / span 2" in ff.Dashboard.from_yaml(out).to_html()


def test_move_span_onto_merged_chart_extends_to_three_rows(orders_parquet):
    """Merging onto a chart that already spans 2 rows makes the moved chart span
    that whole span + 1 row below (rows 1-3)."""
    doc = f"""name: Test dashboard
charts:
  orders: {{type: table, dataset: {orders_parquet}, title: O}}
  by_day: {{type: bar, dataset: {orders_parquet}, title: D, x: day, y: status}}
  status: {{type: pie, dataset: {orders_parquet}, title: S, column: status}}
  density: {{type: table, dataset: {orders_parquet}, title: De}}
  kpi: {{type: number, dataset: {orders_parquet}, title: K}}
layout:
  - ["@20", "orders", "status"]
  - ["@20", "by_day", "status"]
  - ["@20", "density"]
  - ["@20", "kpi"]
"""
    out = ce.move_span(doc, "kpi", "status", "after")
    rows = [ln.strip() for ln in out.splitlines() if "@" in ln]
    assert rows == ['- ["@20", "orders", "status", "kpi:1"]',
                    '- ["@20", "by_day", "status", "kpi"]',
                    '- ["@20", "density", "kpi"]']
    html = ff.Dashboard.from_yaml(out).to_html()
    assert "grid-row: 1 / span 2" in html   # status spans 2
    assert "grid-row: 1 / span 3" in html   # kpi spans 3


def test_merge_down_extends_own_span(orders_parquet):
    """`merge_down` grows a chart's own span down one row: a single-row chart
    becomes a 2-row line; a 2-row line becomes 3."""
    doc = f"""name: Test dashboard
charts:
  orders: {{type: table, dataset: {orders_parquet}, title: O}}
  status: {{type: pie, dataset: {orders_parquet}, title: S, column: status}}
  byday: {{type: bar, dataset: {orders_parquet}, title: D, x: day, y: status}}
layout:
  - ["@20", "orders", "status"]
  - ["@20", "byday"]
"""
    out = ce.merge_down(doc, "orders")
    rows = [ln.strip() for ln in out.splitlines() if "@" in ln]
    assert rows == ['- ["@20", "orders", "status"]', '- ["@20", "orders", "byday"]']
    assert "grid-row: 1 / span 2" in ff.Dashboard.from_yaml(out).to_html()


def test_merge_down_no_row_below_errors(orders_parquet):
    doc = f"""name: Test dashboard
charts:
  orders: {{type: table, dataset: {orders_parquet}, title: O}}
layout:
  - ["@20", "orders"]
"""
    with pytest.raises(ce.ConfigEditError, match="no row below"):
        ce.merge_down(doc, "orders")


def test_move_span_no_row_below_is_single_insert(orders_parquet):
    """With no adjacent row below the target, span degrades to a single insert."""
    doc = f"""name: Test dashboard
charts:
  orders: {{type: table, dataset: {orders_parquet}, title: O}}
  status: {{type: pie, dataset: {orders_parquet}, title: S, column: status}}
layout:
  - ["@40", "status:1"]
  - ["@30", "orders"]
"""
    out = ce.move_span(doc, "status", "orders", "before")
    rows = [ln.strip() for ln in out.splitlines() if "@" in ln]
    assert rows == ['- ["@30", "status:1", "orders"]']
    ff.Dashboard.from_yaml(out)


def test_resize_columns_owner_row(orders_parquet):
    """Dragging the boundary of a merge group rewrites the owner row's widths and
    keeps the spanning chart bare below."""
    out = ce.resize_columns(_merge_doc(orders_parquet), [0, 1], [1, 1])
    rows = [ln.strip() for ln in out.splitlines() if "@" in ln]
    assert rows[0] == '- ["@40", "orders:1", "status:1"]'
    assert rows[1] == '- ["@30", "by_day:1", "status"]'   # status stays bare
    ff.Dashboard.from_yaml(out)


def test_resize_columns_from_inherited_row(orders_parquet):
    """Resizing a boundary owned by a lower (inherited) row updates that row's
    cells only, leaving the first row's sizes and the span intact."""
    doc = f"""name: Test dashboard
charts:
  a: {{type: table, dataset: {orders_parquet}, title: A}}
  x: {{type: table, dataset: {orders_parquet}, title: X}}
  y: {{type: table, dataset: {orders_parquet}, title: Y}}
  pie: {{type: pie, dataset: {orders_parquet}, title: P, column: status}}
layout:
  - ["@20", "a", "pie"]
  - ["@20", "x", "y", "pie"]
"""
    out = ce.resize_columns(doc, [0, 1], [1.5, 0.5, 2])
    rows = [ln.strip() for ln in out.splitlines() if "@" in ln]
    assert rows[0] == '- ["@20", "a:2", "pie:2"]'          # first row unchanged shape
    assert rows[1] == '- ["@20", "x:1.5", "y:0.5", "pie"]'  # x/y resized, pie bare
    assert "grid-template-columns: 1.5fr 0.5fr 2fr" in ff.Dashboard.from_yaml(out).to_html()


def test_resize_columns_in_tabbed_dashboard(orders_parquet):
    """Row ordinals are global across tabs, so a column drag on a *tabbed*
    dashboard must still find its group. It previously searched flat `.items`
    only (empty when tabbed), silently no-op'd, and the drag snapped back."""
    doc = f"""name: Test dashboard
charts:
  a: {{type: table, dataset: {orders_parquet}, title: A}}
  b: {{type: table, dataset: {orders_parquet}, title: B}}
  c: {{type: table, dataset: {orders_parquet}, title: C}}
  d: {{type: table, dataset: {orders_parquet}, title: D}}
layout:
  Overview:
    - ["@22", "a", "b", "c"]
  More:
    - ["@30", "d"]
"""
    out = ce.resize_columns(doc, [0], [10, 57, 33])
    rows = [ln.strip() for ln in out.splitlines() if '"@' in ln]
    assert rows[0] == '- ["@22", "a:10", "b:57", "c:33"]'  # widths actually applied
    ff.Dashboard.from_yaml(out)


def test_apply_edit_invalid_value_raises(orders_parquet):
    """A dangling calc reference surfaces as a DashboardError (the whole doc
    is validated after the surgical edit)."""
    text = _doc(orders_parquet)
    form = FakeForm(
        single={"dataset": orders_parquet, "title": "Revenue", "calc": "missing"},
        multi={"filter_column": [], "filter_op": [], "filter_values": []},
    )
    with pytest.raises(ff.DashboardError, match="unknown calc"):
        ce.apply_edit(text, "revenue", form)


# --- filter value picker ------------------------------------------------------


def test_the_builder_lists_an_existing_filters_values_to_tick(orders_parquet):
    doc = _doc(orders_parquet).replace(
        "  revenue:\n    type: number\n",
        "  revenue:\n    type: number\n    filters: [{column: status, op: in, values: [paid]}]\n",
    )
    html = ce.build_form(doc, "revenue")
    assert 'value="paid" checked' in html
    assert 'value="pending">' in html and 'value="cancelled">' in html


def test_switching_column_refetches_its_values_and_drops_the_old_ones(orders_parquet):
    html = ce.filter_fields_for(
        _doc(orders_parquet), orders_parquet, column="status", op="ni", values=["42"]
    )
    assert re.findall(r'name="filter_value" value="([^"]+)"', html) == [
        "cancelled", "paid", "pending",
    ]
    assert "checked" not in html            # `42` belonged to the previous column


def test_a_column_with_many_values_lists_a_page_and_offers_search(orders_parquet, monkeypatch):
    """Too many to list is no reason to fall back to typing: the first page
    shows, a note says there's more, and the search box narrows it."""
    monkeypatch.setattr(ce, "VALUE_LIST_LIMIT", 2)
    html = ce.filter_fields_for(_doc(orders_parquet), orders_parquet, column="status")
    assert re.findall(r'name="filter_value" value="([^"]+)"', html) == ["cancelled", "paid"]
    assert "more values — search to narrow" in html
    assert 'name="filter_q"' in html and 'name="filter_values"' not in html


def test_a_search_narrows_the_list_but_keeps_what_is_ticked(orders_parquet):
    """Case-insensitive substring; ticked values stay, ticked, matching or not."""
    html = ce.filter_values_for(
        _doc(orders_parquet), orders_parquet, "status", query="PEN", selected=["paid"]
    )
    assert re.findall(r'name="filter_value" value="([^"]+)"( checked)?', html) == [
        ("paid", " checked"), ("pending", ""),
    ]
    none = ce.filter_values_for(_doc(orders_parquet), orders_parquet, "status", query="zzz")
    assert "no matches" in none


def test_a_ticked_value_past_the_first_page_survives_an_op_change(orders_parquet, monkeypatch):
    """Whether a ticked value belongs to the column is asked of the data, not of
    the page the picker happens to list."""
    monkeypatch.setattr(ce, "VALUE_LIST_LIMIT", 1)               # lists only "cancelled"
    html = ce.filter_fields_for(
        _doc(orders_parquet), orders_parquet, column="status", op="ni", values=["pending"]
    )
    assert 'value="pending" checked' in html


def test_a_calc_relabelling_a_column_is_listed_once(orders_parquet):
    """A column calc may share a raw column's name; the picker offers it once."""
    doc = _doc(orders_parquet).replace(
        "charts:", f"calcs:\n  {orders_parquet}:\n    status: {{name: Order status, formula: status}}\n\ncharts:", 1
    )
    html = ce.filter_fields_for(doc, orders_parquet, column="status")
    assert html.count('data-column="status"') == 1


def test_values_sort_by_the_columns_own_type(orders_parquet):
    """As text `10` sorts before `2`; a number column lists in number order."""
    html = ce.filter_fields_for(_doc(orders_parquet), orders_parquet, column="amount")
    listed = [int(v) for v in re.findall(r'name="filter_value" value="([^"]+)"', html)]
    assert listed == sorted(listed) and len(listed) > 1


# --- the end of a tab is its own gap --------------------------------------------

_TABBED = """name: T
charts:
  a: {type: table, dataset: orders.parquet, title: A}
  b: {type: table, dataset: orders.parquet, title: B}
  c: {type: table, dataset: orders.parquet, title: C}
layout:
  "One":
    - ["@30", "a:1"]
    - ["@35", "b:1"]
  "Two":
    - ["@30", "c:1"]
"""


def test_moving_to_the_end_of_a_tab_stays_in_that_tab():
    """Below tab One's last row is `after:1` — not 2, which is the top of tab
    Two, under its key: that's where the row used to land."""
    from fireflyer import config_edit

    out = config_edit.move_to_new_row(_TABBED, "a", "after:1")
    one = out[out.index('"One":'):out.index('"Two":')]
    two = out[out.index('"Two":'):]
    assert one.index('"b:1"') < one.index('"a:1"') and '"a:1"' not in two
    # The plain index still means the top of the tab it names.
    out = config_edit.move_to_new_row(_TABBED, "a", "2")
    two = out[out.index('"Two":'):]
    assert two.index('"a:1"') < two.index('"c:1"')


def test_inserting_at_the_end_of_a_tab_stays_in_that_tab():
    from fireflyer import config_edit

    out = config_edit.insert_layout_item(_TABBED, "separator", "after:1")
    assert '"-"' in out[out.index('"One":'):out.index('"Two":')]


_THREE_TABS = """name: T
charts:
  a: {type: table, dataset: orders.parquet, title: A}
  b: {type: table, dataset: orders.parquet, title: B}
  c: {type: table, dataset: orders.parquet, title: C}
layout:
  "One":
    - ["@30", "a:1"]   # a's row

  "Two":
    - ["@30", "b:1"]

  "Three":
    - ["@30", "c:1"]

datasets: {}
"""


def _tab_order(text):
    return [t.name for t in ff.Dashboard.from_yaml(text.replace("datasets: {}\n", "")).tabs]


def test_reordering_a_tab_moves_it_with_its_rows():
    out = ce.reorder_tab(_THREE_TABS, 0, 2)            # One between Two and Three
    assert _tab_order(out) == ["Two", "One", "Three"]
    assert '  "One":\n    - ["@30", "a:1"]   # a\'s row\n\n  "Three":' in out
    assert out.endswith('    - ["@30", "c:1"]\n\ndatasets: {}\n')


def test_a_tab_can_go_first_or_last():
    assert _tab_order(ce.reorder_tab(_THREE_TABS, 2, 0)) == ["Three", "One", "Two"]
    assert _tab_order(ce.reorder_tab(_THREE_TABS, 0, 3)) == ["Two", "Three", "One"]


def test_dropping_a_tab_beside_itself_changes_nothing():
    assert ce.reorder_tab(_THREE_TABS, 1, 1) == _THREE_TABS
    assert ce.reorder_tab(_THREE_TABS, 1, 2) == _THREE_TABS


# --- a new dashboard's first items --------------------------------------------------


_NEW = 'name: "Fresh"\n\ndatasets: {}\n\ncharts: {}\n\nlayout: []\n'


def test_a_new_dashboards_first_chart_can_be_added():
    """A new dashboard starts `charts: {}` / `layout: []` — the add form's first
    chart went nowhere ("no `charts:` section")."""
    from fireflyer.config_edit import add_chart
    from fireflyer.dashboard import Dashboard

    from starlette.datastructures import FormData

    form = FormData({"type": "table", "dataset": "orders", "title": "Orders", "add_mode": "row", "add_index": "end"})
    for new in (_NEW, _NEW.replace("\n", "\r\n")):         # as a browser's form sends it
        text = add_chart(new, form)
        dash = Dashboard.from_yaml(text)
        assert list(dash.chart_configs) == ["table"]
        assert "charts: {}" not in text and "layout: []" not in text


def test_a_new_dashboards_first_header_can_be_inserted():
    from fireflyer.config_edit import insert_layout_item

    text = insert_layout_item(_NEW, "header", "end")
    assert "layout:\n" in text and "New header" in text


def test_the_add_form_lists_a_typed_datasets_calcs(orders_parquet):
    """Adding a chart, the form is rebuilt once a dataset is typed, so a calc
    can be picked — before, the calc list of a new pie was empty."""
    from fireflyer.config_edit import build_add_form

    text = f"name: x\ncalcs:\n  {orders_parquet}:\n    n: {{agg: count}}\ncharts: {{}}\nlayout: []\n"
    blank = build_add_form(text, "pie", "row", "end")
    assert '<select class="ff-input" name="calc"></select>' in blank
    typed = build_add_form(text, "pie", "row", "end", dataset=orders_parquet, title="By status")
    assert 'value="n"' in typed and 'value="By status"' in typed and 'data-column="status"' in typed


def test_the_edit_form_shows_a_left_out_key_as_the_charts_default(orders_parquet):
    """A pie's `total` defaults on; with no `total:` in the YAML the form showed
    it off, and saving it switched the pie's total off."""
    from fireflyer.config_edit import build_form

    text = (f"name: x\ncalcs:\n  {orders_parquet}:\n    n: {{agg: count}}\n"
            f"charts:\n  p: {{type: pie, dataset: {orders_parquet}, calc: n, column: status, title: P}}\n"
            'layout:\n  - ["@30", "p"]\n')
    html = build_form(text, "p")
    total = html[html.index('data-param="total"'):]
    assert "checked" in total[:total.index("</div>")]


def test_the_add_form_title_follows_the_type_unless_typed():
    from fireflyer.config_edit import build_add_form

    text = "name: x\ncharts: {}\nlayout: []\n"
    assert 'name="title" value="Pie"' in build_add_form(text, "pie", "row", "end", title="Table")
    assert 'name="title" value="Sales"' in build_add_form(text, "pie", "row", "end", title="Sales")


# --- comments survive the editor's edits ---------------------------------------------


def _commented(ds):
    return f'''name: Sales  # the name
description: Orders by status  # what it is for
calcs:  # counts
  {ds}:
    n: {{agg: count, name: Orders}}  # one per order
charts:
  # the pie
  byStatus:  # pie chart
    type: pie  # a pie
    dataset: {ds}
    title: By status  # shown on top
    description: Orders per status  # under the title
    column: status
    calc: n
  rows: {{type: table, dataset: {ds}, title: Rows}}  # every order
layout:  # one row
  - ["@40", "byStatus", "rows"]  # side by side
  - Notes  # a header
'''


def _comments(text):
    return [line.split("#", 1)[1].strip() for line in text.splitlines() if "#" in line]


def test_editing_a_chart_keeps_the_comments_of_its_lines(orders_parquet):
    """The form re-writes the chart's block: its comments come back on the
    lines that are still there, whatever their values became."""
    from starlette.datastructures import FormData

    from fireflyer.config_edit import apply_edit

    text = _commented(orders_parquet)
    form = FormData([("type", "pie"), ("dataset", orders_parquet), ("title", "Orders by status"),
                     ("description", "How many in each"), ("column", "status"), ("calc", "n"), ("total", "true")])
    out = apply_edit(text, "byStatus", form)
    assert _comments(out) == _comments(text)
    assert "  title: Orders by status  # shown on top" in out
    assert "  description: How many in each  # under the title" in out


def test_layout_edits_keep_their_lines_comments(orders_parquet):
    from fireflyer.config_edit import move_placement, resize_columns, set_header_text

    text = _commented(orders_parquet)
    for out in (
        set_header_text(text, 0, "More notes"),
        move_placement(text, "rows", "byStatus", "before"),
        resize_columns(text, [0], [2, 1]),
    ):
        assert _comments(out) == _comments(text)


def test_deleting_a_chart_takes_only_its_own_comments(orders_parquet):
    from fireflyer.config_edit import delete_chart

    text = _commented(orders_parquet)
    assert [c for c in _comments(text) if c not in _comments(delete_chart(text, "rows"))] == ["every order"]


def test_a_comment_on_a_section_key_doesnt_hide_the_section():
    """`layout:  # …` read as no layout at all — every layout edit failed."""
    from fireflyer.config_edit import insert_layout_item

    text = 'name: x\ncharts: {}  # none yet\nlayout:  # rows\n  - Notes\n'
    assert "New header" in insert_layout_item(text, "header", "end")


def test_saving_a_calc_keeps_the_calcs_comments(orders_parquet):
    from fireflyer.calcs_edit import upsert_calc

    text = _commented(orders_parquet)
    out = upsert_calc(text, orders_parquet, "m", {"agg": "count"})
    assert _comments(out) == _comments(text)


def test_a_hash_inside_quotes_isnt_a_comment():
    from fireflyer.config_edit import keep_comments

    old = '  a:\n    title: "No. #1"  # real\n'
    new = '  a:\n    title: "No. #2"\n'
    assert keep_comments(old, new) == '  a:\n    title: "No. #2"  # real\n'


def test_edited_chart_is_what_save_or_add_would_make(orders_parquet):
    """The preview's source: the edited chart's YAML and id, or a new one's."""
    doc = _doc(orders_parquet)
    edit = FakeForm(single={"type": "number", "dataset": orders_parquet, "title": "Takings"})
    text, cid = ce.edited_chart(doc, edit, "revenue")
    assert (text, cid) == (ce.apply_edit(doc, "revenue", edit), "revenue")

    add = FakeForm(single={"type": "pie", "dataset": orders_parquet, "title": "P", "column": "status",
                           "add_mode": "row", "add_index": "end"})
    text, cid = ce.edited_chart(doc, add)
    assert cid == "pie" and yaml.safe_load(text)["charts"][cid]["title"] == "P"


def test_both_modal_forms_carry_the_preview_outside_the_form(orders_parquet):
    """After `</form>`: the preview's chart has fields of its own (a table's
    search, the filter panel's), which Save mustn't post."""
    for html in (ce.build_form(_doc(orders_parquet), "revenue"),
                 ce.build_add_form(_doc(orders_parquet), "table", "row", "end")):
        assert html.endswith('</form><div class="ff-modal-preview" aria-label="Preview"></div>')
