"""Dictionaries: a dataset with `type: dictionary` (an `id`, a `name`, its
levels), and the columns of other datasets that hold its ids (`lookup()`).
Charts show names for the ids, an id with no item is one Unknown item, and a
filter keeps ids — or chooses a level (`city.region`)."""

import re

import polars as pl
import pytest
from starlette.datastructures import FormData
from starlette.testclient import TestClient

from fireflyer import calcs, column_map, config_edit, dictionaries
from fireflyer import filters as filters_mod
from fireflyer.dashboard import Dashboard, rename_column_refs, rename_dataset_ref
from fireflyer.datasets import DatasetError, DatasetStore
from fireflyer.inline_data import InlineDataError, parse_block
from fireflyer.params import parse_filters
from fireflyer.storage import LocalObjectStore
from fireflyer.web import app as app_mod

NULL = filters_mod.NULL

INLINE = """name: D
datasets:
  cities: |
    id,name,region
    1,Kyiv,East
    2,Lviv,West
    3,Springfield,West
    4,Odesa,East
  orders: |
    city_id,amount
    1,10
    2,20
    3,5
    4,7
    9,1
    ,2
calcs:
  orders:
    city: {formula: 'lookup(city_id, cities)'}
    total: {agg: sum, formula: amount}
charts:
  p: {type: pie, dataset: orders, title: P, column: city, calc: total}
  b: {type: bar, dataset: orders, title: B, x: city, calc: total}
  t: {type: table, dataset: orders, title: T, columns: [city], measures: [total], sort: [city]}
layout:
  - ["@40", p, b, t]
"""


def _rows(html: str) -> list[list[str]]:
    """The table's body rows, as their cells' text."""
    html = html[html.index('class="fireflyer-table'):]
    body = html[html.index("<tbody"):html.index("</tbody>")]
    return [re.findall(r"<td[^>]*>([^<]*)", tr) for tr in body.split("<tr")[1:]]


def _tokens(html: str) -> list[str]:
    return re.findall(r'"toggle": "([^"]*)"', html)


# --- lookup() and the column-name rule ------------------------------------------------


def test_lookup_is_a_whole_formula_that_keeps_the_ids():
    assert calcs.lookup_of("lookup(city_id, common:cities)") == calcs.Lookup("city_id", "city_id", "common:cities")
    assert calcs.formula_names("lookup(city_id, cities)") == {"city_id"}
    expr, _ = calcs.compile_formula("lookup(city_id, cities)", pl.col)
    # As they are: a chart reads them as text (`with_names`), a list too.
    assert pl.DataFrame({"city_id": [1, 2]}).select(expr).to_series().to_list() == [1, 2]
    with pytest.raises(calcs.CalcError, match="whole formula"):
        calcs.formula_names("lookup(city_id, cities) + 1")
    # Cut at its comma by an inline `{...}`: say to quote it.
    with pytest.raises(calcs.CalcError, match="quote the formula"):
        calcs.formula_names("lookup(cities")


def test_a_column_calc_that_looks_up_is_a_column():
    cs = calcs.CalcSet.from_defs({"city": {"formula": "lookup(city_id, cities)"}, "n": {"agg": "count"}})
    assert cs.get("city").is_column and cs.lookups()["city"].dictionary == "cities"


@pytest.mark.parametrize("name", ["city.region", "unit price", "1st"])
def test_a_column_name_has_no_dot_or_space(name):
    assert calcs.column_name_error(name)
    with pytest.raises(calcs.CalcError, match="can't be a column name"):
        calcs.CalcSet.from_defs({name: {"formula": "amount"}})
    with pytest.raises(InlineDataError, match="can't be a column name"):
        parse_block({"t": f"{name},b\n1,2\n"})


def test_a_column_name_may_be_in_any_script():
    assert not calcs.column_name_error("Підрозділ") and not calcs.column_name_error("_id2")


# --- the dictionary type in the mapping ----------------------------------------------


def test_a_dictionary_mapping_round_trips_with_its_row_limit():
    rules = [column_map.Rule("id", "city_id"), column_map.Rule("name", "city")]
    text = column_map.dump(rules, dictionary=500)
    assert text.startswith("type: dictionary\nrow_limit: 500\ncolumns:\n")
    assert column_map.dictionary(text) == 500
    assert column_map.dump(rules, dictionary=column_map.DEFAULT_ROW_LIMIT).startswith("type: dictionary\ncolumns:")
    assert column_map.dictionary(column_map.dump(rules)) is None          # regular: left out
    assert column_map.dictionary(column_map.with_permissions(text, {"viewer": []})) == 500


@pytest.mark.parametrize("text, message", [
    ("type: lookup\ncolumns:\n  id: city_id\n", "`type:` is regular or dictionary"),
    ("row_limit: 5\ncolumns:\n  id: city_id\n", "`row_limit:` is for a dictionary"),
    ("type: dictionary\nrow_limit: 0\ncolumns:\n  id: city_id\n  name: city\n", "a whole number, 1 or more"),
    ("type: dictionary\ncolumns:\n  name: city\n", "needs an `id` column"),
    ("type: dictionary\ncolumns:\n  id: city_id\n", "needs an `name` column"),
    ("type: dictionary\ncolumns:\n  id: city_id\n  name: city\n  up: lookup(city, other)\n", "can't use lookup()"),
    ("type: dictionary\ncolumns:\n  id: city_id\n  name: city\npermissions:\n"
     "  viewer:\n    - {column: name, op: in, values: [Kyiv]}\n", "`full` or nothing"),
])
def test_a_dictionary_mapping_is_checked(text, message):
    with pytest.raises(column_map.MappingError, match=re.escape(message)):
        column_map.parse(text, ["city_id", "city"])


def test_lookups_lists_the_columns_that_hold_ids():
    text = "columns:\n  city:\n    formula: lookup(city_id, sales:cities)\n  amount: to_number(amount)\n"
    assert {c: found.dictionary for c, found in column_map.lookups(text).items()} == {"city": "sales:cities"}


# --- a managed dictionary and fact ------------------------------------------------------


@pytest.fixture
def store(tmp_path):
    s = DatasetStore(LocalObjectStore(str(tmp_path / "objects")))
    s.create("cities", b"city_id,city,region\n1,Kyiv,East\n2,Lviv,West\n")
    s.remap("cities", "type: dictionary\ncolumns:\n  id: city_id\n  name: city\n  region: region\n")
    s.create("orders", b"city_id,amount\n1,10\n2,20\n7,1\n")
    s.remap("orders", "columns:\n  city: lookup(city_id, cities)\n  amount: to_number(amount)\n")
    return s


def test_a_dataset_says_it_is_a_dictionary_and_which_columns_look_one_up(store):
    assert store.get("cities").kind == "dictionary" and store.get("cities").error == ""
    assert store.get("orders").lookups == {"city": "cities"}
    assert [c.dtype for c in store.get("orders").columns] == ["String", "Int64"]   # the ids, as text


@pytest.mark.parametrize("mapping, message", [
    ("type: dictionary\ncolumns:\n  id: city_id\n  name: city\n  n: to_number(city_id)\n", "every column of a dictionary is text"),
    ("type: dictionary\nrow_limit: 1\ncolumns:\n  id: city_id\n  name: city\n", "may have 1 rows; this one has 2"),
    ("type: dictionary\ncolumns:\n  id: kind\n  name: city\n", "the id 'x' is in the dictionary more than once"),
])
def test_a_dictionary_that_breaks_a_rule_fails_its_build(tmp_path, mapping, message):
    s = DatasetStore(LocalObjectStore(str(tmp_path / "objects")))
    s.create("cities", b"city_id,city,kind\n1,Kyiv,x\n2,Lviv,x\n")
    with pytest.raises(DatasetError, match=re.escape(message)):
        s.remap("cities", mapping)
    assert s.get("cities").kind == "regular"                  # the previous version stays


def test_a_new_upload_keeps_the_dictionary_type(store):
    store.replace("cities", b"city_id,city,region\n1,Kyiv,East\n3,Odesa,South\n")
    assert store.get("cities").kind == "dictionary"
    assert column_map.dictionary(store.mapping("cities")) == column_map.DEFAULT_ROW_LIMIT


def test_a_new_dataset_can_be_a_dictionary(store):
    ds = store.create("towns", b"id,name,region\n1,Kyiv,East\n", dictionary=column_map.DEFAULT_ROW_LIMIT)
    assert ds.kind == "dictionary" and ds.error == ""
    # From a query too: its columns stay text, as a dictionary's must.
    frame = pl.DataFrame({"id": [1, 2], "name": ["a", "b"]})
    ds = store.create_query("codes", frame, {"connection": "db", "query": "select 1"}, dictionary=5)
    assert ds.kind == "dictionary" and [c.dtype for c in ds.columns] == ["String", "String"]
    assert column_map.dictionary(store.mapping("codes")) == 5


@pytest.mark.parametrize("csv, message", [
    (b"city_id,city\n1,Kyiv\n", "needs an `id` column"),
    (b"id,name\n1,Kyiv\n1,Lviv\n", "the id '1' is in the dictionary more than once"),
    ("id,name\n1,Kyiv\n2,Ky\ue000iv\n".encode(), "the name 'Ky\\ue000iv' holds a character that is not allowed"),
    (b"id,name\n1,Kyiv\n2,\n", "every item of a dictionary needs a `name`"),
    (b"id,name\n1,Kyiv\n2,Lviv\n", "may have 1 rows; this one has 2"),
])
def test_a_new_dictionary_is_checked_before_it_is_kept(store, csv, message):
    with pytest.raises(DatasetError, match=re.escape(message)):
        store.create("towns", csv, dictionary=1 if b"2,Lviv" in csv else column_map.DEFAULT_ROW_LIMIT)
    assert store.get("towns") is None


def test_an_upload_with_a_name_a_column_cant_take_is_refused(store):
    with pytest.raises(DatasetError, match="'unit price' can't be a column name"):
        store.create("bad", b"unit price,x\n1,2\n")


def test_charts_on_a_managed_fact_show_its_dictionarys_names(store):
    yaml_text = ("name: D\ncalcs:\n  orders:\n    total: {agg: sum, formula: amount}\n"
                 "charts:\n  p: {type: pie, dataset: orders, title: P, column: city, calc: total}\n"
                 "layout:\n  - ['@40', p]\n")
    html = Dashboard.from_yaml(yaml_text, datasets=store).render_cell("p")
    assert "Kyiv" in html and "Lviv" in html and "Unknown" in html
    assert {"p|city=Kyiv\ue0001", "p|city=Lviv\ue0002", f"p|city={NULL}"} <= set(_tokens(html))
    # A lookup of a dataset that isn't a dictionary is the chart's error.
    store.create("plain", b"a\n1\n")
    store.remap("orders", "columns:\n  city: lookup(city_id, plain)\n  amount: to_number(amount)\n")
    html = Dashboard.from_yaml(yaml_text, datasets=store).render_cell("p")
    assert "is not a dictionary" in html and "plain" in html


_USES = ("name: D\ncalcs:\n  orders:\n    total: {agg: sum, formula: amount}\n"
         "    kyiv: {agg: sum, formula: amount, filters: [{column: city, op: in, values: ['1']}]}\n"
         "    town: {formula: city}\n"
         "charts:\n  n: {type: number, dataset: orders, title: N, calc: total}\n"
         "  k: {type: number, dataset: orders, title: K, calc: kyiv}\n"
         "  p: {type: pie, dataset: orders, title: P, column: town, calc: total}\n"
         "layout:\n  - ['@40', n, k, p]\n")


@pytest.mark.parametrize("cid, tokens, reads", [
    ("n", [], 0),                                                            # no dictionary column
    ("n", [filters_mod.global_token("city", "in", ["7"])], 1),               # a filter on one: Unknown
    ("n", [filters_mod.global_token("city.region", "in", ["East"])], 1),     # a filter on a level
    ("k", [], 1),                                                            # a calc's own filter
    ("p", [], 1),                                                            # a column calc on one
])
def test_a_chart_reads_only_the_dictionaries_it_uses(store, monkeypatch, cid, tokens, reads):
    """A chart reads a dictionary's items only for a column it reads or a
    filter names; for the rest, its details give the levels the panel's +
    lists. It draws the same either way."""
    loads = []
    load = dictionaries.load
    monkeypatch.setattr(dictionaries, "load", lambda ref, *a: loads.append(ref) or load(ref, *a))
    dashboard = Dashboard.from_yaml(_USES, datasets=store)
    html = dashboard.render_cell(cid, cf_tokens=tokens)
    assert len(loads) == reads
    assert "city.region" in html                            # the + form still offers the level
    from fireflyer import dashboard as dashboard_mod
    monkeypatch.setattr(dashboard_mod, "_dictionary_columns", lambda *_: None)   # every one read
    assert dashboard.render_cell(cid, cf_tokens=tokens) == html


# --- charts ----------------------------------------------------------------------------


def test_every_chart_shows_names_with_one_unknown_item():
    dash = Dashboard.from_yaml(INLINE)
    rows = _rows(dash.render_cell("t"))
    # Sorted by name; ids 9 and none are one Unknown.
    assert rows == [["Kyiv", "10"], ["Lviv", "20"], ["Odesa", "7"], ["Springfield", "5"], ["Unknown", "3"]]
    for cid in "pbt":
        html = dash.render_cell(cid)
        assert "Kyiv" in html and "is-unknown" in html
        # The chart reads names, so its clicks carry them; the dashboard keeps ids.
        assert f"{cid}|city={NULL}" in _tokens(html) and f"{cid}|city=Kyiv\ue0001" in _tokens(html)


def test_a_click_keeps_the_id_and_lights_its_item():
    dash = Dashboard.from_yaml(INLINE)
    assert dash.kept_token("p|city=Springfield\ue0003") == "p|city=3"
    assert dash.kept_token(f"p|city={NULL}") == f"p|city={NULL}"
    assert dash.kept_token("p|city=Kyiv\ue0001|other=Kyiv") == "p|city=1|other=Kyiv"
    assert dash.kept_token("nope|city=Kyiv\ue0001") == "nope|city=Kyiv\ue0001"      # no such chart
    # The kept id lights its item again, in the chart that was clicked.
    html = dash.render_cell("p", cf_tokens=["p|city=3"])
    assert re.search(r'data-active="1"[^>]*"toggle": "p\|city=Springfield\ue0003"', html)
    rows = re.findall(r'<tr class="[^"]*active[^"]*"[^>]*>.*?<td[^>]*>([^<]*)',
                      dash.render_cell("t", cf_tokens=["t|city=3"]), re.S)
    assert rows == ["Springfield"]


def test_the_dashboard_route_keeps_the_id_of_a_click(monkeypatch):
    monkeypatch.delenv("FIREFLYER_PORTAL", raising=False)
    client = TestClient(app_mod.app)
    page = client.post("/dashboard", data={"yaml_text": INLINE, "toggle": "p|city=Springfield\ue0003"}).text
    kept = re.findall(r'name="cf" value="([^"]*)"', page)
    assert kept == ["p|city=3"]
    # A second click on it removes it.
    page = client.post("/dashboard", data={"yaml_text": INLINE, "cf": kept, "toggle": "p|city=Springfield\ue0003"}).text
    assert re.findall(r'name="cf" value="([^"]*)"', page) == []


@pytest.mark.parametrize("sort", ["city", "-city"])
def test_unknown_sorts_last_in_either_direction(sort):
    """A name after "Unknown" (here in Cyrillic) still comes before it."""
    text = INLINE.replace("4,Odesa,East", "4,Житомир,East").replace("sort: [city]", f"sort: ['{sort}']")
    names = [r[0] for r in _rows(Dashboard.from_yaml(text).render_cell("t"))]
    assert names[-1] == "Unknown"
    assert names[:-1] == sorted(names[:-1], reverse=sort.startswith("-"))


def test_a_bar_puts_unknown_after_the_names_of_the_same_value():
    text = INLINE.replace("9,1\n", "9,7\n").replace(",2\n", ",0\n").replace("4,7\n", "4,7\n")
    html = Dashboard.from_yaml(text.replace("4,Odesa,East", "4,Житомир,East")).render_cell("b")
    labels = [filters_mod.label_of(t.split("=", 1)[1])[0].replace("Unknown", NULL) for t in _tokens(html)]
    assert labels.index("Житомир") < labels.index(NULL)  # Житомир 7, Unknown 7


def test_a_click_on_unknown_filters_the_others_on_it():
    dash = Dashboard.from_yaml(INLINE)
    assert _rows(dash.render_cell("t", cf_tokens=[f"p|city={NULL}"])) == [["Unknown", "3"]]
    html = dash.render_cell("t", cf_tokens=[f"p|city={NULL}", "p|city=3"])
    assert _rows(html) == [["Springfield", "5"], ["Unknown", "3"]]
    assert "Unknown, Springfield" in html                    # the panel says names


def test_a_filter_on_a_level_keeps_the_items_in_it():
    dash = Dashboard.from_yaml(INLINE.replace(
        "sort: [city]}", "sort: [city], filters: [{column: city.region, op: in, values: [West]}]}"))
    assert _rows(dash.render_cell("t")) == [["Lviv", "20"], ["Springfield", "5"]]


def test_a_saved_null_filters_on_unknown():
    dash = Dashboard.from_yaml(INLINE.replace(
        "sort: [city]}", "sort: [city], filters: [{column: city, op: ni, values: [null]}]}"))
    assert [r[0] for r in _rows(dash.render_cell("t"))] == ["Kyiv", "Lviv", "Odesa", "Springfield"]


def test_two_items_with_one_name_are_two_items():
    dash = Dashboard.from_yaml(INLINE.replace("4,Odesa,East", "4,Kyiv,East"))
    # Two rows "Kyiv", each with its id in the cell's title.
    html = dash.render_cell("t")
    assert _rows(html)[:2] == [["Kyiv", "10"], ["Kyiv", "7"]]
    assert 'title="#1">Kyiv<' in html and 'title="#4">Kyiv<' in html
    # Two slices, the id in each tooltip; a click keeps the id of its own.
    pie = dash.render_cell("p")
    assert {"p|city=Kyiv\ue0001", "p|city=Kyiv\ue0004"} <= set(_tokens(pie))
    assert '<span class="fireflyer-pie-tooltip-id">#4</span>' in pie
    assert dash.kept_token("p|city=Kyiv\ue0004") == "p|city=4"
    # A filter on one of them keeps its rows only.
    assert _rows(dash.render_cell("t", cf_tokens=["p|city=4"])) == [["Kyiv", "7"]]
    # The bar's tooltip and legend show the id too.
    bar = dash.render_cell("b")
    assert '<span class="fireflyer-bar-tooltip-id">#4</span>' in bar
    # The table's search reads the name, not the id.
    assert dash.render_cell("t", table_query="4").count('title="#') == 0


def test_a_lookup_of_no_dataset_is_the_charts_error():
    html = Dashboard.from_yaml(INLINE.replace("lookup(city_id, cities", "lookup(city_id, towns")).render_cell("p")
    assert "fireflyer-chart-error" in html and "towns" in html and "Kyiv" not in html


def test_a_role_without_the_dictionary_sees_a_lock(store):
    yaml_text = ("name: D\ncalcs:\n  orders:\n    total: {agg: sum, formula: amount}\n"
                 "charts:\n  p: {type: pie, dataset: orders, title: P, column: city, calc: total}\n"
                 "layout:\n  - ['@40', p]\n")
    seen = Dashboard.from_yaml(yaml_text, datasets=store).as_role("viewer", {"orders": [], "cities": []})
    assert "Kyiv" in seen.render_cell("p")
    locked = Dashboard.from_yaml(yaml_text, datasets=store).as_role("viewer", {"orders": []}).render_cell("p")
    assert "fireflyer-no-access" in locked and "Kyiv" not in locked
    assert '<span class="fireflyer-no-access-why">no access to the dictionary cities</span>' in locked
    assert 'title="viewer: no access to the dictionary cities"' in locked


def _two_dictionaries(store):
    store.create("kinds", b"kind_id,kind\na,Retail\nb,Online\n")
    store.remap("kinds", "type: dictionary\ncolumns:\n  id: kind_id\n  name: kind\n")
    store.create("sales", b"city_id,kind_id,amount\n1,a,10\n2,b,20\n")
    store.remap("sales", "columns:\n  city: lookup(city_id, cities)\n  kind: lookup(kind_id, kinds)\n"
                         "  amount: to_number(amount)\n")
    yaml_text = ("name: D\ncalcs:\n  sales:\n    total: {agg: sum, formula: amount}\n"
                 "charts:\n  n: {type: number, dataset: sales, title: N, calc: total}\n"
                 "  k: {type: pie, dataset: sales, title: K, column: kind, calc: total}\n"
                 "  c: {type: pie, dataset: sales, title: C, column: city, calc: total}\n"
                 "layout:\n  - ['@40', n, k, c]\n")
    # The role reads the dataset and `kinds`, not `cities`.
    return Dashboard.from_yaml(yaml_text, datasets=store).as_role("viewer", {"sales": [], "kinds": []})


def test_only_a_chart_that_uses_the_dictionary_locks(store):
    """A dictionary the role can't read locks the charts that read its column
    (to show it, or to filter on it), not every chart of the dataset."""
    dash = _two_dictionaries(store)
    assert "fireflyer-no-access" not in dash.render_cell("n")                 # no dictionary column
    kinds = dash.render_cell("k")
    assert "fireflyer-no-access" not in kinds and "Retail" in kinds            # a dictionary it reads
    assert "no access to the dictionary cities" in dash.render_cell("c")
    # A filter on the column reads the dictionary too.
    assert "no access to the dictionary cities" in dash.render_cell("n", cf_tokens=["c|city=1"])


def test_a_click_keeps_ids_with_a_dictionary_it_cant_read(store):
    """A click on `kind` keeps its id, though the dataset's other dictionary is
    locked: the click reads only which columns hold ids."""
    from fireflyer.dictionaries import KEY_SEP

    assert _two_dictionaries(store).kept_token(f"k|kind=Retail{KEY_SEP}a") == "k|kind=a"


def test_a_lock_names_the_dataset_it_needs(store):
    yaml_text = ("name: D\ncalcs:\n  orders:\n    total: {agg: sum, formula: amount}\n"
                 "charts:\n  n: {type: number, dataset: orders, title: N, calc: total}\n"
                 "layout:\n  - ['@40', n]\n")
    locked = Dashboard.from_yaml(yaml_text, datasets=store).as_role("viewer", {}).render_cell("n")
    assert "no access to the dataset orders" in locked
    wrong = Dashboard.from_yaml(yaml_text, datasets=store).as_role(
        "viewer", {"orders": [{"column": "shop", "op": "in", "values": ["x"]}]}).render_cell("n")
    assert "a permission filters on the column shop, which the dataset does not have" in wrong


# --- filters ---------------------------------------------------------------------------


def test_null_in_a_filter_matches_a_row_with_no_value():
    df = pl.DataFrame({"c": ["a", "b", None]})
    keep = lambda op, values: filters_mod.apply(df, filters_mod.normalize(
        [{"column": "c", "op": op, "values": values}]))["c"].to_list()
    assert keep("in", ["a", None]) == ["a", None]
    assert keep("ni", [None]) == ["a", "b"]
    assert keep("in", [NULL]) == [None]                       # as a form or a token carries it
    assert filters_mod.decode_tokens([f"x|c={NULL}"])[0].values == (None,)
    assert filters_mod.value_part("c", None) == f"c={NULL}"


def test_a_ticked_unknown_is_saved_as_null():
    form = FormData([("filter_column", "city"), ("filter_op", "in"),
                     ("filter_value", NULL), ("filter_value", "3")])
    assert parse_filters(form) == [{"column": "city", "op": "in", "values": [None, "3"]}]


def test_the_filter_form_shows_names_and_offers_unknown_and_levels():
    fields = config_edit.filter_fields_for(INLINE, "orders", column="city")
    picked = re.findall(r'value="([^"]*)"[^>]*><span[^>]*>([^<]*)', fields)
    assert picked == [("1", "Kyiv"), ("2", "Lviv"), ("4", "Odesa"), ("3", "Springfield"), (NULL, "Unknown")]
    assert 'data-column="city.region"' in fields and "ff-colpick-levels" in fields
    level = config_edit.filter_fields_for(INLINE, "orders", column="city.region")
    assert re.findall(r'value="([^"]*)"[^>]*><span', level) == ["East", "West"]
    ticked = config_edit.filter_fields_for(INLINE, "orders", column="city", values=[None, "3"])
    assert re.findall(r'value="([^"]*)" checked', ticked) == [NULL, "3"]
    found = config_edit.filter_values_for(INLINE, "orders", "city", query="spr")
    assert "Springfield" in found and "Kyiv" not in found


def test_a_role_filter_names_ids_only(store):
    # No dashboard behind it: no levels, no Unknown.
    fields = config_edit.filter_fields_for("", "orders", column="city", resolve=store.source)
    assert re.findall(r'value="([^"]*)"[^>]*><span[^>]*>([^<]*)', fields) == [("1", "Kyiv"), ("2", "Lviv")]
    assert "city.region" not in fields


def test_a_filter_field_list_reads_no_managed_dictionary_items(store, monkeypatch):
    reads = []
    original = dictionaries.load
    monkeypatch.setattr(dictionaries, "load", lambda ref, *a, **kw: (reads.append(ref), original(ref, *a, **kw))[1])
    fields = config_edit.filter_fields_for("name: Test", "orders", resolve=store.source)
    assert 'data-column="city.region"' in fields
    assert reads == []


def test_a_value_picker_reads_only_its_own_dictionary(store, monkeypatch):
    store.create("categories", b"id,name\na,First\nb,Second\n", dictionary=column_map.DEFAULT_ROW_LIMIT)
    store.remap("orders", "columns:\n  city: lookup(city_id, cities)\n  category: lookup(city_id, categories)\n  amount: to_number(amount)\n")
    reads = []
    original = dictionaries.load
    monkeypatch.setattr(dictionaries, "load", lambda ref, *a, **kw: (reads.append(ref), original(ref, *a, **kw))[1])
    fields = config_edit.filter_fields_for("name: Test", "orders", column="city", values=["1"], resolve=store.source)
    assert "Kyiv" in fields and 'value="1" checked' in fields
    assert set(reads) == {"cities"}
    assert 'data-column="category"' in fields


def test_a_filter_field_list_checks_dictionary_access_before_offering_levels(store):
    from fireflyer.scan import NoAccess

    class Reader:
        def rows(self, ref):
            return None if ref == "cities" else []

        def get(self, ref):
            return store.get(ref)

        def source(self, ref):
            if self.rows(ref) is None:
                raise NoAccess("no dictionary access")
            return store.source(ref)

    fields = config_edit.filter_fields_for("name: Test", "orders", resolve=Reader().source)
    assert 'data-column="city"' in fields
    assert 'data-column="city.region"' not in fields


def test_the_panel_lists_a_level_under_its_column():
    html = Dashboard.from_yaml(INLINE).render_cell("t", open_filter=True)
    assert "ff-colpick-levels" in html and 'data-column="city.region"' in html


# --- renames ---------------------------------------------------------------------------


def test_a_renamed_dictionary_reaches_lookups_in_calcs_and_mappings():
    assert "lookup(city_id, towns)" in rename_dataset_ref(INLINE, "cities", "towns")
    mapping = "columns:\n  city:\n    formula: lookup(city_id, cities)\n"
    assert "lookup(city_id, common:towns)" in column_map.rename_lookups(mapping, "cities", "common:towns")


def test_a_level_filter_follows_its_column_when_renamed():
    text = INLINE.replace("sort: [city]}", "sort: [city], filters: [{column: city.region, op: in, values: [W]}]}")
    # A managed `orders` (no inline block of that name) is the one renamed.
    managed = text.split("datasets:")[0] + "layout: []\n" if False else text.replace("  orders: |", "  orders_x: |")
    assert "column: town.region" in rename_column_refs(managed, "orders", {"city": "town"})


# --- routes: the guards ----------------------------------------------------------------


@pytest.fixture
def client(monkeypatch, store):
    monkeypatch.setattr(app_mod, "_datasets_in", lambda group: store)
    return TestClient(app_mod.app)


def test_a_dictionary_in_use_cant_be_removed_or_made_regular(client, store):
    gone = client.post("/datasets/local/cities/delete")
    assert gone.status_code == 409 and "dictionary of 1 dataset(s): orders" in gone.text
    regular = client.post("/datasets/local/cities/mapping",
                          data={"mapping": "columns:\n  id: city_id\n  name: city\n  region: region\n"})
    assert regular.status_code == 400 and "stays `type: dictionary`" in regular.json()["error"]


@pytest.mark.parametrize("ref, message", [
    ("towns", "column 'city': there is no dictionary 'towns'"),
    ("plain", "column 'city': 'plain' is not a dictionary"),
    ("common:cities", "column 'city': there is no dictionary 'common:cities'"),   # paths are isolated
])
def test_a_mapping_whose_lookup_names_no_dictionary_is_not_saved(client, store, ref, message):
    """The build joins nothing, so it would publish the version: the save
    refuses it, as the column check does."""
    store.create("plain", b"a\n1\n")
    before = store.get("orders").version
    mapping = f"columns:\n  city: lookup(city_id, {ref})\n  amount: to_number(amount)\n"
    saved = client.post("/datasets/local/orders/mapping", data={"mapping": mapping})
    assert saved.status_code == 400 and saved.json()["error"] == message
    assert store.get("orders").version == before and not store.get("orders").building
    checked = client.post("/datasets/local/orders/column/check", data={"mapping": mapping, "column": "city"})
    assert checked.status_code == 400 and checked.json() == {"error": message, "column": "city"}
    # A dictionary that is there saves.
    good = mapping.replace(ref, "cities").replace("to_number(amount)", "amount")
    assert client.post("/datasets/local/orders/mapping", data={"mapping": good}).status_code == 200


def test_a_renamed_dictionary_is_renamed_in_the_datasets_that_look_it_up(client, store):
    client.post("/datasets/local/cities/rename", data={"name": "towns", "description": ""})
    assert store.get("orders").lookups == {"city": "towns"}


def test_a_fact_page_links_its_dictionary(client):
    page = client.get("/datasets/local/orders").text
    assert 'href="/datasets/local/cities" title="Dictionary: cities"' in page
    # The type's icon before the name: a button, which edit mode turns on.
    assert 'class="ds-type-mark ds-dictionary" id="ds-type-mark" disabled' in client.get("/datasets/local/cities").text
    assert 'class="ds-type-mark" id="ds-type-mark" disabled title="Regular dataset"' in page
    # The list shows it too.
    listed = client.get("/datasets/local").text
    assert '<span class="ds-type-mark ds-dictionary" title="Dictionary">' in listed
    assert '<span class="ds-type-mark" title="Regular dataset">' in listed


def _inspector(page: str, column: str) -> str:
    start = page.index(f'<section class="ds-card" data-key="{column}"')
    return page[start:page.index("</section>", start)]


def test_a_fact_page_shows_names_not_ids(client, store):
    """The values of a dictionary column show its items' names, the id on
    hover; an id with no item is Unknown."""
    city = _inspector(client.get("/datasets/local/orders").text, "city")
    # Each id once: its first values.
    assert re.findall(r'class="col-example"[^>]*title="([^"]*)" data-value="([^"]*)"', city) == [
        ("#1", "Kyiv"), ("#2", "Lviv"), ("#7", "Unknown")]
    # An id there twice: the bars of the most frequent.
    store.replace("orders", b"city_id,amount\n1,10\n1,5\n2,20\n7,1\n7,2\n7,3\n")
    city = _inspector(client.get("/datasets/local/orders").text, "city")
    assert re.findall(r'class="ds-bar-label" title="([^"]*)">([^<]*)<', city) == [
        ("#7", "Unknown"), ("#1", "Kyiv"), ("#2", "Lviv")]
    # The view drawn again for an unsaved mapping shows them too.
    drawn = client.post("/datasets/local/orders/view", data={"mapping": store.mapping("orders"), "column": "city"})
    assert 'class="ds-bar-label" title="#1">Kyiv<' in drawn.text
    # Another column keeps its values.
    assert 'class="ds-bar-label" title="#' not in _inspector(client.get("/datasets/local/orders").text, "amount")


def test_the_edit_form_knows_whether_a_dataset_is_a_dictionary(client):
    """The page's data and the code editor's read-back carry the type, so edit
    mode's switch shows it and writes it back."""
    def page_data(name):
        page = client.get(f"/datasets/local/{name}").text
        return re.search(r'"dictionary": (null|\d+), "defaultRowLimit": (\d+)', page).groups()

    assert page_data("cities") == ("100000", "100000")
    assert page_data("orders") == ("null", "100000")
    checked = client.post("/datasets/local/orders/mapping/check", data={
        "mapping": "type: dictionary\nrow_limit: 50\ncolumns:\n  id: city_id\n  name: amount\n"})
    assert checked.json()["dictionary"] == 50


def test_the_new_dataset_dialog_makes_a_dictionary(client, store):
    page = client.get("/datasets/local").text
    assert 'name="type" value="regular"' in page and 'data-type="dictionary"' in page
    made = client.post("/datasets/local/new", data={"name": "towns", "type": "dictionary"},
                       files={"file": ("t.csv", b"id,name\n1,Kyiv\n")}, follow_redirects=False)
    assert made.status_code == 303 and store.get("towns").kind == "dictionary"
    refused = client.post("/datasets/local/new", data={"name": "bad", "type": "dictionary"},
                          files={"file": ("t.csv", b"city_id,city\n1,Kyiv\n")})
    assert refused.status_code == 400 and "needs an `id` column" in refused.text


def test_a_dashboard_holds_the_dictionary_its_calcs_look_up():
    text = ("name: D\ncalcs:\n  orders:\n    city: {formula: 'lookup(city_id, common:cities)'}\n"
            "charts:\n  p: {type: pie, dataset: orders, title: P, column: city}\nlayout:\n  - ['@40', p]\n")
    assert Dashboard.dataset_names(text, "sales") == {"orders", "common:cities"}
    # An inline dictionary is the dashboard's own: it holds nothing.
    assert "cities" not in Dashboard.dataset_names(INLINE)


# --- a level as a chart's dimension ---------------------------------------------------

_LEVELS = INLINE.replace(
    "  t: {type: table, dataset: orders, title: T, columns: [city], measures: [total], sort: [city]}",
    "  t: {type: table, dataset: orders, title: T, columns: [city.region], measures: [total], sort: [city.region]}\n"
    "  lp: {type: pie, dataset: orders, title: LP, column: city.region, calc: total}\n"
    "  lb: {type: bar, dataset: orders, title: LB, x: city.region, calc: total}",
).replace('["@40", p, b, t]', '["@40", p, b, t, lp, lb]')


def test_a_table_groups_by_a_level():
    """`city.region` is a column of its own: each row's city's region. An id
    with no city (9) and no id at all are Unknown."""
    rows = _rows(Dashboard.from_yaml(_LEVELS).render_cell("t"))
    assert rows == [["East", "17"], ["West", "25"], ["Unknown", "3"]]


def test_a_pie_and_a_bar_group_by_a_level_and_a_click_filters_on_it():
    dash = Dashboard.from_yaml(_LEVELS)
    assert set(re.findall(r'class="label">([^<]*)', dash.render_cell("lp"))) >= {"East", "West"}
    tokens = set(re.findall(r"lb\|[^\"']*", dash.render_cell("lb")))
    assert {"lb|city.region=West", "lb|city.region=East", "lb|city.region=∅"} <= tokens
    assert _rows(dash.render_cell("t", cf_tokens=["lb|city.region=West"])) == [["West", "25"]]
    # Unknown: the ids with no city, and no id.
    assert _rows(dash.render_cell("t", cf_tokens=["lb|city.region=∅"])) == [["Unknown", "3"]]


def test_an_item_with_no_value_at_the_level_is_unknown():
    text = _LEVELS.replace("    2,Lviv,West\n", "    2,Lviv,\n")
    rows = _rows(Dashboard.from_yaml(text).render_cell("t"))
    assert rows == [["East", "17"], ["West", "5"], ["Unknown", "23"]]


def test_a_level_that_does_not_exist_is_an_error():
    dash = Dashboard.from_yaml(_LEVELS.replace("columns: [city.region]", "columns: [city.country]")
                               .replace("sort: [city.region]", "sort: []"))
    assert "&#x27;city.country&#x27;: dictionary &#x27;cities&#x27; has no level &#x27;country&#x27;" \
        in dash.render_cell("t")
    no_dict = Dashboard.from_yaml(_LEVELS.replace("columns: [city.region]", "columns: [amount.region]")
                                  .replace("sort: [city.region]", "sort: []"))
    assert "&#x27;amount&#x27; has no dictionary" in no_dict.render_cell("t")


def test_a_column_the_data_lacks_is_an_error_on_every_chart():
    """It was dropped by a table without a word, which then showed one total."""
    text = (_LEVELS.replace("columns: [city.region]", "columns: [nope]").replace("sort: [city.region]", "sort: []")
            .replace("column: city.region", "column: nope"))
    dash = Dashboard.from_yaml(text)
    for cid in ("t", "lp"):
        assert "the dataset &#x27;orders&#x27; has no column &#x27;nope&#x27;" in dash.render_cell(cid)


def test_a_tree_column_has_no_levels():
    import sys
    sys.path.insert(0, "tests")
    from test_tree import TREE

    dash = Dashboard.from_yaml(TREE.replace("columns: [unit], measures: [total], sort: [-total]",
                                            "columns: [unit.region], measures: [total]"))
    assert "&#x27;unit.region&#x27;: a tree column has no levels" in dash.render_cell("t")


def test_a_level_is_read_through_its_column():
    """What a chart reads (the uses index's source, `columns_read`) is `city`
    for `city.region` — and so `city_id`, behind it — never the level."""
    from fireflyer.params import columns_read

    dash = Dashboard.from_yaml(_LEVELS)
    cfg, calcs_ = dash.chart_configs["t"], dash.calc_sets["orders"]
    names = columns_read(cfg.cls.PARAMS, cfg.kwargs, calcs_)
    assert "city" in names and not any("." in c for c in names)
    assert "city_id" in calcs_.dataset_columns(names)


def test_the_editor_folds_the_levels_under_their_column():
    """A chart's dimension field and the table's lists offer a level, folded
    under its column, as the filter's column picker does."""
    pie = config_edit.build_form(_LEVELS, "lp").split('data-param="column"')[1]
    assert 'name="column" value="city.region" hidden' in pie
    assert re.search(r'data-column="city"[^>]*>.*?<details class="ff-colpick-levels".*?data-column="city.region"', pie, re.S)
    table = config_edit.build_form(_LEVELS, "t").split('data-param="columns"')[1]
    assert re.search(r'data-value="city"[^>]*>.*?<details class="ff-colpick-levels">.*?data-value="city.region"', table, re.S)
