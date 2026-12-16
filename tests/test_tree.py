"""Tree columns: a list of a dictionary's ids, from the row's own unit to the
root — from the fact (`lookup(to_list(unit_ids), units)`) or from a list column
of the dictionary (`lookup(unit_id, units, path)`). A filter asks what the
list contains; a chart shows the units of the first level; a table shows the
tree, with All, + / − and a page for each open unit."""

import html as html_mod
import json
import re

import pytest
from starlette.testclient import TestClient

from fireflyer import calcs, column_map, config_edit, dictionaries
from fireflyer import filters as filters_mod
from fireflyer.chart.table import tree as tree_mod
from fireflyer.dashboard import Dashboard
from fireflyer.datasets import DatasetError, DatasetStore
from fireflyer.storage import LocalObjectStore
from fireflyer.web import app as app_mod

NULL = filters_mod.NULL

# Company ─┬─ North ─┬─ Kyiv
#          │         └─ Lviv
#          └─ South ─── Odesa
# Order c is North's own; e lists nothing; f has an id (9) with no item.
TREE = """name: D
datasets:
  units: |
    id,name
    1,Company
    2,North
    3,South
    5,Kyiv
    6,Lviv
    7,Odesa
  orders: |
    order,unit_ids,product,amount
    a,5;2;1,Apples,100
    b,6;2;1,Pears,40
    c,2;1,Apples,10
    d,7;3;1,Pears,70
    e,,Pears,1
    f,9;1,Apples,3
calcs:
  orders:
    unit: {formula: 'lookup(to_list(unit_ids, ;), units)'}
    total: {agg: sum, formula: amount}
    n: {agg: count}
charts:
  p: {type: pie, dataset: orders, title: P, column: unit, calc: total}
  b: {type: bar, dataset: orders, title: B, x: unit, calc: total}
  t: {type: table, dataset: orders, title: T, columns: [unit], measures: [total], sort: [-total]}
layout:
  - ["@40", p, b, t]
"""


def _tokens(html: str) -> list[str]:
    return re.findall(r'"toggle": "([^"]*)"', html)


def _rows(html: str) -> list[list[str]]:
    """The table's body rows: each cell's own text, the + / − and the page
    controls included."""
    html = html[html.index('class="fireflyer-table'):]
    body = html[html.index("<tbody"):html.index("</tbody>")]
    out = []
    for tr in body.split("<tr")[1:]:
        cells = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)
        cells = [re.sub(r'<span class="fireflyer-table-tip".*', "", c, flags=re.S) for c in cells]
        out.append([html_mod.unescape(re.sub(r"<[^>]+>", "", c)).strip() for c in cells])
    return out


# The ids of the units, for the keys a chart reads (`dictionaries.py`).
IDS = {"Company": "1", "North": "2", "South": "3", "Kyiv": "5", "Lviv": "6", "Odesa": "7"}


def _k(name: str) -> str:
    """The key a chart reads for unit `name`: its name, then its id."""
    return f"{name}{filters_mod.KEY_SEP}{IDS[name]}"


def _state(*paths, pages=None) -> str:
    """A tree table's state: these rows open (each a path of names)."""
    return json.dumps({"open": [tree_mod.key((), tuple(map(_k, p))) for p in paths], "pages": pages or {}})


def _vals(html: str) -> list[dict]:
    return [json.loads(html_mod.unescape(v)) for v in re.findall(r'hx-vals="([^"]*)"', html)]


# --- lookup() ---------------------------------------------------------------------------


def test_lookup_takes_the_column_first_and_a_path():
    assert calcs.lookup_of("lookup(to_list(unit_ids, ;), units)") == calcs.Lookup(
        "to_list(unit_ids, ;)", "unit_ids", "units")
    assert calcs.lookup_of("lookup(unit_id, common:units, path)") == calcs.Lookup(
        "unit_id", "unit_id", "common:units", "path")
    assert calcs.formula_names("lookup(to_list(unit_ids), units)") == {"unit_ids"}


def test_the_old_order_of_lookup_says_the_new_one(tmp_path):
    with pytest.raises(column_map.MappingError, match=re.escape("lookup(city_id, cities)")):
        column_map.parse("columns:\n  city: lookup(cities, city_id)\n", ["city_id"])
    html = Dashboard.from_yaml(TREE.replace("lookup(to_list(unit_ids, ;), units)", "lookup(units, order)")
                               .replace("columns: [unit]", "columns: [order]")).render_cell("t")
    assert "takes the column first: lookup(order, units)" in html_mod.unescape(html)


def test_a_list_with_an_id_twice_fails_the_build(tmp_path):
    s = DatasetStore(LocalObjectStore(str(tmp_path / "objects")))
    s.create("orders", b"unit_ids,amount\n5;2;5,1\n")
    with pytest.raises(DatasetError, match="the id '5' is in one list more than once"):
        s.remap("orders", "columns:\n  unit: lookup(to_list(unit_ids, ;), units)\n  amount: to_number(amount)\n")


# --- charts -----------------------------------------------------------------------------


def test_a_chart_shows_the_roots_and_unknown():
    dash = Dashboard.from_yaml(TREE)
    for cid in "pb":
        html = dash.render_cell(cid)
        assert set(_tokens(html)) == {f"{cid}|unit=Company\ue0001", f"{cid}|unit={NULL}"}
        assert "North" not in html and "Kyiv" not in html


def test_a_chart_shows_each_unit_a_filter_picks():
    dash = Dashboard.from_yaml(TREE)
    html = dash.render_cell("b", cf_tokens=["x|unit=2|unit=3"])
    assert set(_tokens(html)) == {"b|unit=North\ue0002", "b|unit=South\ue0003"}
    # A pick and a unit under it: a row is in both, so the pie shows no %.
    pie = dash.render_cell("p", cf_tokens=["x|unit=1|unit=2"])
    assert set(_tokens(pie)) == {"p|unit=Company\ue0001", "p|unit=North\ue0002"}
    assert 'class="fireflyer-pie-pct"' not in pie and 'class="fireflyer-pie-tooltip-pct"' not in pie
    assert 'class="fireflyer-pie-pct"' in dash.render_cell("p", cf_tokens=["x|unit=2|unit=3"])


def test_a_calc_filter_on_the_tree_asks_the_whole_list():
    text = TREE.replace("    n: {agg: count}", "    n: {agg: count}\n"
                        "    north: {agg: sum, formula: amount, filters: [{column: unit, op: in, values: ['2']}]}")
    text = text.replace("  t: {type: table", "  k: {type: number, dataset: orders, title: K, calc: north}\n  t: {type: table")
    html = Dashboard.from_yaml(text).render_cell("k")
    assert ">150<" in html.replace(" ", "")


def test_a_filter_asks_what_the_list_contains():
    dash = Dashboard.from_yaml(TREE)
    # Not North: the rows under North go, the ones over it stay.
    rows = _rows(dash.render_cell("t", cf_tokens=[filters_mod.global_token("unit", "ni", ["2"])]))
    assert rows[:2] == [["−All", "74"], ["+Company", "73"]]
    # Unknown: a list with nothing, or with an id the dictionary doesn't have.
    rows = _rows(dash.render_cell("t", cf_tokens=[f"x|unit={NULL}"]))
    assert rows[0] == ["−All", "4"]


def test_a_click_keeps_the_id():
    dash = Dashboard.from_yaml(TREE)
    assert dash.kept_token("b|unit=North\ue0002") == "b|unit=2"
    html = dash.render_cell("b", cf_tokens=["b|unit=2"])
    assert re.search(r'data-active="1"[^>]*"toggle": "b\|unit=Company\ue0001"', html) is None
    assert "b|unit=Company\ue0001" in _tokens(html)


# --- the table --------------------------------------------------------------------------


def test_the_table_opens_all_with_the_roots_under_it():
    rows = _rows(Dashboard.from_yaml(TREE).render_cell("t"))
    assert rows == [["−All", "224"], ["+Company", "223"], ["Unknown", "1"]]


def test_a_plus_opens_the_units_one_level_down():
    html = Dashboard.from_yaml(TREE).render_cell("t", tree_tokens=["t|" + _state((), ("Company",), ("Company", "North"))])
    assert _rows(html) == [
        ["−All", "224"],
        ["−Company", "223"],
        ["−North", "150"],
        ["Kyiv", "100"],
        ["Lviv", "40"],
        ["(North)", "10"],          # the rows of North itself
        ["+South", "70"],
        ["Unknown", "3"],           # an id with no item, under Company
        ["Unknown", "1"],
    ]
    # Each unit is a click; All and a unit's own rows aren't.
    assert _tokens(html) == ["t|unit=Company\ue0001", "t|unit=North\ue0002", "t|unit=Kyiv\ue0005", "t|unit=Lviv\ue0006",
                             "t|unit=South\ue0003", f"t|unit={NULL}", f"t|unit={NULL}"]
    # The + of South posts the state with South open too.
    states = [json.loads(v["set_tree"].partition("|")[2]) for v in _vals(html) if "set_tree" in v]
    south = next(s for s in states if tree_mod.key((), (_k("Company"), _k("South"))) in s["open"])
    assert tree_mod.key((), (_k("Company"), _k("North"))) in south["open"]


def test_the_table_starts_at_the_units_a_filter_picks():
    rows = _rows(Dashboard.from_yaml(TREE).render_cell("t", cf_tokens=["x|unit=2|unit=1"]))
    assert rows == [["−All", "223"], ["+Company", "223"], ["+North", "150"]]


def test_a_minus_closes_all_and_changes_no_filter():
    html = Dashboard.from_yaml(TREE).render_cell("t", tree_tokens=["t|" + _state()])
    assert _rows(html) == [["+All", "224"]]


def test_an_open_unit_pages_its_units():
    text = TREE.replace("sort: [-total]", "sort: [-total], pagination: 1")
    html = Dashboard.from_yaml(text).render_cell("t", tree_tokens=["t|" + _state((), ("Company",))])
    assert _rows(html) == [["−All", "224"], ["−Company", "223"], ["+North", "150"], ["‹1/3›"], ["‹1/2›"]]
    key = tree_mod.key((), (_k("Company"),))
    html = Dashboard.from_yaml(text).render_cell("t", tree_tokens=["t|" + _state((), ("Company",), pages={key: 2})])
    assert _rows(html)[2] == ["+South", "70"]


def test_columns_after_the_tree_split_each_row():
    text = TREE.replace("columns: [unit]", "columns: [unit, product]")
    rows = _rows(Dashboard.from_yaml(text).render_cell("t", tree_tokens=["t|" + _state((), ("Company",))]))
    assert rows[:4] == [["−All", "Apples", "113"], ["", "Pears", "111"],
                        ["−Company", "Apples", "113"], ["", "Pears", "110"]]


def test_columns_before_the_tree_each_have_an_all():
    text = TREE.replace("columns: [unit]", "columns: [product, unit]")
    dash = Dashboard.from_yaml(text)
    assert _rows(dash.render_cell("t")) == [["Apples", "+All", "113"], ["Pears", "+All", "111"]]
    state = json.dumps({"open": [tree_mod.key(("Pears",), ())]})
    html = dash.render_cell("t", tree_tokens=["t|" + state])
    assert _rows(html) == [["Apples", "+All", "113"], ["Pears", "−All", "111"],
                           ["", "+Company", "110"], ["", "Unknown", "1"]]
    assert "t|product=Pears|unit=Company\ue0001" in _tokens(html)


def test_a_table_has_one_tree_column_and_no_tree_without_measures():
    text = TREE.replace("    n: {agg: count}", "    n: {agg: count}\n    unit2: {formula: 'lookup(to_list(unit_ids, ;), units)'}")
    html = Dashboard.from_yaml(text.replace("columns: [unit]", "columns: [unit, unit2]")).render_cell("t")
    assert "a table can have one tree column" in html
    # Raw rows: each shows its own unit, never the list.
    rows = _rows(Dashboard.from_yaml(TREE.replace("measures: [total], sort: [-total]", "sort: [order]"))
                 .render_cell("t"))
    assert [r[0] for r in rows[:3]] == ["Kyiv", "Lviv", "North"]


def test_the_cell_route_posts_the_tree_state(monkeypatch):
    monkeypatch.setattr(app_mod, "PORTAL_ENABLED", False, raising=False)
    client = TestClient(app_mod.app)
    r = client.post("/dashboard/cell", data={"yaml_text": TREE, "cid": "t", "set_tree": "t|" + _state((), ("Company",))},
                    headers={"HX-Current-URL": "http://x/d/g/D?f=abc"})
    assert r.status_code == 200 and "−Company" in "".join(c for row in _rows(r.text) for c in row)
    # The page keeps it (out of band) and so does its URL, beside the filters.
    assert 'id="ff-tree-state" hx-swap-oob="true"' in r.text and 'name="tree"' in r.text
    url = r.headers["HX-Replace-Url"]
    assert "f=abc" in url and filters_mod.decode_state(re.search(r"t=([^&]+)", url).group(1)) == [
        "t|" + _state((), ("Company",))]


def test_a_click_that_filters_keeps_the_tree_open(monkeypatch):
    monkeypatch.setattr(app_mod, "PORTAL_ENABLED", False, raising=False)
    client = TestClient(app_mod.app)
    tree = "t|" + _state((), ("Company",), ("Company", "North"))
    r = client.post("/dashboard", data={"yaml_text": TREE, "toggle": "t|unit=Kyiv\ue0005", "tree": tree})
    assert 'name="tree"' in r.text and "North" in html_mod.unescape(r.text)
    html = Dashboard.from_yaml(TREE).render_cell("t", cf_tokens=["t|unit=5"], tree_tokens=[tree])
    assert [r[0] for r in _rows(html)][:4] == ["−All", "−Company", "−North", "Kyiv"]
    assert re.search(r'<tr class="active is-unit"[^>]*>.*?Kyiv', html, re.S)


# --- filters and the editor ---------------------------------------------------------------


def test_a_tree_column_is_its_own_type_with_no_levels():
    config = config_edit._load(TREE)
    assert config_edit._types(config, "orders")["unit"] == "tree"
    dicts = config_edit._dicts(config, "orders")
    with pytest.raises(dictionaries.DictionaryError, match="no levels"):
        dictionaries.to_names([filters_mod.Filter("unit.region", "in", ("x",))], dicts)


def test_the_value_list_has_only_the_units_in_the_data():
    text = TREE.replace("    7,Odesa\n", "    7,Odesa\n    8,West\n")
    choices = config_edit._distinct(config_edit._load(text), "orders", "unit")
    assert [choices.labels[v] for v in choices.values] == [
        "Company", "Kyiv", "Lviv", "North", "Odesa", "South", "Unknown"]


# --- the tree from the dictionary -----------------------------------------------------------


@pytest.fixture
def store(tmp_path):
    s = DatasetStore(LocalObjectStore(str(tmp_path / "objects")))
    s.create("units", b"id,name,path\n1,Company,1\n2,North,2;1\n5,Kyiv,5;2;1\n3,South,3;1\n")
    s.remap("units", "type: dictionary\ncolumns:\n  id: id\n  name: name\n  path: to_list(path, ;)\n")
    s.create("orders", b"unit_id,amount\n5,100\n2,10\n3,70\n9,1\n")
    s.remap("orders", "columns:\n  unit: lookup(unit_id, units, path)\n  amount: to_number(amount)\n")
    return s


TABLE = ("name: D\ncalcs:\n  orders:\n    total: {agg: sum, formula: amount}\n"
         "charts:\n  t: {type: table, dataset: orders, title: T, columns: [unit], measures: [total], sort: [unit]}\n"
         "layout:\n  - ['@40', t]\n")


def test_the_tree_can_come_from_the_dictionary(store):
    assert store.get("orders").paths == {"unit": "path"}
    html = Dashboard.from_yaml(TABLE, datasets=store).render_cell(
        "t", tree_tokens=["t|" + _state((), ("Company",))])
    assert _rows(html) == [["−All", "181"], ["−Company", "180"], ["+North", "110"], ["South", "70"],
                           ["Unknown", "1"]]


@pytest.mark.parametrize("csv, message", [
    (b"id,name,path\n1,Company,1\n2,North,1;2\n", "the path of '2' must start with its own id"),
    (b"id,name,path\n1,Company,1\n2,North,2;1;2\n", "the id '2' is in one path more than once"),
])
def test_a_bad_path_is_the_charts_error(store, csv, message):
    store.replace("units", csv)
    html = Dashboard.from_yaml(TABLE, datasets=store).render_cell("t")
    assert "fireflyer-chart-error" in html and message in html_mod.unescape(html)


def test_a_path_that_is_no_list_is_the_charts_error(store):
    store.remap("units", "type: dictionary\ncolumns:\n  id: id\n  name: name\n  path: path\n")
    html = Dashboard.from_yaml(TABLE, datasets=store).render_cell("t")
    assert "is no list" in html
