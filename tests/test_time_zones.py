"""A dashboard's business zone (`zone:`) and dates in charts: a date column
takes a range only, and a click on a date is the range of its minute."""

import html as html_mod
import re
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from fireflyer import filters as filters_mod
from fireflyer import when
from fireflyer.dashboard import Dashboard, DashboardError
from fireflyer.web.app import app

_YAML = """name: Zones
zone: Europe/Kyiv
calcs:
  o:
    d: {formula: 'str2dt(day, YYYY-MM-DD[Europe/Kyiv])'}
    n: {agg: count}
charts:
  t: {type: table, dataset: o, title: T, columns: [d, day]}
  p: {type: pie, dataset: o, title: P, column: d, calc: n}
layout:
  - ["@40", t, p]
datasets:
  o: |
    id,day
    1,2026-06-01
    2,2026-06-01
    3,2026-06-02
"""
AT = datetime(2026, 6, 3, 15, 0, tzinfo=timezone.utc)


def _days(html: str) -> list[str]:
    return re.findall(r"<td[^>]*>(2026-06-0\d)</td>", html)


def test_a_zone_that_does_not_exist_stops_the_dashboard():
    with pytest.raises(DashboardError, match="top-level `zone`: 'Mars/Base' is not a time zone"):
        Dashboard.from_yaml(_YAML.replace("zone: Europe/Kyiv", "zone: Mars/Base"))


def test_to_html_shows_the_dashboards_days():
    """Kyiv's days, as Kyiv's midnight: a table shows the day alone."""
    page = Dashboard.from_yaml(_YAML).to_html()
    assert "2026-06-01</td>" in page and "2026-05-31" not in page


def test_every_viewer_sees_the_business_days_unless_the_link_says_otherwise():
    client = TestClient(app)
    form = {"yaml_text": _YAML, "cid": "t", "col": "1", "row": "1"}
    new_york = {"X-FF-Browser-Zone": "America/New_York"}
    cell = client.post("/dashboard/cell", data=form, headers=new_york).text
    assert "2026-06-01</td>" in cell
    # The link's `z` wins over the dashboard's.
    cell = client.post("/dashboard/cell", data=form, headers={**new_york, "X-FF-Zone": "America/New_York"}).text
    assert "2026-05-31 17:00</td>" in cell


def test_a_click_on_a_date_is_the_range_of_its_minute():
    with when.viewing("Europe/Kyiv", AT):
        dash = Dashboard.from_yaml(_YAML)
        pie = html_mod.unescape(dash.render_cell("p"))
        tokens = sorted(set(re.findall(r"p\|d[^\"']*", pie)))
        assert tokens[0] == "p|d~2026-06-01 00:00+03:00~2026-06-01 00:00+03:00"
        assert 'class="label">2026-06-01<' in dash.render_cell("p")
        assert _days(dash.render_cell("t", cf_tokens=[tokens[0]])) == ["2026-06-01"] * 4   # two rows, d and day
        table = html_mod.unescape(dash.render_cell("t"))
        assert "t|d~2026-06-01 00:00+03:00~2026-06-01 00:00+03:00|day=2026-06-01" in table


def test_a_date_takes_a_range_only():
    with when.viewing("Europe/Kyiv", AT):
        dash = Dashboard.from_yaml(_YAML)
        token = filters_mod.global_token("d", "in", ["2026-06-01 00:00+03:00"])
        cell = dash.render_cell("t", cf_tokens=[token])
    assert "a date takes a range (between), not =" in html_mod.unescape(cell)


def test_the_panel_offers_between_alone_on_a_date():
    client = TestClient(app)
    fields = client.post("/filter/fields", data={
        "yaml_text": _YAML, "filter_dataset": "o", "filter_column": "d", "filter_op": "in"}).text
    assert re.findall(r'<option value="(\w+)"', fields)[:1] == ["between"] and 'value="in"' not in fields
    # The picker's Auto is the dashboard's zone.
    assert '<span class="ff-zonepick-note">Europe/Kyiv</span>' in fields
    assert 'name="auto_source" value="dashboard" hidden' in fields
