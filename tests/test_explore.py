"""Explore mode of a dataset's page: ask about the data, answered with charts.
The thread is one dashboard YAML; each answer adds a chart (`web/explore.md`,
`chat.cards`), drawn without the editor's controls (`/execute?editing=0`),
and the thread can become a dashboard (`/d/<group>/new` with `yaml_text`).
The assistant is faked — no test calls a live API."""

import json
import re
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from fireflyer.datasets import DatasetStore
from fireflyer.storage import LocalObjectStore
from fireflyer.web import app as app_mod
from fireflyer.web import chat as chat_mod
from fireflyer.web import dataset_view, portal

CSV = (b"id,channel,amount,day,segment\n"
       b"1,web,10,2026-06-01,a\n2,shop,15,2026-06-02,\n3,web,5,2026-06-02,b\n4,shop,8,2026-06-03,a\n")
THREAD = 'name: "Explore orders"\ncharts: {}\nlayout: []\n'
ANSWER = """name: "Explore orders"
calcs:
  orders:
    revenue: {agg: sum, formula: amount}
    rows: {agg: count}
charts:
  by_channel:
    type: bar
    dataset: orders
    title: Revenue by channel
    x: channel
    calc: revenue
layout:
  - ["@40", "by_channel"]
"""


@pytest.fixture
def store(tmp_path):
    s = DatasetStore(LocalObjectStore(str(tmp_path / "objects")))
    s.create("orders", CSV)
    s.remap("orders", "columns:\n  id: {formula: id}\n  channel: {formula: channel}\n"
                      "  amount: {formula: to_number(amount)}\n  day: {formula: 'str2dt(day, YYYY-MM-DD)'}\n"
                      "  segment: {formula: segment}\n")
    return s


@pytest.fixture
def client(store, tmp_path, monkeypatch, app_state):
    """Paths mode, one path `demo`: its dashboards a folder, its datasets `store`."""
    base = tmp_path / "paths"
    (base / "demo").mkdir(parents=True)
    monkeypatch.setattr(app_mod, "PATHS_BASE", str(base))
    monkeypatch.setattr(app_mod, "_DATA_BASE", str(tmp_path / "data"))
    app_state("store", None)
    monkeypatch.setattr(app_mod, "_datasets_in", lambda group: store)
    return TestClient(app_mod.app)


class _FakeClient:
    """Answers each turn with the next queued content; keeps what it was sent."""

    def __init__(self, *contents):
        self.contents = list(contents)
        self.sent = []
        self.messages = self

    def create(self, **kwargs):
        self.sent.append(kwargs["messages"])
        return SimpleNamespace(content=self.contents.pop(0))


def _answer(yaml_text):
    return [SimpleNamespace(type="text", text="A bar chart of revenue by channel."),
            SimpleNamespace(type="tool_use", id="t1", name="update_dashboard",
                            input={"yaml": yaml_text, "summary": ""})]


# --- what the assistant is told, and what an answer added --------------------------


def test_an_explore_turn_names_the_dataset_and_the_columns_picked():
    turn = chat_mod._user_turn("Revenue by channel", THREAD, [], "orders", ["amount", "channel"])
    assert turn.startswith("# Explore mode")
    assert "the dataset `orders`" in turn and "`calcs: orders:`" in turn
    assert "The user points at these columns: `amount`, `channel`." in turn
    assert "Revenue by channel" in turn and THREAD in turn
    # A dashboard's chat is told nothing of it.
    assert "Explore mode" not in chat_mod._user_turn("hi", THREAD, [])


def test_an_answer_names_the_charts_it_added_with_their_yaml():
    found = chat_mod.cards(THREAD, ANSWER)
    assert found["added"] == ["by_channel"]
    snippet = found["snippets"]["by_channel"]
    # Its block and the calc it names — not the thread's other calcs.
    assert "by_channel:" in snippet and "revenue:" in snippet and "rows:" not in snippet
    assert chat_mod.cards(ANSWER, ANSWER) == {"added": [], "snippets": {}}


# --- the routes ------------------------------------------------------------------------


def test_a_turn_of_the_thread_answers_with_its_new_chart(client, monkeypatch):
    fake = _FakeClient(_answer(ANSWER))
    monkeypatch.setattr(app_mod, "CHAT_ENABLED", True)
    monkeypatch.setattr(chat_mod, "_client", fake)
    out = client.post("/chat", json={"message": "Revenue by channel", "yaml": THREAD,
                                     "dataset": "orders", "columns": ["amount"]},
                      headers={"X-FF-Group": "demo"}).json()
    assert out["ok"] and out["yaml"] == ANSWER and out["added"] == ["by_channel"]
    assert "revenue:" in out["snippets"]["by_channel"]
    asked = fake.sent[0][-1]["content"]
    assert "the dataset `orders`" in asked and "`amount`" in asked
    assert "- orders: id:" in asked           # the schema, never a row


def test_the_thread_is_drawn_without_the_editors_controls(client):
    def drawn(query):
        html = client.post(f"/execute{query}", content=ANSWER, headers={"X-FF-Group": "demo"}).json()["html"]
        return html.split("</style>")[-1]            # the markup, not the dashboard's CSS
    editing, viewing = drawn(""), drawn("?editing=0")
    assert 'name="editing"' in editing and "fireflyer-add-row" in editing
    assert 'name="editing"' not in viewing and "fireflyer-add-row" not in viewing
    assert '"cid": "by_channel"' in viewing            # the page finds a row's chart by it


def test_the_page_has_explore_only_while_the_assistant_is_on(client, monkeypatch):
    monkeypatch.setattr(app_mod, "CHAT_ENABLED", False)
    page = client.get("/datasets/demo/orders").text
    assert 'data-mode="explore"' not in page and 'id="dx-data"' not in page
    monkeypatch.setattr(app_mod, "CHAT_ENABLED", True)
    page = client.get("/datasets/demo/orders").text
    assert 'data-mode="explore" title="Explore: ask about the data"' in page
    data = json.loads(re.search(r'id="dx-data">(.*?)</script>', page, re.S).group(1))
    assert data == {"group": "demo", "name": "orders", "saveTo": "/d/demo/new"}
    starters = re.search(r'data-starters="([^"]*)"', page).group(1).replace("&#34;", '"')
    assert json.loads(starters)[0] == "Sum of amount by channel"
    assert "dataset-explore.css" in page and '"fireflyer/dataset-explore"' in page


def test_the_thread_becomes_a_dashboard_under_the_name_given(client):
    res = client.post("/d/demo/new", data={"name": "Channels", "yaml_text": ANSWER, "source": "demo"},
                      follow_redirects=False)
    assert res.status_code == 303 and res.headers["location"] == "/d/demo/channels"
    saved = app_mod._dashboards_in("demo").get("channels").yaml
    assert saved.startswith('name: "Channels"\n') and "by_channel:" in saved
    # A thread with no `name:` the store accepts — or YAML that isn't a dashboard — is refused.
    assert client.post("/d/demo/new", data={"name": "Broken", "yaml_text": "charts: [\n"}).status_code == 400


def test_someone_elses_dataset_has_a_view_and_explore_switch(store):
    ds = store.get("orders")
    page = portal.render_dataset_detail(ds, readonly=True, explore=portal.explore_data("sales", "orders"))
    switch = re.search(r'id="ds-modes".*?</div>', page).group(0)
    assert re.findall(r'data-mode="(\w+)"', switch) == ["view", "explore"]
    assert "htmx@" in page and "dataset-explore.js" in page
    assert 'data-mode="explore"' not in portal.render_dataset_detail(ds, readonly=True)


# --- the first questions -----------------------------------------------------------------


def _item(key, kind, distinct=None, auto=()):
    return dataset_view.Item(key=key, shown=key, kind=kind, kind_word=kind, kind_icon="", order=0, formula="",
                             auto=list(auto), values={"distinct": distinct})


def test_the_first_questions_come_from_the_columns():
    found = [_item("amount", "number"), _item("day", "date"), _item("id", "text", 400),
             _item("lat", "number"), _item("segment", "text", 3, auto=["empty"])]
    assert dataset_view.starters(found) == [
        "Sum of amount by segment", "Rows by week of day", "Share of rows by segment", "Rows with no segment"]
    # An id is no category, a latitude no amount.
    assert dataset_view.starters([_item("id", "text", 400), _item("lat", "number")]) == []
