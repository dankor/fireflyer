"""Route-level tests for the dashboard render endpoints.

The suite is otherwise web-stack-free (pure functions, unit-tested), but the
wiring *between* a control's htmx attributes and the route that serves it has no
other cover: a control can post a perfectly good form field to a route that
silently ignores it, and the response is a valid 200 that simply doesn't change.
That happened, so these tests exercise the endpoints for real.
"""

import html as html_mod
import json
import re

import pytest

from starlette.testclient import TestClient

from fireflyer.web.app import app


@pytest.fixture
def client():
    return TestClient(app)


# These dashboards carry their own data, so the suite doesn't depend on a store
# having been seeded — which it no longer is, and which quietly made these tests
# pass off a leftover file on the developer's disk.
_DATA = """
datasets:
  orders: |
    id,day,status,amount
    1,2026-06-01,paid,42
    2,2026-06-01,pending,15
    3,2026-06-02,paid,80
    4,2026-06-02,shipped,11
    5,2026-06-03,paid,7
    6,2026-06-03,cancelled,30
    7,2026-06-04,pending,12
"""

_YAML = """name: Route test
calcs:
  orders:
    at: {formula: 'str2dt(day, YYYY-MM-DD)'}
    n: {agg: count}
charts:
  b: {type: bar, dataset: orders, title: T, x: at, y: status, calc: n}
layout:
  - ["@40", "b"]
""" + _DATA


def _labels(html):
    return re.findall(r'class="fireflyer-bar-label"[^>]*>([^<]+)<', html)


def _post_cell(client, **extra):
    data = {"yaml_text": _YAML, "cid": "b", "col": "1", "row": "1"}
    data.update(extra)
    response = client.post("/dashboard/cell", data=data)
    assert response.status_code == 200
    return response.text


def test_cell_route_applies_set_grain(client):
    """The grain buttons post `set_grain` to /dashboard/cell; the route has to
    actually apply it. Ignoring it returns a valid 200 that renders the *same*
    cell — a click that does nothing, which is how this broke."""
    default = _labels(_post_cell(client))
    assert len(default) > 1                        # one bar per day in the sample
    assert all(re.fullmatch(r"\d{4}-\d\d-\d\d", d) for d in default)

    yearly = _labels(_post_cell(client, set_grain="b|year"))
    assert len(yearly) == 1                        # every day rolls into one year
    assert re.fullmatch(r"\d{4}", yearly[0])


def test_cell_route_returns_grain_state_out_of_band(client):
    """A cell-scoped swap doesn't touch the page-level inputs, so the changed
    grain has to ride back out-of-band or the next request reverts it."""
    html = _post_cell(client, set_grain="b|year")
    assert 'id="ff-grain-state"' in html
    assert 'hx-swap-oob="true"' in html
    assert 'value="b|year"' in html

    # No grain change: no out-of-band block, just the cell.
    assert "hx-swap-oob" not in _post_cell(client)


def test_cell_route_keeps_existing_grain_tokens(client):
    """Other charts' tokens survive a change to this one."""
    html = _post_cell(client, grain=["other|month"], set_grain="b|year")
    state = re.search(r'id="ff-grain-state"[^>]*>(.*?)</span>', html, re.S).group(1)
    assert 'value="other|month"' in state
    assert 'value="b|year"' in state


_TABLE_YAML = """name: Route test
calcs:
  orders:
    order_count: {name: Orders, agg: count}
    revenue: {name: Revenue, agg: sum, formula: amount}
charts:
  t:
    type: table
    dataset: orders
    title: By status
    columns: [status]
    measures: [order_count, revenue]
    sort: ['-revenue']
    pagination: 2
layout:
  - ["@40", "t"]
""" + _DATA


def _headers(html):
    """Header text only. A described column carries its tooltip card *inside*
    the <th>, so the cell's raw contents are more than the label."""
    # From the chart markup, never the whole response: the stylesheet is inlined
    # into it, so a rule or comment can match a markup pattern (SKILL.md,
    # "Testing them").
    html = html[html.index('<article class="fireflyer-chart') :]
    out = []
    for cell in re.findall(r"<th(?=[ >])[^>]*>(.*?)</th>", html, re.S):
        # Greedy to the last </span>: the card nests spans of its own.
        cell = re.sub(r'<span class="fireflyer-table-tip".*</span>', "", cell, flags=re.S)
        out.append(re.sub(r"<[^>]+>", "", cell).strip())
    return out


def _body_rows(html):
    """Cell text only — a measure cell carries its tooltip card inside the
    <td>, so the cell's raw contents are more than the value."""
    rows = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", html, re.S):
        cells = []
        for cell in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S):
            cell = re.sub(r'<span class="fireflyer-table-tip".*</span>', "", cell,
                          flags=re.S)
            cells.append(re.sub(r"<[^>]+>", "", cell).strip())
        if cells:
            rows.append(cells)
    return rows


def test_table_paging_keeps_its_measures(client):
    """Regression: an aggregated table paged through /chart/table would come
    back as raw rows. That route rebuilds the chart from URL params and has no
    access to the dashboard's `calcs:` block, so the measures simply vanished —
    a 200 with the wrong table in it. The controls post to /dashboard/cell
    instead, which re-parses the YAML and so still has the calcs."""
    # /dashboard returns the skeleton — each cell fetches itself, so the table
    # markup only exists in a cell response.
    first = client.post("/dashboard/cell", data={"yaml_text": _TABLE_YAML, "cid": "t"})
    assert first.status_code == 200
    assert _headers(first.text) == ["status", "Orders", "Revenue"]

    second = client.post(
        "/dashboard/cell",
        data={"yaml_text": _TABLE_YAML, "cid": "t", "table_page": "2"},
    )
    assert second.status_code == 200
    # Still grouped, still the calc's display name — not the raw columns.
    assert _headers(second.text) == ["status", "Orders", "Revenue"]
    assert "amount" not in _headers(second.text)

    # ...and it is genuinely a different page of the same grouping.
    assert _body_rows(second.text) != _body_rows(first.text)


def test_table_search_reaches_the_cell_route(client):
    """The search box posts `table_q`; the route has to read that name."""
    response = client.post(
        "/dashboard/cell",
        data={"yaml_text": _TABLE_YAML, "cid": "t", "table_q": "paid"},
    )
    assert response.status_code == 200
    rows = _body_rows(response.text)
    assert rows and all(row[0] == "paid" for row in rows), rows


_BROKEN_YAML = """name: Route test
calcs:
  orders:
    revenue: {name: Revenue, agg: sum, formula: no_such_column}
    n: {name: Rows, agg: count}
charts:
  broken: {type: pie, dataset: orders, title: Broken, column: status, calc: revenue}
  fine: {type: number, dataset: orders, title: Rows, calc: n}
layout:
  - ["@30", "broken:50", "fine:50"]
""" + _DATA


def test_a_chart_that_cannot_render_returns_an_error_card(client):
    """A cell arrives by htmx, which only swaps a 2xx — so an exception used to
    leave the placeholder spinning forever with the reason buried in the server
    log. The commonest cause is a dashboard that outran its data (a calc naming
    a column the dataset no longer has), which is exactly what someone can fix
    once they can see it."""
    response = client.post(
        "/dashboard/cell", data={"yaml_text": _BROKEN_YAML, "cid": "broken"}
    )
    assert response.status_code == 200, "a non-2xx leaves htmx showing the spinner"
    assert "fireflyer-chart-error" in response.text
    # The message has to name the actual problem, not just "something failed".
    assert "no_such_column" in response.text
    # ...and the cell wrapper survives, so the grid doesn't collapse.
    assert 'class="fireflyer-dashboard-cell"' in response.text


def test_one_broken_chart_does_not_take_the_others_down(client):
    """Cells render independently; a bad neighbour is not contagious."""
    response = client.post(
        "/dashboard/cell", data={"yaml_text": _BROKEN_YAML, "cid": "fine"}
    )
    assert response.status_code == 200
    assert "fireflyer-chart-error" not in response.text
    assert "fireflyer-number" in response.text


def test_the_error_card_drops_the_query_plan(client):
    """Polars appends its resolved plan to an error — pages of it, saying
    nothing a reader can act on. Only the first line reaches the card."""
    response = client.post(
        "/dashboard/cell", data={"yaml_text": _BROKEN_YAML, "cid": "broken"}
    )
    message = re.search(r'error-msg">(.*?)</div>', response.text, re.S).group(1)
    assert "\n" not in message.strip()
    assert "RESOLVED" not in message.upper() and "Parquet SCAN" not in message


def test_the_editor_links_its_stylesheets_and_script(client):
    """The editor's CSS and JS are files under web/static, linked — not inlined —
    and each link carries a version so an edited file isn't served from cache."""
    page = client.get("/").text
    for name in ("editor.css", "nav.css", "profile.css", "editor.js"):
        m = re.search(rf'/static/{re.escape(name)}\?v=\d+', page)
        assert m, f"{name} not linked"
        assert client.get(m.group(0)).status_code == 200


def test_static_files_are_open_without_a_login(client):
    """The login page links its stylesheet, so the login gate has to let
    /static through — or the sign-in form renders unstyled."""
    app.state.authenticator, saved = object(), app.state.authenticator
    try:
        assert client.get("/static/login.css").status_code == 200
        assert client.get("/", follow_redirects=False).status_code == 303
    finally:
        app.state.authenticator = saved


# --- global quick filters + URL state ----------------------------------------

from urllib.parse import parse_qs, urlsplit

from fireflyer import filters as filters_mod


def _tokens(html):
    return re.findall(r'<input type="hidden" name="cf" value="([^"]*)">', html)


def _filter(client, *, cf=(), headers=None, **fields):
    data = {"yaml_text": _YAML, "cf": list(cf), **fields}
    response = client.post("/dashboard", data=data, headers=headers or {})
    assert response.status_code == 200
    return response


def test_the_plus_form_adds_a_global_filter(client):
    """The panel posts the chart builder's own fields; the route turns them into
    a global token that every cell then renders with."""
    html = _filter(
        client, filter_column="status", filter_op="ni", filter_values="paid, shipped"
    ).text
    want = filters_mod.global_token("status", "ni", ["paid", "shipped"])
    assert [html_mod.unescape(t) for t in _tokens(html)] == [want]


def test_adding_the_same_global_filter_twice_keeps_one(client):
    """Added, never toggled: resubmitting must not remove it."""
    token = filters_mod.global_token("status", "in", ["paid"])
    html = _filter(
        client, cf=[token], filter_column="status", filter_op="in", filter_values="paid"
    ).text
    assert [html_mod.unescape(t) for t in _tokens(html)] == [token]


def test_a_filter_the_model_rejects_is_not_added(client):
    """A `between` needs two bounds; one would be a token nothing applies."""
    html = _filter(
        client, filter_column="day", filter_op="between", filter_values="2026-06-01"
    ).text
    assert _tokens(html) == []


def test_removing_a_global_filter_toggles_its_token_off(client):
    token = filters_mod.global_token("status", "in", ["paid"])
    html = _filter(client, cf=[token, "b|status=pending"], toggle=token).text
    assert _tokens(html) == ["b|status=pending"]


def test_the_filter_state_is_written_to_the_page_url(client):
    """htmx sends the page's URL; the route answers with that URL carrying the
    new state in `f`, keeping every other parameter."""
    response = _filter(
        client,
        cf=["b|status=paid"],
        filter_column="status", filter_op="ni", filter_values="x",
        headers={"HX-Current-URL": "http://host/d/abc?tab=2&f=stale"},
    )
    url = urlsplit(response.headers["HX-Replace-Url"])
    assert url.path == "/d/abc" and not url.netloc
    query = parse_qs(url.query)
    assert query["tab"] == ["2"]
    assert filters_mod.decode_state(query["f"][0]) == [
        "b|status=paid", filters_mod.global_token("status", "ni", ["x"]),
    ]


def test_clearing_every_filter_drops_f_from_the_url(client):
    response = _filter(
        client, cf=["b|status=paid"], toggle="b|status=paid",
        headers={"HX-Current-URL": "http://host/?f=old"},
    )
    assert response.headers["HX-Replace-Url"] == "/"


def test_the_editor_renders_from_the_urls_filter_state(client):
    """A reload or a shared link: /execute starts from `f`."""
    token = filters_mod.global_token("status", "in", ["paid"])
    state = filters_mod.encode_state([token])
    html = client.post(
        f"/execute?f={state}", content=_YAML, headers={"Content-Type": "application/yaml"}
    ).json()["html"]
    assert [html_mod.unescape(t) for t in _tokens(html)] == [token]


def test_the_panels_fields_refetch_as_a_value_picker(client):
    """The panel has no script: picking a column re-renders its fields over
    htmx, and the response stays live so the next change re-fetches too."""
    html = client.post("/filter/fields", data={
        "yaml_text": _YAML, "filter_dataset": "orders", "live": "1",
        "filter_column": "status", "filter_op": "in",
    }).text
    assert re.findall(r'name="filter_value" value="([^"]+)"', html) == [
        "cancelled", "paid", "pending", "shipped",
    ]
    # The op select, and each column in the column list, re-fetch the row.
    assert 'name="filter_op"' in html and html.count('hx-post="/filter/fields"') > 2
    # The builder's re-fetch (editor JS) gets the same fields, minus htmx.
    builder = client.post("/filter/fields", data={
        "yaml_text": _YAML, "filter_dataset": "orders",
        "filter_column": "status", "filter_op": "in",
    }).text
    assert "hx-post" not in builder and 'value="shipped"' in builder


def test_ticked_values_add_a_global_filter(client):
    html = _filter(client, filter_column="status", filter_op="in",
                   filter_value=["paid", "shipped"]).text
    want = filters_mod.global_token("status", "in", ["paid", "shipped"])
    assert [html_mod.unescape(t) for t in _tokens(html)] == [want]


def test_a_rows_remove_drops_every_token_behind_it(client):
    html = _filter(
        client, cf=["b|status=paid", "b|status=pending", "x|status=y"],
        remove=["b|status=paid", "b|status=pending"],
    ).text
    assert _tokens(html) == ["x|status=y"]


def test_a_panel_change_reopens_that_panel(client):
    """/dashboard marks the one cell; that cell's own request renders it open."""
    skeleton = _filter(client, cf=["b|status=paid"], remove=["b|status=paid"], open_filter="b").text
    assert '"open_filter": "1"' in skeleton
    cell = _post_cell(client, open_filter="1")
    assert re.search(r'<details [^>]*name="fireflyer-filter" open>', cell)


def test_the_ops_follow_the_column_kind(client):
    """A `str2dt()` column calc is a date: it gets `between` and a day picker.
    Text gets `in` / `not in` only — and a `between` carried over from a date
    column falls back to `in`."""
    def fields(column, op):
        return client.post("/filter/fields", data={
            "yaml_text": _YAML, "filter_dataset": "orders",
            "filter_column": column, "filter_op": op,
        }).text

    date = fields("at", "between")
    assert '<option value=\"between\" selected ' in date and 'class="ff-range' in date
    text = fields("status", "between")
    assert 'value="between"' not in text
    assert '<option value=\"in\" selected ' in text and 'name="filter_value"' in text


def test_a_picked_day_range_adds_a_global_filter(client):
    """Two days typed alone: the first minute of the one, the last of the
    other, in the zone picked — which stays with the filter."""
    html = _filter(client, filter_column="at", filter_op="between",
                   filter_from="2026-06-01", filter_to="2026-06-02", filter_zone="Europe/Kyiv").text
    want = filters_mod.global_token("at", "between", ["2026-06-01 00:00+03:00", "2026-06-02 23:59+03:00"],
                                    "Europe/Kyiv")
    assert [html_mod.unescape(t) for t in _tokens(html)] == [want]


def test_a_column_calc_is_typed_from_its_data(client):
    """`str2dt()` makes a date: its glyph is the date glyph, and the panel's
    column picker says so for every column."""
    html = client.post("/filter/fields", data={
        "yaml_text": _YAML, "filter_dataset": "orders", "filter_column": "at",
    }).text
    from fireflyer.params import type_glyph

    assert f'{type_glyph("date")}<span class="ff-colpick-name">at</span></button>' in html
    assert f'{type_glyph("text")}<span class="ff-colpick-name">status</span></button>' in html
    assert f'{type_glyph("number")}<span class="ff-colpick-name">amount</span></button>' in html


def test_the_search_route_returns_only_the_list(client):
    """Only the list is swapped, so the search box keeps focus while typing."""
    html = client.post("/filter/values", data={
        "yaml_text": _YAML, "filter_dataset": "orders", "filter_column": "status",
        "filter_q": "p", "filter_value": ["shipped"],
    }).text
    assert html.startswith('<div class="ff-filter-choices"') and "filter_q" not in html
    assert re.findall(r'name="filter_value" value="([^"]+)"', html) == [
        "shipped", "paid", "pending",
    ]


def test_the_range_route_applies_a_click(client):
    html = client.get("/filter/range", params={
        "filter_from": "2026-06-03 00:00+00:00", "filter_zone": "UTC", "pick_to": "2026-06-10",
    }).text
    assert 'name="filter_to" value="2026-06-10 23:59+00:00"' in html


def test_a_fresh_range_picker_opens_on_the_datas_latest_month(client):
    html = client.post("/filter/fields", data={
        "yaml_text": _YAML, "filter_dataset": "orders",
        "filter_column": "at", "filter_op": "between",
    }).text
    left = html.split('class="ff-cal-month"')[1]
    assert re.search(r'<option value="6" selected>Jun', left) and re.search(r'<option value="2026" selected>', left)


def test_a_relative_range_adds_a_global_filter_that_moves_with_the_clock(client):
    html = _filter(client, filter_column="at", filter_op="between",
                   filter_from="day-6d", filter_to="now", filter_zone="Asia/Tokyo").text
    want = filters_mod.global_token("at", "between", ["day-6d", "now"], "Asia/Tokyo")
    assert [html_mod.unescape(t) for t in _tokens(html)] == [want]


def test_editing_loads_the_filter_into_the_bottom_row(client):
    """The pencil: the filter's own fields, filled in, with ✓ and ✕."""
    token = filters_mod.global_token("status", "ni", ["paid"])
    html = client.post("/filter/edit", data={
        "yaml_text": _YAML, "filter_dataset": "orders", "cid": "b", "token": token,
    }).text
    assert '<input name="filter_column" value="status" hidden required>' in html
    assert '<option value=\"ni\" selected ' in html and 'value="paid" checked' in html
    replace = re.search(r'<input name="replace" value="([^"]*)" data-row="[^"]*" hidden>', html).group(1)
    assert html_mod.unescape(replace) == token
    assert 'title="Save filter"' in html and 'title="Cancel edit"' in html
    blank = client.post("/filter/edit", data={
        "yaml_text": _YAML, "filter_dataset": "orders", "cid": "b",
    }).text
    assert 'name="replace"' not in blank and 'title="Add a global filter"' in blank


def test_saving_an_edit_replaces_the_filter_in_place(client):
    old = filters_mod.global_token("status", "in", ["paid"])
    other = filters_mod.global_token("amount", "in", ["42"])
    html = _filter(client, cf=["b|status=x", old, other], replace=old,
                   filter_column="status", filter_op="ni", filter_value=["pending"]).text
    assert [html_mod.unescape(t) for t in _tokens(html)] == [
        "b|status=x", filters_mod.global_token("status", "ni", ["pending"]), other,
    ]


def test_the_range_route_redraws_the_calendars_for_typed_text(client):
    html = client.get("/filter/range", params={
        "filter_from": "2026-06-03 00:00+00:00", "filter_to": "2026-06-10", "filter_zone": "UTC",
        "left_month": "6", "left_year": "2026", "right_month": "6", "right_year": "2026", "part": "body",
    }).text
    assert html.startswith('<div class="ff-cal-body">')
    assert re.search(r'class="ff-cal-day is-start"[^>]*>3<', html)


# --- icons -------------------------------------------------------------------


def test_every_page_links_the_favicon(client):
    """The editor; the gallery and login pages render through their own
    builders, so they're checked as functions. Login matters most: it's open
    before sign-in, and /static is too, so the icon loads there."""
    from fireflyer.web import auth, portal

    pages = [
        client.get("/").text,
        portal.render_gallery([]),
        auth.login_page().body.decode(),
    ]
    for page in pages:
        assert '<link rel="icon" type="image/svg+xml" href="/static/favicon.svg?v=' in page


# --- descriptions ------------------------------------------------------------


def test_the_editor_toolbar_follows_the_yamls_description(client):
    """Rendered with the page (hidden when empty), then refreshed by /execute."""
    page = client.get("/").text
    assert 'id="ff-dash-name" data-description="' in page
    assert 'id="ff-dash-desc"' not in page          # no ⓘ: the name carries it
    data = client.post("/execute", content="name: X\ndescription: Hello\ncharts: {}\nlayout: []\n",
                       headers={"Content-Type": "application/yaml"}).json()
    assert data["description"] == "Hello"


def test_a_new_dashboard_can_be_given_a_description():
    from fireflyer.web.app import _empty_yaml
    from fireflyer.dashboard import Dashboard

    dash = Dashboard.from_yaml(_empty_yaml("Sales", 'Says "hi"'))
    assert (dash.name, dash.description) == ("Sales", 'Says "hi"')
    assert "description" not in _empty_yaml("Sales")


def test_renaming_from_the_dataset_page_returns_to_it(client, tmp_path, monkeypatch):
    """The page edits name + description in place, so it comes back to itself —
    at the new name; without `next`, to the list."""
    from fireflyer.datasets import DatasetStore
    from fireflyer.storage import make_object_store
    from fireflyer.web import app as app_mod

    store = DatasetStore(make_object_store({"base": str(tmp_path)}))
    store.create("sales", b"a,b\n1,2\n")
    monkeypatch.setattr(app_mod, "_datasets_in", lambda group: store)
    r = client.post("/datasets/local/sales/rename", data={"name": "revenue", "description": "Hi", "next": "detail"},
                    follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/datasets/local/revenue"
    assert store.get("revenue").description == "Hi"
    r = client.post("/datasets/local/revenue/rename", data={"name": "revenue", "description": "Yo"},
                    follow_redirects=False)
    assert r.headers["location"] == "/datasets/local"


def test_a_number_column_offers_a_range_over_its_values(client):
    html = client.post("/filter/fields", data={
        "yaml_text": _YAML, "filter_dataset": "orders",
        "filter_column": "amount", "filter_op": "between",
    }).text
    assert '<option value="between" selected' in html and 'class="ff-numrange"' in html
    assert 'min="7" max="80" step="1"' in html          # the data's own extent


def test_the_number_route_applies_a_drag(client):
    html = client.get("/filter/number", params={
        "filter_low": "", "filter_high": "", "slide_low": "20", "slide_high": "80",
        "min": "7", "max": "80", "step": "1", "integer": "1", "changed": "slide_low",
    }).text
    assert 'name="filter_low" value="20"' in html and 'name="filter_high" value="80"' in html


def test_a_number_range_adds_a_global_filter(client):
    html = _filter(client, filter_column="amount", filter_op="between",
                   filter_low="10", filter_high="42").text
    want = filters_mod.global_token("amount", "between", ["10", "42"])
    assert [html_mod.unescape(t) for t in _tokens(html)] == [want]


def test_the_yaml_editor_asks_for_problems_and_completions_at_once(client):
    data = client.post("/yaml/assist", json={"yaml": _YAML.replace("calc: n}", "calc: n, bogus: 1}")}).json()
    (problem,) = data["problems"]
    assert "'bogus' isn't a key a bar chart takes" in problem["message"]
    assert data["schema"]["datasets"]["orders"][:2] == ["id", "day"]
    assert data["schema"]["calcs"]["orders"] == ["n"]


# --- version history -----------------------------------------------------------


def test_the_versions_routes_list_and_fetch(client):
    from fireflyer.web import app as app_mod
    from fireflyer.web.portal import SqlStore

    store = SqlStore(":memory:")
    id = store.create("name: A\ncharts: {}\nlayout: []\n", "dana")
    id = store.save(id, "name: B\ncharts: {}\nlayout: []\n", author="sam")
    app_mod.app.state.store, saved = store, app_mod.app.state.store
    try:
        listed = client.get(f"/d/_admin/{id}/versions").json()["versions"]
        assert [(v["version"], v["author"]) for v in listed] == [(2, "sam"), (1, "dana")]
        assert isinstance(listed[0]["created_at"], int)
        one = client.get(f"/d/_admin/{id}/versions/1").json()
        assert one["yaml"].startswith("name: A") and one["author"] == "dana"
        assert client.get(f"/d/_admin/{id}/versions/9").status_code == 404
        assert client.get("/d/_admin/nope/versions").status_code == 404
        # The editor page names its dashboard — group and name — for the history
        # and its draft, and gives its address.
        assert (f'<body data-dash-id="_admin/{id}" data-dash-url="/d/_admin/{id}" data-view-only="">'
                in client.get(f"/d/_admin/{id}").text)
    finally:
        app_mod.app.state.store = saved


def test_saving_records_who_saved(client, monkeypatch):
    from fireflyer.web import app as app_mod
    from fireflyer.web.portal import SqlStore

    store = SqlStore(":memory:")
    id = store.create("name: A\ncharts: {}\nlayout: []\n", "dana")
    monkeypatch.setattr(app_mod, "_current_author", lambda request: "sam")
    app_mod.app.state.store, saved = store, app_mod.app.state.store
    try:
        saved_as = client.post(f"/d/_admin/{id}/save", data={"yaml_text": "name: B\ncharts: {}\nlayout: []\n"}).json()
        # Renamed: the name is the id, and the address follows it.
        assert saved_as == {"ok": True, "id": "_admin/B", "url": "/d/_admin/B"}
        assert store.versions("B")[0].author == "sam"
    finally:
        app_mod.app.state.store = saved


def test_the_title_is_one_button_opening_a_name_and_description_card(client):
    page = client.get("/").text
    head = page[page.index('id="ff-dash-head"') - 40 : page.index('id="ff-dash-about"')]
    assert 'role="button"' in head and 'id="ff-dash-sub"' in head
    assert "contenteditable" not in page[page.index('class="ff-dash-title"') : page.index("</header>")]
    card = page[page.index('id="ff-dash-about"') :]
    card = card[: card.index("</span>")]
    assert 'id="ff-dash-name-input"' in card and 'id="ff-dash-about-text"' in card


# --- dataset versions -------------------------------------------------------------


@pytest.fixture
def versioned(client, tmp_path, monkeypatch):
    """A dataset in a tmp store, and a dashboard store holding one dashboard on it."""
    from fireflyer.datasets import DatasetStore
    from fireflyer.storage import make_object_store
    from fireflyer.web import app as app_mod
    from fireflyer.web.portal import SqlStore

    datasets = DatasetStore(make_object_store({"base": str(tmp_path)}))
    datasets.create("sales", b"id,status,amount\n1,paid,10\n2,open,5\n")
    doc = datasets._load("sales")                  # keep older uploads, as the tests below expect
    doc["versions"][0]["mapping"] = "history: 5\n" + doc["versions"][0]["mapping"]
    datasets._save(doc)
    dashboards = SqlStore(":memory:").group("local")
    dash_id = dashboards.create(
        "name: S\ncharts:\n  p: {type: pie, dataset: sales, title: status, column: status}\n"
        'layout:\n  - ["@30", "p"]\n', "dana",
    )
    monkeypatch.setattr(app_mod, "_datasets_in", lambda group: datasets)
    monkeypatch.setattr(app_mod, "_dashboards_in", lambda group: dashboards)
    return datasets, dashboards, dash_id


def test_a_new_mapping_builds_and_renames_through_dashboards(client, versioned):
    datasets, dashboards, dash_id = versioned
    mapping = "columns:\n  id: to_number(id)\n  state: status\n  amount: to_number(amount)\n"
    r = client.post("/datasets/local/sales/mapping", data={"mapping": mapping})
    assert r.json() == {"building": "1.1"}
    # The background build ran (TestClient runs it before returning).
    assert client.get("/datasets/local/sales/status").json() == {"version": "1.1", "building": "", "error": ""}
    assert "column: state" in dashboards.get(dash_id).yaml
    assert "title: status" in dashboards.get(dash_id).yaml          # a title, not a column


def test_a_mapping_that_does_not_fit_is_refused_at_once(client, versioned):
    r = client.post("/datasets/local/sales/mapping", data={"mapping": "columns:\n  x: nope\n"})
    assert r.status_code == 400 and "no column 'nope'" in r.json()["error"]
    r = client.post("/datasets/local/sales/mapping/check", data={"mapping": "columns:\n  id: to_number(id)\n"})
    assert r.json()["rules"] == [{"name": "id", "formula": "to_number(id)", "service": False, "label": "", "tags": [],
                                  "description": ""}]


def test_a_cast_that_fails_reports_and_keeps_the_version(client, versioned):
    client.post("/datasets/local/sales/mapping", data={"mapping": "columns:\n  status: to_number(status)\n"})
    status = client.get("/datasets/local/sales/status").json()
    assert status["version"] == "1.0" and "'status'" in status["error"]


def test_versions_list_fetch_and_delete(client, versioned):
    datasets, _, _ = versioned
    client.post("/datasets/local/sales/mapping", data={"mapping": "history: 5\ncolumns:\n  id: to_number(id)\n"})
    client.post("/datasets/local/sales/replace", files={"file": ("x.csv", b"id,status,amount\n3,paid,1\n")})
    listed = client.get("/datasets/local/sales/versions").json()["versions"]
    assert [v["version"] for v in listed] == ["2.1", "1.1", "1.0"]
    assert client.get("/datasets/local/sales/versions/1.1").json()["mapping"] == "history: 5\ncolumns:\n  id:\n    formula: to_number(id)\n"
    assert client.get("/datasets/local/sales/versions/9.9").status_code == 404
    assert client.post("/datasets/local/sales/versions/2/delete").status_code == 400     # in use
    client.post("/datasets/local/sales/versions/1/delete")
    assert [v.label for v in datasets.versions("sales")] == ["2.1"]


def test_the_uploads_to_keep_are_the_mappings_history(client, versioned):
    datasets, _, _ = versioned
    client.post("/datasets/local/sales/replace", files={"file": ("x.csv", b"id,status,amount\n3,paid,1\n")})
    page = client.get("/datasets/local/sales").text
    data = json.loads(re.search(r'<script type="application/json" id="ds-data">(.*?)</script>', page, re.S).group(1))
    assert data["history"] == 5
    mapping = datasets.mapping("sales")
    assert mapping.startswith("history: 5\n")
    fewer = mapping.replace("history: 5\n", "")
    assert client.post("/datasets/local/sales/mapping/check", data={"mapping": fewer}).json()["history"] == 0
    bad = client.post("/datasets/local/sales/mapping/check", data={"mapping": "history: x\n" + fewer})
    assert bad.status_code == 400 and "whole number" in bad.json()["error"]
    client.post("/datasets/local/sales/mapping", data={"mapping": fewer})
    assert datasets.get("sales").history == 0
    assert [v.label for v in datasets.versions("sales")] == ["2.1", "2.0"]

def test_the_dataset_page_has_the_column_modes_and_history(client, versioned):
    page = client.get("/datasets/local/sales").text
    assert re.findall(r'data-mode="(\w+)"', page[page.index('id="ds-modes"'):])[:4] == ["view", "edit", "code", "compare"]
    assert '<summary title="Versions">v1.0</summary>' in page
    assert '"fireflyer/yaml-look"' in page and "dataset-columns.js" in page
    data = json.loads(re.search(r'<script type="application/json" id="ds-data">(.*?)</script>', page, re.S).group(1))
    assert data["rules"][0] == {"name": "id", "formula": "id", "service": False, "label": "", "description": "",
                                "tags": []}
    assert data["columnKinds"]["id"] == ["text", "text"]    # from the built data
    assert data["examples"]["status"] == ["paid", "open"]
    # No status there twice: its first values, then the counts made at build.
    assert ('<span class="col-example" style="--n:4" title="paid" data-value="paid">paid</span>' in page
            and "<b>0</b> empty" in page)


def test_a_version_can_be_fetched_for_restoring(client, versioned):
    client.post("/datasets/local/sales/mapping", data={"mapping": "columns:\n  id: to_number(id)\n"})
    r = client.get("/datasets/local/sales/versions/1.0/restore").json()
    assert r["mapping"] == (
        "history: 5\ncolumns:\n  id:\n    formula: id\n  status:\n    formula: status\n  amount:\n    formula: amount\n"
    )
    assert client.get("/datasets/local/sales/versions/7.0/restore").status_code == 404


def test_the_dataset_page_says_which_dashboards_use_each_column(client, versioned):
    _, _, dash_id = versioned                      # a pie on `status`
    page = client.get("/datasets/local/sales").text
    data = json.loads(re.search(r'<script type="application/json" id="ds-data">(.*?)</script>', page, re.S).group(1))
    assert data["usedIn"] == {"status": [[f"/d/local/{dash_id}", "S"]]}
    card = re.search(r'<section class="ds-card" data-key="status".*?</section>', page, re.S).group(0)
    assert f'<a href="/d/local/{dash_id}">S</a>' in card
    assert 'title="Read by 1 dashboard"' in page            # its mark in the list


# --- the chart modal's preview ---------------------------------------------------------


def _preview(client, **form):
    return client.post("/chart/config/preview", data={"yaml_text": _YAML, **form}).text


def test_the_preview_draws_the_chart_as_the_form_would_save_it(client):
    """Edit: the form Save posts, drawn — the new title, nothing saved."""
    html = _preview(client, cid="b", type="bar", dataset="orders", title="Renamed", x="at", y="status",
                    calc="n")
    assert html.startswith('<div class="fireflyer-dashboard ff-preview-board">')
    assert "Renamed" in html and _labels(html)
    assert 'class="fireflyer-chart-tools"' not in html             # no toolbar in a look


def test_the_preview_draws_a_chart_being_added(client):
    html = _preview(client, type="table", dataset="orders", title="New one", add_mode="row", add_index="end")
    assert "New one" in html and ">pending<" in html


def test_a_form_that_wouldnt_save_previews_why(client):
    html = _preview(client, cid="b", type="bar", dataset="orders", title="T", x="at", calc="missing")
    assert html.startswith('<div class="ff-preview-error" role="alert">') and "unknown calc" in html


def test_a_chart_that_cant_draw_previews_as_the_dashboard_would(client):
    """It would save — the chart's own error shows in its card, as on the dashboard."""
    html = _preview(client, cid="b", type="bar", dataset="orders", title="T", x="nope", calc="n")
    assert "ff-preview-board" in html and "the dataset &#x27;orders&#x27; has no column &#x27;nope&#x27;" in html


def test_the_previews_own_controls_redraw_just_its_cell(client):
    """A table's page in the preview: the cell alone, of the chart as edited."""
    table = {"type": "table", "dataset": "orders", "title": "Paged", "pagination": "2"}
    first = _preview(client, cid="b", part="cell", **table)
    second = _preview(client, cid="b", part="cell", table_page="2", **table)
    assert first.startswith('<div class="fireflyer-dashboard-cell"') and "Paged" in first
    assert re.findall(r">(\d)</td>", first)[:1] == ["1"] and re.findall(r">(\d)</td>", second)[:1] == ["3"]


def test_a_grain_picked_in_the_preview_is_its_own(client):
    """No out-of-band grain state for the page, as a dashboard cell's has."""
    html = _preview(client, cid="b", type="bar", dataset="orders", title="T", x="at", y="status",
                    calc="n", part="cell", set_grain="b|day|0")
    assert "fireflyer-dashboard-cell" in html and "hx-swap-oob" not in html
