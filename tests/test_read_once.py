"""What a request reads once, and when it reads again.

A big dashboard's YAML is parsed once for each text. A managed dictionary is
read and checked once for each build. A render opens each Parquet file once.
The data is still fresh: a changed text, a new build and the next render read
again, and access is checked on each request."""

import polars as pl
import pytest
import yaml

from fireflyer import dashboard as dashboard_mod
from fireflyer import dictionaries, scan as scan_mod
from fireflyer.dashboard import Dashboard, DashboardError
from fireflyer.datasets import DatasetStore
from fireflyer.dictionaries import Dictionary, with_names
from fireflyer.filters import KEY_SEP, Filter
from fireflyer.scan import NoAccess
from fireflyer.storage import LocalObjectStore

TEXT = """name: Board
charts:
  t:
    type: table
    title: Orders
    dataset: orders
    columns: [city, amount]
    filters: [{column: city, op: in, values: ['1']}]
layout:
  Overview:
    - ['@40', t]
"""


@pytest.fixture(autouse=True)
def _fresh():
    dashboard_mod._parsed.cache_clear()
    dictionaries._checked_build.cache_clear()
    yield
    dashboard_mod._parsed.cache_clear()
    dictionaries._checked_build.cache_clear()


@pytest.fixture
def store(tmp_path):
    s = DatasetStore(LocalObjectStore(str(tmp_path / "objects")))
    s.create("cities", b"city_id,city\n1,Kyiv\n2,Lviv\n")
    s.remap("cities", "type: dictionary\ncolumns:\n  id: city_id\n  name: city\n")
    s.create("orders", b"city_id,amount\n1,10\n2,20\n7,1\n")
    s.remap("orders", "columns:\n  city: lookup(city_id, cities)\n  amount: to_number(amount)\n")
    return s


# --- the dashboard's YAML: parsed once for each text ----------------------------

def test_each_dashboard_gets_its_own_copy_of_a_text_parsed_once():
    first = Dashboard.from_yaml(TEXT)
    first.chart_configs["t"].kwargs["columns"].append("status")
    first.chart_configs["t"].kwargs["filters"][0]["values"].append("2")
    second = Dashboard.from_yaml(TEXT)
    assert second.chart_configs["t"].kwargs["columns"] == ["city", "amount"]
    assert second.chart_configs["t"].kwargs["filters"][0]["values"] == ["1"]
    assert dashboard_mod._parsed.cache_info().hits == 1


def test_a_changed_text_is_parsed_again():
    Dashboard.from_yaml(TEXT)
    changed = Dashboard.from_yaml(TEXT.replace("title: Orders", "title: Sales"))
    assert changed.chart_configs["t"].kwargs["title"] == "Sales"
    assert dashboard_mod._parsed.cache_info().misses == 2


def test_one_text_is_read_for_each_group_and_viewer_on_its_own():
    """The memo holds the text's data only: each dashboard names its datasets
    from its own group, and its reader's grants apply to it alone."""
    class Reader:
        def __init__(self, home):
            self.home = home

        def normalize(self, ref):
            return dashboard_mod.groups.normal(ref, self.home)

        def source(self, ref):
            return f"{self.home}/{ref}", None

    text = TEXT.replace("dataset: orders", "dataset: sales:orders")
    mine = Dashboard.from_yaml(text, datasets=Reader("sales"))
    theirs = Dashboard.from_yaml(text, datasets=Reader("hr"))
    assert mine.chart_configs["t"].kwargs["dataset"] == "orders"
    assert theirs.chart_configs["t"].kwargs["dataset"] == "sales:orders"
    mine.as_role("viewer", {"orders": [{"column": "amount", "op": "in", "values": [10]}]})
    assert theirs._role_filters("sales:orders") == []


def test_a_tab_there_twice_still_fails_after_the_charts_are_checked():
    twice = TEXT + "  Overview: []\n"
    for _ in range(2):                          # parsed, then from the memo
        with pytest.raises(DashboardError, match="the tab 'Overview' is there more than once"):
            Dashboard.from_yaml(twice)
    with pytest.raises(DashboardError, match="unknown"):
        Dashboard.from_yaml(twice.replace("type: table", "type: nothing"))


@pytest.mark.parametrize("text", ["just text", "- a list", "", "42"])
def test_a_text_whose_top_is_no_mapping_says_so(text):
    for _ in range(2):                          # parsed, then from the memo
        with pytest.raises(DashboardError, match="top-level must be a mapping"):
            Dashboard.from_yaml(text)


@pytest.mark.parametrize("loader", [yaml.SafeLoader, getattr(yaml, "CSafeLoader", yaml.SafeLoader)])
def test_both_loaders_refuse_python_tags_and_broken_yaml(monkeypatch, loader):
    monkeypatch.setattr(dashboard_mod.column_map, "_LOADER", loader)
    with pytest.raises(DashboardError, match="invalid YAML"):
        Dashboard.from_yaml(TEXT + "x: !!python/object/apply:os.system ['true']\n")
    with pytest.raises(DashboardError, match="invalid YAML"):
        Dashboard.from_yaml(TEXT + "x: [\n")
    assert Dashboard.from_yaml(TEXT).name == "Board"


def test_a_very_long_text_is_not_kept():
    long = TEXT + "# " + "x" * dashboard_mod._KEPT_CHARS + "\n"
    assert Dashboard.from_yaml(long).name == "Board"
    assert dashboard_mod._parsed.cache_info().currsize == 0


# --- a dictionary's keys: built by Polars -----------------------------------------

def _cities():
    # Two items with one name: two keys, told apart by the id.
    return Dictionary("cities", pl.DataFrame({"id": ["2", "1"], "name": ["Springfield", "Springfield"]}))


@pytest.mark.parametrize("values", [["1", "2", "9", None], [1, 2, 9, None]])
def test_keys_keep_one_group_for_each_id_and_unknown_for_the_rest(values):
    fact = pl.DataFrame({"city": values})
    got = with_names(fact.lazy(), {"city": _cities()}).collect()["city"].to_list()
    assert got == [f"Springfield{KEY_SEP}1", f"Springfield{KEY_SEP}2", None, None]


def test_a_list_column_keeps_its_order_and_its_unknown_items():
    fact = pl.DataFrame({"city": [["1", "9", None, "2"], [], None]})
    got = with_names(fact.lazy(), {"city": _cities()}).collect()["city"].to_list()
    assert got == [[f"Springfield{KEY_SEP}1", None, None, f"Springfield{KEY_SEP}2"], [], None]


def test_a_path_gives_the_keys_from_the_unit_to_the_root():
    units = Dictionary("units", pl.DataFrame({"id": ["1", "2"], "name": ["Root", "Leaf"],
                                               "path": [["1"], ["2", "9", "1"]]}), path="path", tree=True)
    got = with_names(pl.DataFrame({"unit": ["2", "1", "9", None]}).lazy(), {"unit": units}).collect()
    assert got["unit"].to_list() == [[f"Leaf{KEY_SEP}2", None, f"Root{KEY_SEP}1"], [f"Root{KEY_SEP}1"], None, None]


def test_a_filter_and_a_panel_read_only_the_items_they_name():
    d = _cities()
    assert d.keys_of(["1", None, "9"]) == {"1": f"Springfield{KEY_SEP}1"}
    named = dictionaries.to_names([Filter("city", "in", ("1", "9", None))], {"city": d})
    assert named[0].values == (f"Springfield{KEY_SEP}1", "", None)
    assert dictionaries.values_text(Filter("city", "in", ("1", "9", None)), {"city": d}) == "Springfield, Unknown, Unknown"


def test_a_level_with_no_value_is_unknown():
    d = Dictionary("cities", pl.DataFrame({"id": ["1", "2", "3"], "name": ["A", "B", "C"], "region": ["East", "", None]}))
    got = dictionaries.with_levels(pl.DataFrame({"city": ["1", "2", "3", "9"]}).lazy(), {"city": d}, ["city.region"])
    assert got.collect()["city.region"].to_list() == ["East", None, None, None]


# --- a managed dictionary: read and checked once for each build -------------------

def _reads(monkeypatch):
    count = {"n": 0}
    checked = dictionaries._checked

    def counted(*args):
        count["n"] += 1
        return checked(*args)
    monkeypatch.setattr(dictionaries, "_checked", counted)
    return count


def test_a_dictionary_is_read_once_for_each_build(monkeypatch, store):
    reads = _reads(monkeypatch)
    dash = Dashboard.from_yaml(TEXT, datasets=store)
    for _ in range(3):
        assert "Kyiv" in dash.render_cell("t")
    assert reads["n"] == 1
    store.replace("cities", b"city_id,city\n1,Kiev\n2,Lviv\n")
    html = Dashboard.from_yaml(TEXT, datasets=store).render_cell("t")
    assert "Kiev" in html and "Kyiv" not in html
    assert reads["n"] == 2


def test_a_dictionary_read_before_is_still_locked_to_a_reader_with_no_access(store):
    dash = Dashboard.from_yaml(TEXT, datasets=store)
    assert "Kyiv" in dash.render_cell("t")
    dash.as_role("guest", {"orders": []})       # orders, but not cities
    assert "Kyiv" not in dash.render_cell("t")


def test_an_inline_dictionary_is_read_each_time(monkeypatch):
    reads = _reads(monkeypatch)
    text = ("name: I\ndatasets:\n  cities: |\n    id,name\n    1,Kyiv\n  orders: |\n    city_id,amount\n    1,10\n"
            "calcs:\n  orders:\n    city: {formula: 'lookup(city_id, cities)'}\n"
            "charts:\n  t: {type: table, dataset: orders, title: T, columns: [city, amount]}\n"
            "layout:\n  - ['@40', t]\n")
    dash = Dashboard.from_yaml(text)
    dash.render_cell("t")
    dash.render_cell("t")
    assert reads["n"] == 2


# --- a render: each Parquet file opened once --------------------------------------

def _opens(monkeypatch):
    opened = []
    real = pl.scan_parquet

    def counted(uri, **kwargs):
        opened.append(str(uri))
        return real(uri, **kwargs)
    monkeypatch.setattr(scan_mod.pl, "scan_parquet", counted)
    return opened


def test_a_render_opens_each_file_once_and_the_next_render_again(monkeypatch, store):
    dash = Dashboard.from_yaml(TEXT, datasets=store)
    dash.render_cell("t")                       # the dictionary's build, read once
    opened = _opens(monkeypatch)
    dash.render_cell("t")
    assert len(opened) == len(set(opened)) == 1
    dash.render_cell("t")
    assert len(opened) == 2


def test_a_render_sees_the_data_built_since_the_one_before(store):
    dash = Dashboard.from_yaml(TEXT, datasets=store)
    assert ">10<" in dash.render_cell("t")
    store.replace("orders", b"city_id,amount\n1,31\n2,20\n")
    html = dash.render_cell("t")
    assert ">31<" in html and ">10<" not in html


def test_outside_a_render_each_scan_opens_the_file(monkeypatch, store):
    opened = _opens(monkeypatch)
    scan_mod.scan("orders", store.source)
    scan_mod.scan("orders", store.source)
    assert len(opened) == 2
