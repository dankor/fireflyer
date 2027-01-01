"""The heat map (`type: heat`): a grid of `y` down and `x` across, each cell
a calc's value on one colour ramp."""

import html as html_mod
import json
import re

import pytest

import fireflyer as ff
from fireflyer.dashboard import DashboardError

_DATA = """unit,channel,day,amount
North,web,2026-06-01,10
North,web,2026-06-02,5
North,shop,2026-06-01,3
South,web,2026-06-03,7
,shop,2026-06-03,1
"""


def _yaml(chart: str, data: str = _DATA) -> str:
    return (
        "name: H\ncalcs:\n  orders:\n"
        "    revenue: {name: Revenue, description: Booked, agg: sum, formula: to_number(amount)}\n"
        "    when: {formula: 'str2dt(day, YYYY-MM-DD)'}\n"
        f"charts:\n  h: {{type: heat, dataset: orders, title: H, {chart}}}\n"
        '  t: {type: table, dataset: orders, title: T, columns: [unit, channel]}\n'
        'layout:\n  - ["@40", h, t]\ndatasets:\n  orders: |\n'
        + "".join(f"    {line}\n" for line in data.strip().splitlines())
    )


def _cell(chart: str, cf_tokens=(), data: str = _DATA) -> str:
    return ff.Dashboard.from_yaml(_yaml(chart, data)).render_cell("h", cf_tokens=list(cf_tokens))


def _rows(html: str) -> list[str]:
    return re.findall(r'class="fireflyer-heat-name fireflyer-heat-row[^"]*"[^>]*>([^<]*)<', html)


def _cols(html: str) -> list[str]:
    return re.findall(r'class="fireflyer-heat-name fireflyer-heat-col[^"]*"[^>]*><span>([^<]*)<', html)


def _tokens(html: str) -> list[str]:
    """What each click carries (`hx-vals`, JSON)."""
    return [json.loads(html_mod.unescape(v))["toggle"] for v in re.findall(r"hx-vals='(\{\"toggle[^']*)'", html)]


def _mixes(html: str) -> list[int]:
    return [int(m) for m in re.findall(r"--ff-heat-mix: (\d+)%", html)]


def test_rows_by_total_columns_by_name_unknown_last():
    html = _cell("y: unit, x: channel, calc: revenue")
    assert _rows(html) == ["North", "South", "Unknown"]
    assert _cols(html) == ["shop", "web"]
    # North·web is the largest: the full accent; South·shop has no rows: empty.
    assert max(_mixes(html)) == 100 and html.count('class="fireflyer-heat-cell is-empty"') == 2
    assert re.findall(r'legend-end">([^<]*)', html) == ["0", "15"]


def test_column_names_are_flat_at_the_top():
    """The column names come first in the grid (its top row, kept in view),
    written flat: the ramp under the grid stays clear. A column is as wide as
    its widest name, from the smallest cell up to COL_MAX."""
    from fireflyer.chart.heat.chart import CELL_PAD, CHAR_W, COL_MAX, COL_MIN

    html = _cell("y: unit, x: when, calc: revenue")             # days: 2026-06-01
    grid = html[html.index('class="fireflyer-heat-grid"'):]
    assert grid.index("fireflyer-heat-col") < grid.index("fireflyer-heat-row")
    assert "grid-template-rows: max-content repeat(" in grid
    assert "fireflyer-heat-tall" not in html
    widest = max(len(c) for c in _cols(html))
    width = min(max(widest * CHAR_W + CELL_PAD, COL_MIN), COL_MAX)
    assert width > COL_MIN
    assert f"minmax({width}px, 1fr)" in grid
    css = html[:html.index("</style>")]
    assert "writing-mode" not in css


def test_the_tooltip_names_the_pair_and_the_exact_value():
    html = _cell("y: unit, x: channel, calc: revenue")
    # Each of the pair after its column's name: the row's, then the column's.
    assert re.search(r'heat-tip-col">unit</span><span class="fireflyer-heat-tip-sep">·</span>'
                     r'<span class="fireflyer-heat-tip-item">North</span>', html)
    assert re.search(r'heat-tip-col">channel</span><span class="fireflyer-heat-tip-sep">·</span>'
                     r'<span class="fireflyer-heat-tip-item">web</span>', html)
    assert re.search(r'heat-tip-name">Revenue</span>\s*<span class="fireflyer-heat-tip-val">15</span>'
                     r'\s*<span class="fireflyer-heat-tip-pct">57.7%<', html)
    assert 'heat-tip-desc">Booked<' in html


def _vals(html: str) -> list[str]:
    return re.findall(r'class="fireflyer-heat-val" data-len="\d+">([^<]*)<', html)


def test_a_cell_shows_its_share_of_the_cells_drawn():
    """As a pie's slice: North·web is 15 of 26."""
    assert _vals(_cell("y: unit, x: channel, calc: revenue")) == ["11.5%", "57.7%", "26.9%", "3.8%"]


def test_a_value_below_0_shows_values_not_shares():
    data = _DATA.replace("North,shop,2026-06-01,3", "North,shop,2026-06-01,-3")
    html = _cell("y: unit, x: channel, calc: revenue", data=data)
    assert "%" not in "".join(_vals(html)) and "heat-tip-pct" not in html.split("<article")[1]


@pytest.mark.parametrize("sort, rows, cols", [
    ("[unit]", ["North", "South", "Unknown"], ["shop", "web"]),
    ("[-unit]", ["South", "North", "Unknown"], ["shop", "web"]),
    ("[-revenue]", ["North", "South", "Unknown"], ["web", "shop"]),
    ("[channel, -unit]", ["South", "North", "Unknown"], ["shop", "web"]),
])
def test_one_sort_list_orders_both_axes(sort, rows, cols):
    html = _cell(f"y: unit, x: channel, calc: revenue, sort: {sort}")
    assert (_rows(html), _cols(html)) == (rows, cols)


def test_limit_keeps_the_biggest_and_says_what_it_left_out():
    html = _cell("y: unit, x: channel, calc: revenue, limit: 1")
    assert _rows(html) == ["North"] and _cols(html) == ["web"]
    assert re.search(r"\+2 rows · \+1 columns not shown", html)


def test_a_date_axis_buckets_in_time_order_and_a_click_is_its_range():
    html = _cell("y: unit, x: when, calc: revenue")
    assert _cols(html) == ["2026-06-01", "2026-06-02", "2026-06-03"]
    tokens = _tokens(html)
    assert "h|when~2026-06-01 00:00+00:00~2026-06-01 23:59+00:00" in tokens
    assert "h|when~2026-06-01 00:00+00:00~2026-06-01 23:59+00:00|unit=North" in tokens
    # The grain picker, for a date on `x`.
    assert 'class="fireflyer-heat-grain"' in html and '"set_grain": "h|month"' in html


def test_a_click_on_a_cell_filters_both_and_on_a_name_one():
    dash = ff.Dashboard.from_yaml(_yaml("y: unit, x: channel, calc: revenue"))
    html = dash.render_cell("h")
    tokens = set(_tokens(html))
    assert {"h|channel=web|unit=North", "h|unit=North", "h|channel=web", "h|unit=∅"} <= tokens
    table = dash.render_cell("t", cf_tokens=["h|channel=web|unit=North"])
    body = table[table.index('<article class="fireflyer-chart'):]
    assert re.findall(r"<td[^>]*>(North|South|web|shop)</td>", body) == ["North", "web", "North", "web"]
    # The chart that clicked lights its cell, and fades the rest.
    lit = dash.render_cell("h", cf_tokens=["h|channel=web|unit=North"])
    assert "fireflyer-heat has-selection" in lit
    assert len(re.findall(r'class="fireflyer-heat-cell[^"]*is-active', lit)) == 1


def test_a_value_shows_in_a_cell_wide_enough_for_it():
    html = _cell("y: unit, x: channel, calc: revenue")
    assert re.search(r'@container ff-heat-cell \(max-width: \d+px\) \{ \.fireflyer-heat-val\[data-len="5"\]', html)
    assert '<span class="fireflyer-heat-val" data-len="5">57.7%</span>' in html


def test_a_heat_map_needs_two_axes():
    with pytest.raises(DashboardError, match="both `x`"):
        ff.Dashboard.from_yaml(_yaml("y: unit, x: '', calc: revenue"))
    with pytest.raises(DashboardError, match="two columns"):
        ff.Dashboard.from_yaml(_yaml("y: unit, x: unit, calc: revenue"))


def test_a_column_the_data_lacks_is_the_charts_error():
    assert "has no column &#x27;nope&#x27;" in _cell("y: nope, x: channel, calc: revenue")
