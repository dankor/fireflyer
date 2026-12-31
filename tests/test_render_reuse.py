"""A render reads each dataset's details once, and each dictionary once: the next
render sees a change, a role's access is checked again, and each column keeps
its own tree state."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from dataclasses import replace
import threading
from types import SimpleNamespace

import polars as pl
import pytest

from fireflyer import dictionaries
from fireflyer.dashboard import Dashboard
from fireflyer.datasets import DatasetStore, SqlCatalog
from fireflyer.scan import NoAccess
from fireflyer.storage import LocalObjectStore


_YAML = """name: Reuse test
calcs:
  orders:
    total: {agg: sum, formula: amount}
charts:
  n: {type: number, dataset: orders, title: Rows}
  t: {type: table, dataset: orders, title: Total, columns: [city], measures: [total]}
layout:
  - ['@40', n, t]
"""


@pytest.fixture
def store(tmp_path):
    store = DatasetStore(LocalObjectStore(str(tmp_path)), SqlCatalog(":memory:"))
    store.create("cities", b"id,name\n1,Alpha\n2,Beta\n", dictionary=100)
    store.create("orders", b"city_id,review_id,amount\n1,2,10\n2,1,20\n")
    store.remap("orders", "columns:\n  city: lookup(city_id, cities)\n"
                "  review_city: lookup(review_id, cities)\n  amount: to_number(amount)\n")
    return store


def test_each_render_reads_metadata_once_and_next_render_sees_updates(store, monkeypatch):
    calls, loads = Counter(), Counter()
    original_get, original_load = store.get, dictionaries.load
    def get(name):
        calls[name] += 1
        return original_get(name)
    def load(ref, *args, **kwargs):
        loads[ref] += 1
        return original_load(ref, *args, **kwargs)
    monkeypatch.setattr(store, "get", get)
    monkeypatch.setattr(dictionaries, "load", load)
    dashboard = Dashboard.from_yaml(_YAML, datasets=store)
    before = dashboard.render_cell("t")
    assert "Alpha" in before and "Beta" in before and "failed to render" not in before
    assert calls == {"orders": 1, "cities": 1}
    assert loads == {"cities": 1}
    store.replace("cities", b"id,name\n1,UpdatedAlpha\n2,Beta\n")
    calls.clear()
    loads.clear()
    after = dashboard.render_cell("t")
    assert "UpdatedAlpha" in after and "failed to render" not in after
    assert calls == {"orders": 1, "cities": 1}
    assert loads == {"cities": 1}
    calls.clear()
    loads.clear()
    dashboard.as_role("guest", {"orders": []})
    assert "fireflyer-no-access" in dashboard.render_cell("t")
    assert calls == {"orders": 1}, "the next render did not read fresh metadata"
    assert not loads, "a later render reused a dictionary its viewer cannot read"


def test_concurrent_renders_keep_their_metadata_context(store, monkeypatch):
    viewer = ContextVar("viewer", default="")
    barrier = threading.Barrier(2)
    calls = Counter()
    lock = threading.Lock()
    original_get = store.get
    def get(name):
        label = viewer.get()
        with lock:
            calls[label, name] += 1
        if name == "orders":
            barrier.wait(3)
        meta = original_get(name)
        return replace(meta, description=label) if name == "orders" else meta
    monkeypatch.setattr(store, "get", get)
    dashboard = Dashboard.from_yaml(_YAML, datasets=store)
    def render(label):
        token = viewer.set(label)
        try:
            return dashboard.render_cell("n")
        finally:
            viewer.reset(token)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(render, "viewer-one")
        second = pool.submit(render, "viewer-two")
        one, two = first.result(), second.result()
    assert "viewer-one" in one and "viewer-two" not in one
    assert "viewer-two" in two and "viewer-one" not in two
    assert calls == {("viewer-one", "orders"): 1, ("viewer-one", "cities"): 1,
                     ("viewer-two", "orders"): 1, ("viewer-two", "cities"): 1}


@pytest.fixture
def dictionary_frame():
    return pl.DataFrame({"id": ["1", "2"], "name": ["Alpha", "Beta"],
                         "path": [["1"], ["2", "1"]], "other_path": [["1"], ["2"]]})


def test_shared_dictionary_frame_keeps_independent_scalar_list_and_path_state(dictionary_frame, monkeypatch):
    loads, checks = [], []
    def load(ref, *args):
        loads.append(ref)
        return dictionaries.Dictionary(ref, dictionary_frame)
    monkeypatch.setattr(dictionaries, "load", load)
    def may_read(ref):
        checks.append(ref)
        return True
    result = dictionaries.load_all(
        {"scalar": ("cities", None), "listed": ("cities", None),
         "path": ("cities", "path"), "other": ("cities", "other_path")}, None,
        meta=lambda ref: SimpleNamespace(kind="dictionary"), may_read=may_read,
        schema={"scalar": pl.String, "listed": pl.List(pl.String)},
    )
    assert loads == ["cities"] and checks == ["cities"] * 4
    assert len({id(value) for value in result.values()}) == 4
    assert all(value.frame is dictionary_frame for value in result.values())
    assert not result["scalar"].tree and result["scalar"].path is None
    assert result["listed"].tree and result["listed"].path is None
    assert result["path"].tree and result["path"].path == "path"
    assert result["other"].tree and result["other"].path == "other_path"
    result["other"].path = None
    assert result["path"].path == "path", "one column changed another's tree path"


@pytest.mark.parametrize("failure", ["access", "path"])
def test_reused_frame_still_checks_access_and_each_path(failure, dictionary_frame, monkeypatch):
    loads, checks = [], []
    def load(ref, *args):
        loads.append(ref)
        return dictionaries.Dictionary(ref, dictionary_frame)
    monkeypatch.setattr(dictionaries, "load", load)
    def may_read(ref):
        checks.append(ref)
        return failure != "access" or len(checks) == 1
    expected = NoAccess if failure == "access" else dictionaries.DictionaryError
    with pytest.raises(expected):
        dictionaries.load_all(
            {"first": ("cities", "path"), "second": ("cities", "missing_path")}, None,
            meta=lambda ref: SimpleNamespace(kind="dictionary"), may_read=may_read,
        )
    assert loads == ["cities"] and checks == ["cities"] * 2


def test_a_document_is_parsed_once_for_its_text_and_each_read_gets_its_own_copy(store, monkeypatch):
    from fireflyer import column_map, datasets
    datasets._parsed.cache_clear()
    parses = Counter()
    original = column_map.safe_load
    def safe_load(text):
        parses[text.startswith("name: orders")] += 1
        return original(text)
    monkeypatch.setattr(column_map, "safe_load", safe_load)
    first = store._load("orders")
    second = store._load("orders")
    assert parses[True] == 1                                    # the document, once
    first["description"] = "changed in place"
    first["versions"].clear()
    assert second["description"] == "" and second["versions"]   # copies, not one object
    assert store._load("orders")["versions"]                    # nor the kept one
    # A saved change is a new text: read again, and seen.
    store.remap("orders", "columns:\n  city: lookup(city_id, cities)\n  amount: to_number(amount)\n")
    assert parses[True] >= 2 and "review_city" not in {c.name for c in store.get("orders").columns}
