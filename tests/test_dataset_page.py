"""The dataset's page: a list of its columns and an inspector of the one picked
(`web/dataset_view.py`), the tags a column has (`tags:` in its mapping, and the
ones Fireflyer gives it), the profile of its values counted at build, and the
check of a formula before it is saved."""

import json
import re

import pytest
from fastapi.testclient import TestClient

from fireflyer import column_map as cm
from fireflyer.datasets import DatasetStore
from fireflyer.storage import LocalObjectStore
from fireflyer.web import app as app_mod
from fireflyer.web import portal

CSV = (b"id,status,amount,segment,day\n"
       b"1,paid,10,consumer,2026-06-01\n2,paid,15,,2026-06-02\n3,open,5,business,2026-06-02\n"
       b"4,paid,30,consumer,2026-06-04\n")
MAPPING = """columns:
  id:
    formula: id
  status:
    formula: status
    name: Order status
    description: How far the order got.
    tags: [sales]
  amount:
    formula: to_number(amount)
    tags: [money, sales]
  segment:
    formula: segment
  day:
    formula: str2dt(day, YYYY-MM-DD)
"""


@pytest.fixture
def store(tmp_path):
    s = DatasetStore(LocalObjectStore(str(tmp_path / "objects")))
    s.create("orders", CSV)
    s.remap("orders", MAPPING)
    return s


# --- tags in the mapping ---------------------------------------------------------


def test_a_column_has_tags_written_after_its_texts():
    rules = cm.parse(MAPPING, ["id", "status", "amount", "segment", "day"])
    assert rules[2].tags == ("money", "sales")
    assert "    tags: [money, sales]\n" in cm.dump(rules)
    assert cm.parse(cm.dump(rules), ["id", "status", "amount", "segment", "day"]) == rules


def test_hidden_is_the_service_column():
    """`hidden` is the tag the page shows for `service: true`: either reads as it."""
    rule = cm.parse("columns:\n  a:\n    formula: a\n    tags: [hidden, geo]\n", ["a"])[0]
    assert rule.service and rule.tags == ("geo",)
    assert cm.dump([rule]) == "columns:\n  a:\n    formula: a\n    tags: [geo]\n    service: true\n"


@pytest.mark.parametrize("tags, error", [
    ("geo", "`tags` is a list"),
    ("[Geo]", "lower-case letters, digits and -"),
    ("[two words]", "lower-case letters, digits and -"),
    (f"[{'x' * 31}]", "at most 30 characters"),
])
def test_a_tag_is_a_short_lower_case_name(tags, error):
    with pytest.raises(cm.MappingError, match=re.escape(error)):
        cm.parse(f"columns:\n  a:\n    formula: a\n    tags: {tags}\n", ["a"])


def test_a_tag_change_needs_no_build():
    assert cm.only_labels_differ(MAPPING, MAPPING.replace("tags: [sales]", "tags: [sales, kpi]"))


def test_the_group_s_tags_are_counted_for_the_tag_field(store):
    assert store.tags() == {"money": 1, "sales": 2}


# --- the profile, counted at build --------------------------------------------------


def test_the_build_counts_each_column_s_values(store):
    profile = store.profile("orders")
    assert profile["status"] == {"empty": 0, "top": [["paid", 3], ["open", 1]]}
    assert profile["segment"]["empty"] == 1
    assert profile["amount"] == {"empty": 0, "min": "5", "max": "30"}           # no value twice: no bars
    assert profile["day"]["min"] == "2026-06-01 00:00 UTC" and profile["day"]["max"] == "2026-06-04 00:00 UTC"
    assert "top" not in profile["id"]


def test_a_formula_is_checked_on_the_upload_before_it_is_saved(store):
    found = store.preview("orders", MAPPING.replace("formula: segment", "formula: to_bool(segment)"), "segment")
    assert found["dtype"] == "Boolean"
    with pytest.raises(cm.MappingError, match="to_numbr"):
        store.preview("orders", MAPPING.replace("to_number(amount)", "to_numbr(amount)"), "amount")


# --- the view ------------------------------------------------------------------------


def _page(store, **kw):
    ds = store.get("orders")
    return portal.columns_page(ds, store.mapping("orders"), store.versions("orders"), store.examples("orders"),
                               {"status": [("/d/local/S", "S")]}, distinct=store.distinct("orders"),
                               profile=store.profile("orders"), **kw)


def test_the_list_is_a_z_by_the_name_shown_with_what_a_filter_reads(store):
    html = _page(store)
    keys = re.findall(r'<a class="ds-item[^"]*" href="\?column=(\w+)"', html)
    assert keys == ["amount", "day", "id", "status", "segment"]       # "Order status" sorts as O
    item = re.search(r'<a class="ds-item" href="\?column=amount".*?>', html, re.S).group(0)
    assert 'data-kind="number"' in item and 'data-order="2"' in item and 'data-tags="money sales"' in item
    assert 'data-auto="nodesc notused"' in item
    segment = re.search(r'<a class="ds-item" href="\?column=segment".*?>', html, re.S).group(0)
    assert 'data-auto="nodesc notused empty"' in segment


def test_the_dataset_s_entry_is_picked_with_no_column(store):
    html = _page(store)
    assert '<section class="ds-card" data-key="">' in html and '<section class="ds-card" data-key="status" hidden>' in html
    assert "4 columns have no description" in html and "1 column has empty values" in html
    picked = _page(store, selected="status")
    assert '<section class="ds-card" data-key="" hidden>' in picked
    assert '<section class="ds-card" data-key="status">' in picked


def test_a_column_s_inspector_shows_its_values_and_tags(store):
    card = re.search(r'<section class="ds-card" data-key="status".*?</section>', _page(store), re.S).group(0)
    assert '<span class="ds-bar-label" title="paid">paid</span>' in card and '<span class="ds-bar-share">75%</span>' in card
    assert '<span class="ds-tag">sales</span>' in card
    assert '<a href="/d/local/S">S</a>' in card
    amount = re.search(r'<section class="ds-card" data-key="amount".*?</section>', _page(store), re.S).group(0)
    assert '<span class="ds-fn">to_number</span>(amount)' in amount
    assert '<div class="ds-range"><span>5</span><span class="ds-range-line"></span><span>30</span></div>' in amount
    assert 'class="ds-tag is-auto"' in amount and "no description" in amount


def test_someone_else_s_page_has_nothing_to_edit_and_no_hidden_column(store):
    store.remap("orders", MAPPING.replace("    formula: segment\n", "    formula: segment\n    service: true\n"))
    ds = store.get("orders")
    html = portal.columns_page(ds, store.mapping("orders"), store.versions("orders"), {}, {}, service=False,
                               editable=False)
    assert "?column=segment" not in html and "ds-edit" not in html


# --- the routes ----------------------------------------------------------------------


@pytest.fixture
def client(store, monkeypatch):
    monkeypatch.setattr(app_mod, "_datasets_in", lambda group: store)
    return TestClient(app_mod.app)


def test_the_page_opens_on_the_column_in_the_link(client):
    page = client.get("/datasets/local/orders?column=amount").text
    assert '<section class="ds-card" data-key="amount">' in page
    data = json.loads(re.search(r'id="ds-data">(.*?)</script>', page, re.S).group(1))
    assert data["tags"] == {"money": 1, "sales": 2} and data["empties"] == ["segment"]
    assert data["rules"][2]["tags"] == ["money", "sales"]


def test_view_mode_is_drawn_again_for_an_unsaved_mapping(client):
    unsaved = MAPPING.replace("name: Order status", "name: State")
    html = client.post("/datasets/local/orders/view", data={"mapping": unsaved, "column": "status"}).text
    assert "<h2>State</h2>" in html and '<section class="ds-card" data-key="status">' in html


def test_the_column_check_says_what_a_formula_gives_or_why_not(client):
    ok = client.post("/datasets/local/orders/column/check",
                     data={"mapping": MAPPING, "column": "amount"}).json()
    assert (ok["kind"], ok["word"], ok["min"], ok["max"]) == ("number", "number", "5", "30")
    bad = client.post("/datasets/local/orders/column/check",
                      data={"mapping": MAPPING.replace("to_number(amount)", "to_numbr(amount)"), "column": "status"})
    assert bad.status_code == 400 and bad.json()["column"] == "amount"
