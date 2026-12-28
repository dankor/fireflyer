"""A column's name and description: kept in the dataset's mapping (`name:`,
`description:` beside `formula:`), shown in place of the key wherever a column
shows — charts, filters, pickers, completion, the assistant — and a change to
them alone is a new version with no build."""

import re

import pytest

from fireflyer import column_map as cm
from fireflyer import datasets as datasets_mod
from fireflyer import yaml_assist
from fireflyer.dashboard import Dashboard
from fireflyer.datasets import DatasetStore
from fireflyer.params import ColumnParam, ListParam, ParamContext, filter_fields
from fireflyer.storage import LocalObjectStore
from fireflyer.web.chat import _datasets_block

CSV = b"id,status,amount\n1,paid,11\n2,paid,178\n3,refunded,13\n"
MAPPING = """columns:
  id:
    formula: to_number(id)
  status:
    formula: status
    name: Order status
    description: How far the order got.
  amount:
    formula: to_number(amount)
"""


@pytest.fixture
def store(tmp_path):
    s = DatasetStore(LocalObjectStore(str(tmp_path / "objects")))
    s.create("orders", CSV)
    s.remap("orders", MAPPING)
    return s


# --- the mapping ---------------------------------------------------------------


def test_the_mapping_reads_and_writes_a_name_and_a_description():
    rules = cm.parse(MAPPING, ["id", "status", "amount"])
    assert rules[1] == cm.Rule("status", "status", False, "Order status", "How far the order got.")
    assert cm.dump(rules) == MAPPING


def test_a_description_of_more_lines_is_a_block():
    rule = cm.Rule("s", "s", description="One.\nTwo.")
    text = cm.dump([rule])
    assert "    description: |-\n      One.\n      Two.\n" in text
    assert cm.parse(text, ["s"]) == [rule]


@pytest.mark.parametrize("spec, problem", [
    ("{name: " + "x" * 61 + "}", "`name` is at most 60 characters"),
    ("{description: " + "x" * 501 + "}", "`description` is at most 500 characters"),
    ('{name: "a\\nb"}', "`name` is one line"),
    ("{name: [a]}", "`name` is text"),
    ("{label: a}", "takes formula, name, description, tags, service"),
])
def test_a_name_and_a_description_have_limits(spec, problem):
    with pytest.raises(cm.MappingError, match=re.escape(problem)):
        cm.parse(f"columns:\n  s: {spec}\n", ["s"])


def test_a_name_in_any_script_and_case_is_kept():
    rules = cm.parse("columns:\n  s: {name: Статус ЗАМОВЛЕННЯ}\n  t: {name: Статус ЗАМОВЛЕННЯ}\n", ["s", "t"])
    assert [r.label for r in rules] == ["Статус ЗАМОВЛЕННЯ"] * 2       # not unique: two may share one


def test_a_name_alone_is_not_read_as_a_mapping_from_before_formulas():
    text = "columns:\n  status:\n    name: Order status\n"
    assert cm.upgrade(text) == "columns:\n  status:\n    formula: status\n    name: Order status\n"


def test_only_names_and_descriptions_differ():
    other = MAPPING.replace("How far the order got.", "Paid, shipped or refunded.")
    assert cm.only_labels_differ(MAPPING, other)
    assert not cm.only_labels_differ(MAPPING, MAPPING.replace("formula: status", "formula: id"))


# --- the store -----------------------------------------------------------------


def test_the_dataset_gives_each_column_its_name_and_description(store):
    columns = {c.name: c for c in store.get("orders").columns}
    assert (columns["status"].label, columns["status"].description) == ("Order status", "How far the order got.")
    assert (columns["id"].label, columns["id"].description) == ("", "")


def test_the_dataset_page_lists_a_column_by_its_name_and_shows_its_description(store):
    from fireflyer.web import portal
    ds = store.get("orders")
    html = portal.columns_page(ds, store.mapping("orders"), store.versions("orders"), {}, {})
    # The list: the name, the key under it — a column with no name shows its key alone.
    item = re.search(r'<a class="ds-item" href="\?column=status".*?</a>', html, re.S).group(0)
    assert '<span class="ds-item-name">Order status</span>' in item and '<span class="ds-key">status</span>' in item
    assert '<span class="ds-item-name">amount</span>' in html
    # The inspector: the name over the description.
    card = re.search(r'<section class="ds-card" data-key="status" hidden>.*?</section>', html, re.S).group(0)
    assert "<h2>Order status</h2>" in card and '<p class="ds-lead">How far the order got.</p>' in card
    assert html.count('<p class="ds-lead">') == 1                # only a column with a description


def test_a_new_name_is_the_next_version_with_no_build(store, monkeypatch):
    before = store.get("orders")
    data = store._store.get(datasets_mod._data_key("orders"))

    def no_read(*args, **kwargs):
        raise AssertionError("a text change must not read the upload again")

    monkeypatch.setattr(datasets_mod, "_read", no_read)
    ds = store.remap("orders", MAPPING.replace("Order status", "State"))
    assert ds.version != before.version and not ds.building and not ds.error
    assert {c.name: c.label for c in ds.columns}["status"] == "State"
    assert ds.rows == before.rows
    assert store._store.get(datasets_mod._data_key("orders")) == data     # the same built data


# --- what a viewer reads -------------------------------------------------------


def _dashboard(store, charts: str, calcs: str = "") -> str:
    yaml = f"name: t\n{calcs}charts:\n{charts}layout:\n  - ['@30', c]\n"
    return Dashboard.from_yaml(yaml, datasets=store).to_html()


def test_a_tables_header_shows_the_name_and_the_description(store):
    html = _dashboard(store, "  c: {type: table, title: T, dataset: orders, columns: [status, amount]}\n")
    assert "Order status" in html and "How far the order got." in html
    assert ">amount<" in html                                   # no name: the key


def test_a_pies_tooltip_names_the_column(store):
    html = _dashboard(store, "  c: {type: pie, title: T, dataset: orders, column: status}\n")
    assert ('<span class="fireflyer-pie-tooltip-col">Order status</span><span class="fireflyer-pie-tooltip-sep">·'
            '</span><span class="fireflyer-pie-tooltip-item">paid</span>') in html
    assert '<div class="fireflyer-pie-tooltip-desc">How far the order got.</div>' in html


def test_a_column_calc_over_the_column_wins(store):
    calcs = "calcs:\n  orders:\n    status: {formula: status, name: State}\n"
    html = _dashboard(store, "  c: {type: pie, title: T, dataset: orders, column: status}\n", calcs)
    assert 'tooltip-col">State<' in html and "How far the order got." in html   # its own name, the description kept


def test_the_filter_panel_shows_the_name_and_the_description_on_hover(store):
    yaml = ("name: t\nfilters:\n  - {column: status, op: in, values: [paid]}\n"
            "charts:\n  c: {type: pie, title: T, dataset: orders, column: status}\nlayout:\n  - ['@30', c]\n")
    html = Dashboard.from_yaml(yaml, datasets=store).to_html()
    assert '<span class="col-name" title="How far the order got.">Order status</span>' in html


# --- the editor and the assistant -------------------------------------------------


TEXTS = {"status": ("Order status", "How far the order got.")}


def test_a_column_picker_shows_the_key_then_the_name():
    html = ColumnParam("column", "Column").render("", ParamContext(columns=["status", "id"], column_texts=TEXTS))
    assert ('data-column="status" data-label="Order status" title="How far the order got.">'
            '<span class="ff-colpick-name">status</span><span class="ff-colpick-label">Order status</span>') in html
    assert 'data-column="id"><span class="ff-colpick-name">id</span></button>' in html


def test_a_list_and_a_filter_row_show_the_name_too():
    ctx = ParamContext(columns=["status"], column_texts=TEXTS)
    listed = ListParam("columns", "Columns", reads="columns").render(["status"], ctx)
    assert '<span class="ff-list-name">status</span><span class="ff-colpick-label">Order status</span>' in listed
    assert 'data-label="Order status"' in filter_fields(["status"], texts=TEXTS)


def test_completion_knows_each_columns_name(store):
    found = yaml_assist.schema("name: t\n", store)
    assert found["columns"]["orders"] == {"status": {"name": "Order status", "description": "How far the order got."}}


def test_the_assistant_reads_what_a_column_means():
    block = _datasets_block([{"name": "orders", "columns": [
        {"name": "status", "dtype": "String", "label": "Order status", "description": "How far\nit got."},
        {"name": "id", "dtype": "Int64"},
    ]}])
    assert "- orders: status:String, id:Int64\n  - status: \"Order status\" — How far it got." in block


def test_a_dictionary_level_takes_the_dictionarys_name_and_description(tmp_path):
    s = DatasetStore(LocalObjectStore(str(tmp_path / "objects")))
    s.create("cities", b"city_id,city,region\n1,Kyiv,East\n2,Lviv,West\n")
    s.remap("cities", "type: dictionary\ncolumns:\n  id: city_id\n  name: city\n"
                      "  region: {formula: region, name: Region, description: The part of the country.}\n")
    s.create("orders", b"city_id,amount\n1,10\n2,20\n")
    s.remap("orders", "columns:\n  city: {formula: 'lookup(city_id, cities)', name: City}\n"
                      "  amount: to_number(amount)\n")
    html = _dashboard(s, "  c: {type: pie, title: T, dataset: orders, column: city.region}\n")
    assert 'tooltip-col">Region<' in html and "The part of the country." in html
