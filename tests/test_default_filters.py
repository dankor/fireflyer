"""A dashboard's default filters (the top-level `filters:`) and the routes and
panel around them: what a link with no filters opens with, drop all, back to
the defaults, and edit mode, where the global filters are the defaults."""

import html as html_mod
import re

import pytest
from fastapi.testclient import TestClient

from fireflyer import config_edit
from fireflyer import filters as filters_mod
from fireflyer.dashboard import Dashboard, DashboardError, rename_column_refs
from fireflyer.web.app import app

_YAML = """name: Defaults
filters:
  - {column: status, op: ni, values: [cancelled]}   # not the cancelled ones
calcs:
  orders:
    at: {formula: 'str2dt(day, YYYY-MM-DD)'}
    n: {agg: count}
charts:
  b: {type: bar, dataset: orders, title: T, x: at, y: status, calc: n}
layout:
  - ["@40", "b"]
datasets:
  orders: |
    id,day,status
    1,2026-06-01,paid
    2,2026-06-02,cancelled
"""
_DEFAULT = filters_mod.global_token("status", "ni", ["cancelled"])


@pytest.fixture
def client():
    return TestClient(app)


def _tokens(html):
    return [html_mod.unescape(t) for t in re.findall(r'<input type="hidden" name="cf" value="([^"]*)">', html)]


# --- the model ---------------------------------------------------------------------


def test_a_link_with_no_filters_opens_with_the_defaults():
    dash = Dashboard.from_yaml(_YAML)
    assert dash.default_tokens() == [_DEFAULT]
    assert dash.tokens_of(None) == [_DEFAULT]
    assert dash.tokens_of(filters_mod.NO_FILTERS) == []
    other = filters_mod.encode_state(["b|status=paid"])
    assert dash.tokens_of(other) == ["b|status=paid"]


def test_the_link_keeps_no_f_for_the_defaults_and_a_mark_for_none():
    dash = Dashboard.from_yaml(_YAML)
    assert dash.state_of([_DEFAULT]) is None
    assert dash.state_of([]) == filters_mod.NO_FILTERS
    assert filters_mod.decode_state(dash.state_of(["b|status=paid"])) == ["b|status=paid"]


def test_a_bad_default_stops_the_dashboard():
    with pytest.raises(DashboardError, match="top-level `filters`.*time and an offset"):
        Dashboard.from_yaml(_YAML.replace("{column: status, op: ni, values: [cancelled]}",
                                          "{column: at, op: between, values: [2026-06-01, now]}"))


def test_to_html_draws_the_defaults():
    page = Dashboard.from_yaml(_YAML).to_html()
    assert _tokens(page) == [_DEFAULT]
    assert "src-default" in page


# --- the panel ---------------------------------------------------------------------


def test_a_default_shows_with_a_pin_and_the_header_offers_drop_all_and_reset():
    dash = Dashboard.from_yaml(_YAML)
    cell = dash.render_cell("b", cf_tokens=[_DEFAULT])
    assert '<tr class="src-default is-editable" title="Edit filter" data-row="0">' in cell
    assert 'title="Remove all filters"' in cell and 'title="Back to the default filters"' not in cell
    cell = dash.render_cell("b", cf_tokens=[])
    assert 'title="Remove all filters"' not in cell and 'title="Back to the default filters"' in cell
    # A typed filter that is not a default is a globe.
    typed = filters_mod.global_token("status", "in", ["paid"])
    assert '<tr class="src-global is-editable"' in dash.render_cell("b", cf_tokens=[typed])


def test_a_relative_range_shows_as_written_with_its_days_in_the_title():
    """A range that moves with the clock reads as written — a quick
    option's too — and its title says the days it is now."""
    from datetime import datetime, timezone

    from fireflyer import when

    def cell(values):
        token = filters_mod.global_token("at", "between", values)
        with when.viewing("Europe/Kyiv", datetime(2026, 6, 17, 9, 30, tzinfo=timezone.utc)):
            return Dashboard.from_yaml(_YAML).render_cell("b", cf_tokens=[token])

    assert re.search(r'title="2026-06-11 00:00 – 2026-06-17 12:30"[^>]*>day-6d – now '
                     r'<span class="vals-zone">Europe/Kyiv</span>', cell(["day-6d", "now"]))
    assert re.search(r'title="2026-06-03 00:00 – 2026-06-17 12:30"[^>]*>day-14d – now <', cell(["day-14d", "now"]))
    # A fixed bound beside a relative one: in the zone, to the minute.
    assert ">2026-06-01 00:00 – now <" in cell(["2026-05-31 21:00+00:00", "now"])


# --- the routes --------------------------------------------------------------------


def test_execute_opens_with_the_defaults_unless_the_link_says_otherwise(client):
    opened = client.post("/execute", content=_YAML).json()["html"]
    assert _tokens(opened) == [_DEFAULT]
    assert _tokens(client.post("/execute?f=-", content=_YAML).json()["html"]) == []


def test_drop_all_and_reset(client):
    headers = {"HX-Current-URL": "http://x/d/a?z=Europe%2FKyiv"}
    dropped = client.post("/dashboard", data={"yaml_text": _YAML, "cf": [_DEFAULT, "b|status=paid"],
                                              "clear": "1"}, headers=headers)
    assert _tokens(dropped.text) == []
    assert dropped.headers["HX-Replace-Url"] == "/d/a?z=Europe%2FKyiv&f=-"
    back = client.post("/dashboard", data={"yaml_text": _YAML, "cf": [], "reset": "1"}, headers=headers)
    assert _tokens(back.text) == [_DEFAULT]
    assert back.headers["HX-Replace-Url"] == "/d/a?z=Europe%2FKyiv"


def test_in_edit_mode_a_typed_filter_is_written_as_a_default(client):
    response = client.post("/dashboard", data={
        "yaml_text": _YAML, "cf": [_DEFAULT], "edit_defaults": "1",
        "filter_column": "at", "filter_op": "between",
        "filter_from": "day-6d", "filter_to": "now", "filter_zone": "",
    }, headers={"HX-Current-URL": "http://x/d/a"})
    assert response.headers["HX-Trigger-After-Settle"] == "ff-defaults"
    # The answer holds the new YAML, which the editor then takes.
    sent = html_mod.unescape(re.search(r'name="yaml_text" value="([^"]*)"', response.text).group(1))
    assert "  - {column: status, op: ni, values: [cancelled]}   # not the cancelled ones\n" \
           "  - {column: at, op: between, values: [day-6d, now]}\n" in sent
    # Edit mode shows the defaults: the link keeps no `f`.
    assert response.headers["HX-Replace-Url"] == "/d/a"


def test_in_edit_mode_a_click_changes_no_default(client):
    response = client.post("/dashboard", data={
        "yaml_text": _YAML, "cf": [_DEFAULT], "edit_defaults": "1", "toggle": "b|status=paid",
    })
    assert "HX-Trigger-After-Settle" not in response.headers


# --- the YAML ----------------------------------------------------------------------


def test_setting_the_defaults_writes_one_block_after_the_description():
    text = "name: A\ndescription: B\n\n# -- CALCS\ncalcs: {}\n"
    two = config_edit.set_default_filters(text, [
        {"column": "day", "op": "between", "values": ["day-6d", "now"]},
        {"column": "s", "op": "in", "values": ["2026-05-01 00:00+02:00"]},
    ])
    assert two == ("name: A\ndescription: B\n\nfilters:\n"
                   "  - {column: day, op: between, values: [day-6d, now]}\n"
                   "  - {column: s, op: in, values: ['2026-05-01 00:00+02:00']}\n"
                   "\n# -- CALCS\ncalcs: {}\n")
    assert config_edit.set_default_filters(two, []) == text


def test_a_column_rename_reaches_the_defaults():
    text = ("name: A\nfilters:\n  - {column: status, op: ni, values: [x]}\n"
            "charts:\n  a: {type: number, dataset: orders, title: T}\nlayout: [[\"@10\", a]]\n")
    assert "{column: state, op: ni" in rename_column_refs(text, "orders", {"status": "state"})


def test_a_roles_dates_are_fixed():
    from fireflyer import column_map

    with pytest.raises(column_map.MappingError, match="fixed, not relative"):
        column_map._permissions({"viewer": [{"column": "d", "op": "between", "values": ["day-6d", "now"]}]})


def test_editing_a_date_range_opens_its_picker(client):
    """The pencil of a date range: the row comes back with the calendar open,
    its field as the panel's row reads (`day-3d – now`)."""
    token = filters_mod.global_token("at", "between", ["day-3d", "now"])
    row = client.post("/filter/edit", data={"yaml_text": _YAML, "token": token, "filter_dataset": "orders",
                                            "cid": "b"}).text
    assert re.search(r'class="ff-range-toggle"[^>]* checked>', row)
    assert re.search(r'<span class="ff-range-label" id="[^"]+">day-3d – now<span class="ff-range-dates">', row)
    # A new filter's picker stays closed until clicked.
    blank = client.post("/filter/edit", data={"yaml_text": _YAML, "filter_dataset": "orders", "cid": "b"}).text
    assert not re.search(r'class="ff-range-toggle"[^>]* checked>', blank)


def test_the_row_being_edited_is_not_shown_twice():
    """A click on a row loads it below with its row's number; a rule of the
    panel then hides that row while it is edited."""
    dash = Dashboard.from_yaml(_YAML)
    cell = dash.render_cell("b", cf_tokens=[_DEFAULT])
    assert '"row": 0' in html_mod.unescape(cell)
    assert ('.fireflyer-filter-indicator:has(input[name="replace"][data-row="0"]) '
            'tr[data-row="0"] { display: none; }') in cell
    row = TestClient(app).post("/filter/edit", data={"yaml_text": _YAML, "token": _DEFAULT, "row": "0",
                                                     "filter_dataset": "orders", "cid": "b"}).text
    assert 'data-row="0" hidden>' in row


def test_a_column_with_a_global_filter_is_not_offered_again(client):
    """Its filter is edited, not added twice: the bottom row leaves it out,
    and so do its re-fetches. An edit keeps its own column."""
    cell = Dashboard.from_yaml(_YAML).render_cell("b", cf_tokens=[_DEFAULT])
    form = cell[cell.index('<form class="fireflyer-filter-add"'):]
    columns = re.findall(r'data-column="([^"]+)"', form)
    assert "status" not in columns and "day" in columns
    assert '"taken": "status"' in html_mod.unescape(form)
    fields = client.post("/filter/fields", data={"yaml_text": _YAML, "filter_dataset": "orders",
                                                 "filter_column": "day", "live": "1", "taken": "status"}).text
    assert "status" not in re.findall(r'data-column="([^"]+)"', fields)
    edited = client.post("/filter/edit", data={"yaml_text": _YAML, "token": _DEFAULT, "taken": "status",
                                               "filter_dataset": "orders", "cid": "b"}).text
    assert "status" in re.findall(r'data-column="([^"]+)"', edited)
