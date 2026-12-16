"""Switches: tabs inside the layout — a mapping item of a layout list (tab name
-> layout list), at any depth. Covers parsing, the render (the open tab only,
numbering, the open state, coloured tabs, the marked chart), the page's routes
and the editor's line edits."""

import re

import pytest
from fastapi.testclient import TestClient

import fireflyer as ff
from fireflyer import config_edit as ce
from fireflyer.dashboard import DashboardError, open_text, parse_open
from fireflyer.web.app import _url_with_state, app


def _yaml(orders_parquet: str) -> str:
    return f"""name: Switches
charts:
  a: {{type: table, dataset: {orders_parquet}, title: A}}
  b: {{type: pie, dataset: {orders_parquet}, title: B, column: status}}
  c: {{type: table, dataset: {orders_parquet}, title: C}}
layout:
  - ["@20", "a"]
  - Pies:
      - ["@30", "b"]
    Tables:
      - Inner:
          - ["@30", "c"]
        Empty: []
  - Notes
"""


def _layout(text: str) -> str:
    return text[text.index("layout:"):]


def _befores(html: str) -> list[str]:
    return re.findall(r'class="fireflyer-add-row" data-before="([^"]*)"', html)


def _cells(html: str) -> list[str]:
    return re.findall(r'"cid": "([^"]+)"', html)


# --- parsing -----------------------------------------------------------------


def test_a_mapping_item_is_a_switch(orders_parquet):
    d = ff.Dashboard.from_yaml(_yaml(orders_parquet))
    switch = d.items[1]
    assert [t.name for t in switch.tabs] == ["Pies", "Tables"]
    inner = switch.tabs[1].items[0]
    assert [t.name for t in inner.tabs] == ["Inner", "Empty"]
    assert inner.tabs[1].items == []
    assert (switch.index, inner.index) == (0, 1)


def test_rows_are_numbered_through_switches(orders_parquet):
    d = ff.Dashboard.from_yaml(_yaml(orders_parquet))
    assert [o for g in d.row_groups() for o, _ in g.tracks] == [0, 1, 2]


def test_a_chart_in_two_tabs_fails(orders_parquet):
    text = _yaml(orders_parquet).replace('["@30", "c"]', '["@30", "b"]')
    with pytest.raises(DashboardError, match="used more than once"):
        ff.Dashboard.from_yaml(text)


@pytest.mark.parametrize("layout", [
    "  - A:\n      - ['@20', 'a']\n    A:\n      - ['@20', 'b']\n",
    "  X:\n    - ['@20', 'a']\n  X:\n    - ['@20', 'b']\n",
])
def test_a_repeated_tab_name_fails(orders_parquet, layout):
    text = _yaml(orders_parquet)
    text = text[:text.index("layout:")] + "layout:\n" + layout
    with pytest.raises(DashboardError, match="the tab 'A' is there more than once|the tab 'X'"):
        ff.Dashboard.from_yaml(text)


def test_a_repeated_key_elsewhere_is_not_checked(orders_parquet):
    text = _yaml(orders_parquet).replace("name: Switches\n", "name: Switches\ndescription: one\n")
    ff.Dashboard.from_yaml(text)


# --- the open state ------------------------------------------------------------


def test_open_state_encodes_names():
    assert open_text(["Detail", "By status", "a#b"]) == "#Detail#By%20status#a%23b"
    assert parse_open("#Detail#By%20status#a%23b") == ["Detail", "By status", "a#b"]


def test_the_first_tab_is_open_with_no_name(orders_parquet):
    d = ff.Dashboard.from_yaml(_yaml(orders_parquet))
    assert d.switch_tab("", 0, 1) == "#Tables"
    assert d.switch_tab("#Tables#Empty", 0, 0) == "#Empty"
    assert d.switch_tab("#Tables", 1, 1) == "#Tables#Empty"


def test_the_dashboard_tab_comes_from_the_names_on_a_first_render(orders_parquet):
    text = _yaml(orders_parquet)
    text = text[:text.index("layout:")] + "layout:\n  One:\n    - ['@20', 'a']\n  Two:\n    - ['@20', 'b']\n"
    d = ff.Dashboard.from_yaml(text)
    assert d.open_state(None, "#Two") == (1, "#Two")
    assert d.open_state(0, "#Two") == (0, "")          # a click on tab One
    assert d.open_state(None, "#Nothing") == (0, "#Nothing")


# --- render -----------------------------------------------------------------


def test_only_the_open_tab_renders(orders_parquet):
    d = ff.Dashboard.from_yaml(_yaml(orders_parquet))
    assert _cells(d.render_skeleton()) == ["a", "b"]
    assert _cells(d.render_skeleton(open="#Tables")) == ["a", "c"]


def test_gaps_are_numbered_as_the_yaml_items(orders_parquet):
    """Items: 0 a, 1 the switch, 2 b, 3 the inner switch, 4 c, 5 Notes."""
    d = ff.Dashboard.from_yaml(_yaml(orders_parquet))
    html = d.render_skeleton(editing=True, open="#Tables")
    assert _befores(html) == ["0", "1", "3", "4", "after:4", "after:3", "5", "end"]
    html = d.render_skeleton(editing=True, open="#Tables#Empty")
    assert "in:3:1" in _befores(html)


def test_the_hidden_input_holds_the_open_tabs(orders_parquet):
    d = ff.Dashboard.from_yaml(_yaml(orders_parquet))
    html = d.render_skeleton(open="#Tables")
    assert '<input type="hidden" name="open" value="#Tables">' in html


def test_a_tab_with_a_hidden_chart_that_filters_is_coloured(orders_parquet):
    d = ff.Dashboard.from_yaml(_yaml(orders_parquet))
    html = d.render_skeleton(cf_tokens=["b|status=paid"], open="#Tables")
    assert re.search(r'class="fireflyer-switch-tab is-flagged"[^>]*data-tab-name="Pies"', html)
    # On the screen, its tab is not coloured; its cell is marked.
    html = d.render_skeleton(cf_tokens=["b|status=paid"])
    assert not re.search(r'class="[^"]*is-flagged', html)
    assert 'fireflyer-cell-loading is-filtering' in html


def test_a_dashboard_tab_is_coloured_too(orders_parquet):
    text = _yaml(orders_parquet)
    text = text[:text.index("layout:")] + "layout:\n  One:\n    - ['@20', 'a']\n  Two:\n    - ['@20', 'b']\n"
    d = ff.Dashboard.from_yaml(text)
    html = d.render_skeleton(cf_tokens=["b|status=paid"], active_tab=0)
    assert re.search(r'class="fireflyer-tab is-flagged"[^>]*>Two<', html)


def test_the_cell_of_a_chart_that_filters_is_marked(orders_parquet):
    d = ff.Dashboard.from_yaml(_yaml(orders_parquet))
    assert "is-filtering" in d.render_cell("b", cf_tokens=["b|status=paid"])
    assert "is-filtering" not in d.render_cell("a", cf_tokens=["b|status=paid"])


def test_one_switch_alone(orders_parquet):
    d = ff.Dashboard.from_yaml(_yaml(orders_parquet))
    html = d.render_skeleton(open="#Tables", only_switch=1)
    assert html.startswith('<div class="fireflyer-switch" data-switch="1"')
    assert _cells(html) == ["c"]
    assert "<style>" not in html


def test_to_html_shows_the_first_tab(orders_parquet):
    html = ff.Dashboard.from_yaml(_yaml(orders_parquet)).to_html()
    assert 'class="fireflyer-switch-tab is-active">Pies<' in html
    assert "<script>" in html


# --- routes -------------------------------------------------------------------


def test_url_keeps_or_sets_the_open_tabs():
    assert _url_with_state("http://x/d/a?f=1#Two", ["t|c=1"], "t").endswith("#Two")
    assert _url_with_state("http://x/d/a?f=1#Two", None, open="#One#Pie") == "/d/a?f=1#One#Pie"
    assert _url_with_state("http://x/d/a#Two", None, open="") == "/d/a"


def test_a_click_on_a_switch_tab_renders_that_switch(orders_parquet):
    client = TestClient(app)
    r = client.post("/dashboard/switch", data={
        "yaml_text": _yaml(orders_parquet), "open": "", "switch": 0, "tab": 1,
    }, headers={"HX-Current-URL": "http://x/d/demo/s?f=abc"})
    assert r.headers["HX-Replace-Url"] == "/d/demo/s?f=abc#Tables"
    assert r.text.startswith('<div class="fireflyer-switch" data-switch="0"')
    assert 'id="ff-open-state" hx-swap-oob="true"' in r.text
    assert _cells(r.text) == ["c"]


def test_execute_opens_the_named_tabs(orders_parquet):
    client = TestClient(app)
    r = client.post("/execute?open=%23Tables", content=_yaml(orders_parquet),
                    headers={"Content-Type": "application/yaml"}).json()
    assert r["open"] == "#Tables"
    assert _cells(r["html"]) == ["a", "c"]


# --- editor line edits ----------------------------------------------------------


def test_insert_switch_takes_the_items_below(orders_parquet):
    text = ce.insert_switch(_yaml(orders_parquet), 5)
    assert _layout(text).endswith("  - New tab:\n      - Notes\n")


def test_insert_switch_at_the_end_has_an_empty_tab(orders_parquet):
    text = ce.insert_switch(_yaml(orders_parquet), "end")
    assert _layout(text).endswith("  - Notes\n  - New tab: []\n")


def test_add_rename_reorder_a_tab(orders_parquet):
    text = ce.add_switch_tab(_yaml(orders_parquet), 1)
    assert "    New tab: []\n  - Notes" in text
    text = ce.set_switch_tab_text(text, 1, 2, "Later: soon")
    assert '    "Later: soon": []\n' in text
    text = ce.reorder_switch_tab(text, 1, 1, 0)
    assert _layout(text).startswith(
        'layout:\n  - ["@20", "a"]\n  - Tables:\n      - Inner:\n          - ["@30", "c"]\n'
        '        Empty: []\n    Pies:\n      - ["@30", "b"]\n'
    )


def test_delete_a_tab_moves_its_rows_and_a_last_tab_dissolves(orders_parquet):
    text = ce.delete_switch_tab(_yaml(orders_parquet), 3, 1)     # Empty
    assert '    Tables:\n      - ["@30", "c"]\n  - Notes' in text
    text = ce.delete_switch_tab(_yaml(orders_parquet), 1, 0)     # Pies
    assert _layout(text) == (
        'layout:\n  - ["@20", "a"]\n  - ["@30", "b"]\n  - Inner:\n'
        '      - ["@30", "c"]\n    Empty: []\n  - Notes\n'
    )


def test_a_chart_moves_into_an_empty_tab(orders_parquet):
    text = ce.move_to_new_row(_yaml(orders_parquet), "a", "in:3:1")
    assert '        Empty:\n          - ["@30", "a:1"]\n' in text


def test_a_header_moves_into_a_tab_at_its_depth(orders_parquet):
    text = ce.move_layout_item(_yaml(orders_parquet), 5, "after:4")
    assert '          - ["@30", "c"]\n          - Notes\n' in text


def test_a_tab_emptied_by_a_move_goes(orders_parquet):
    text = ce.move_to_new_row(_yaml(orders_parquet), "b", "end")
    # Pies emptied: gone, and the switch with one tab left, too.
    assert _layout(text).startswith('layout:\n  - ["@20", "a"]\n  - Inner:\n')


def test_a_tab_empty_before_stays(orders_parquet):
    text = ce.move_to_new_row(_yaml(orders_parquet), "a", "end")
    assert "Empty: []" in text


def test_delete_chart_empties_and_dissolves(orders_parquet):
    text = ce.delete_chart(_yaml(orders_parquet), "c")
    assert _layout(text) == 'layout:\n  - ["@20", "a"]\n  - ["@30", "b"]\n  - Notes\n'


def test_a_dashboard_tab_does_not_go_into_a_switch(orders_parquet):
    text = _yaml(orders_parquet)
    text = text[:text.index("layout:")] + (
        "layout:\n  One:\n    - ['@20', 'a']\n    - S:\n        - ['@20', 'b']\n      T:\n"
        "        - ['@20', 'c']\n"
    )
    with pytest.raises(ce.ConfigEditError, match="not in a switch"):
        ce.insert_tab(text, 2)


def test_headers_skip_switch_lines(orders_parquet):
    text = ce.set_header_text(_yaml(orders_parquet), 0, "Remarks")
    assert "  - Remarks\n" in text and "  - Pies:" in text
