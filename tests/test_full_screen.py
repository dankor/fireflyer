"""A chart in full screen: the button before the filter badge, the state the
page keeps (`full`, `per`: hidden inputs and the URL), and the viewer's rows or
bars a page there. See `architecture.md` → Full screen."""

import re
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from fireflyer.dashboard import Dashboard, parse_per, PER_MAX
from fireflyer.web.app import app

_CITIES = "\n".join(f"    c{i:02d},paid" for i in range(70) for _ in range(70 - i))
_YAML = f"""name: Full
charts:
  rows: {{type: table, dataset: orders, title: Orders, columns: [city, status], pagination: 5}}
  by_city: {{type: bar, dataset: orders, title: Cities, x: city}}
  share: {{type: pie, dataset: orders, title: Share, column: status}}
layout:
  - ["@40", "rows", "by_city", "share"]
datasets:
  orders: |
    city,status
{_CITIES}
"""


@pytest.fixture
def dash():
    return Dashboard.from_yaml(_YAML)


@pytest.fixture
def client():
    return TestClient(app)


def _button(cell: str) -> str:
    return re.search(r'<button type="button" class="fireflyer-full-btn".*?>', cell, re.S).group(0)


def _rows(cell: str) -> int:
    return len(re.findall(r"<tr(?: [^>]*)?>\s*<td", cell))


def test_every_chart_has_the_button_before_its_badge(dash):
    """The button comes before the filter badge, in every chart type's cell;
    it opens full screen (`set_full` = the chart's id)."""
    for cid in ("rows", "by_city", "share"):
        cell = dash.render_cell(cid)
        assert cell.index("fireflyer-full-btn") < cell.index("fireflyer-filter-indicator")
        assert f'"set_full": "{cid}"' in _button(cell)
        assert 'aria-pressed="false"' in _button(cell)
        assert "is-full" not in cell.partition(">")[0]


def test_the_chart_in_full_screen_has_the_button_to_close_it(dash):
    cell = dash.render_cell("share", full="share")
    assert 'class="fireflyer-dashboard-cell is-full"' in cell
    assert '"set_full": "-"' in _button(cell)
    assert 'aria-label="Exit full screen"' in _button(cell)
    # Another chart in full screen leaves this one in its slot.
    assert "is-full" not in dash.render_cell("rows", full="share").partition(">")[0]


def test_a_page_of_the_dashboard_keeps_the_state_in_hidden_inputs(dash):
    """The skeleton holds `full` and `per`, so every cell request carries
    them; the chart's placeholder is in full screen already."""
    page = dash.render_skeleton(full="by_city", per=12)
    assert ('<span id="ff-full-state"><input type="hidden" name="full" value="by_city">'
            '<input type="hidden" name="per" value="12"></span>') in page
    placeholders = re.findall(r'<div class="(fireflyer-dashboard-cell fireflyer-cell-loading[^"]*)"', page)
    assert [c for c in placeholders if "is-full" in c] == ["fireflyer-dashboard-cell fireflyer-cell-loading is-full"]


def test_full_screen_gives_a_page_size_field(dash):
    """In full screen a table and a bar chart get a number field beside the
    pager; `per` replaces their `pagination`. Not in full screen: no field."""
    assert 'class="fireflyer-per-page"' not in dash.render_cell("rows")
    assert _rows(dash.render_cell("rows")) == 5
    table = dash.render_cell("rows", full="rows", per=12)
    assert re.search(r'class="fireflyer-per-page"[^>]*name="set_per"[^>]*value="12"', table)
    assert _rows(table) == 12
    bar = dash.render_cell("by_city", full="by_city", per=10)
    assert re.search(r'class="fireflyer-per-page"[^>]*value="10"', bar)
    assert len(re.findall(r'class="fireflyer-bar-label"', bar)) == 10
    # With no `per`, the field shows the YAML's (or the default) page size.
    assert re.search(r'class="fireflyer-per-page"[^>]*value="30"', dash.render_cell("by_city", full="by_city"))
    # `per` counts only in full screen.
    assert _rows(dash.render_cell("rows", full="share", per=12)) == 5


def test_a_pie_has_no_page_size_field(dash):
    assert 'class="fireflyer-per-page"' not in dash.render_cell("share", full="share", per=12)


def test_a_whole_page_render_has_no_button(dash):
    """`to_html()` (a file, no server) has no view mode, so no button."""
    assert "fireflyer-full-btn" not in dash.to_html().split("</style>")[-1]


def test_per_is_a_whole_number_up_to_the_most():
    assert parse_per("25") == 25 and parse_per("0") == 0
    assert parse_per(str(PER_MAX)) == PER_MAX
    for bad in ("", "-3", "2.5", "x", str(PER_MAX + 1)):
        assert parse_per(bad) is None


def _query(response) -> dict:
    return parse_qs(urlsplit(response.headers["HX-Replace-Url"]).query)


def _cell(client, **data):
    return client.post("/dashboard/cell", data={"yaml_text": _YAML, "col": "1", "row": "1", **data},
                       headers={"HX-Current-URL": "http://test/d/local/Full?f=x#Tab"})


def test_the_button_opens_full_screen_and_the_link_keeps_it(client):
    opened = _cell(client, cid="share", set_full="share")
    assert 'class="fireflyer-dashboard-cell is-full"' in opened.text
    assert 'id="ff-full-state" hx-swap-oob="true"' in opened.text
    assert '<input type="hidden" name="full" value="share">' in opened.text
    assert _query(opened) == {"f": ["x"], "full": ["share"]}
    assert opened.headers["HX-Replace-Url"].endswith("#Tab")


def test_the_page_size_field_goes_into_the_link(client):
    sized = _cell(client, cid="rows", full="rows", set_per="12")
    assert _rows(sized.text) == 12
    assert '<input type="hidden" name="per" value="12">' in sized.text
    assert _query(sized) == {"f": ["x"], "full": ["rows"], "per": ["12"]}


def test_closing_drops_the_state_and_the_page_size(client):
    closed = _cell(client, cid="rows", full="rows", per="12", set_full="-")
    assert "is-full" not in closed.text.partition(">")[0]
    assert _rows(closed.text) == 5                          # the YAML's pagination again
    assert '<input type="hidden" name="full" value="">' in closed.text
    assert _query(closed) == {"f": ["x"]}


def test_a_redraw_of_the_cell_keeps_full_screen(client):
    """A page of the table in full screen: the hidden inputs carry the state."""
    page = _cell(client, cid="rows", full="rows", per="12", table_page="2")
    assert 'class="fireflyer-dashboard-cell is-full"' in page.text
    assert _rows(page.text) == 12
    assert "HX-Replace-Url" not in page.headers and "ff-full-state" not in page.text


def test_a_filter_click_keeps_full_screen(client):
    """A filter click draws the dashboard again: it keeps the state."""
    page = client.post("/dashboard", data={"yaml_text": _YAML, "toggle": "share|status=paid",
                                           "full": "share", "per": "7"})
    assert '<input type="hidden" name="full" value="share"><input type="hidden" name="per" value="7">' in page.text


def test_a_link_opens_the_chart_in_full_screen(client):
    result = client.post("/execute?full=by_city&per=9", content=_YAML,
                         headers={"Content-Type": "application/yaml"}).json()
    assert '<input type="hidden" name="full" value="by_city">' in result["html"]
    assert '<input type="hidden" name="per" value="9">' in result["html"]


def test_the_editor_shows_the_button_in_view_mode_only():
    """dashboard.css hides the button; editor.css shows it in view mode, and
    with `visibility`, so a hidden one takes no click."""
    from fireflyer.web.assets import STATIC_DIR
    from fireflyer.dashboard import _CSS

    base = re.search(r"\.fireflyer-full-btn \{(.*?)\}", _CSS, re.S).group(1)
    assert "display: none;" in base
    editor = (STATIC_DIR / "editor.css").read_text()
    assert ".layout.mode-view .fireflyer-full-btn { display: inline-flex; visibility: hidden; }" in editor
    rules = re.findall(r"[^{}]*\{[^}]*\}", re.sub(r"/\*.*?\*/", "", editor, flags=re.S))
    button_rules = [r for r in rules if "fireflyer-full-btn" in r]
    assert button_rules and not any("opacity" in r for r in button_rules)
