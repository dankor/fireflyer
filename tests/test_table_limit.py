"""The table's row cap comes last: filters, then the grouping, the search and
the sort, and only then the first `MAX_ROWS` — so a limit never decides which
groups rank, or hides a row a filter or the search finds."""

import re

import fireflyer as ff
from fireflyer.chart.table.chart import MAX_ROWS


def _dashboard(chart: str, rows: int = 1100) -> ff.Dashboard:
    """`rows` orders, one per unit `u0`…, each worth its number — so the last
    unit is worth the most, and sits past the first thousand rows."""
    csv = "\n".join(["unit,amount"] + [f"u{i},{i}" for i in range(rows)])
    return ff.Dashboard.from_yaml(
        "name: T\ncalcs:\n  orders:\n    revenue: {agg: sum, formula: to_number(amount)}\n"
        f"charts:\n  t: {{type: table, dataset: orders, title: T, pagination: 0, {chart}}}\n"
        'layout:\n  - ["@30", t]\ndatasets:\n  orders: |\n'
        + "".join(f"    {line}\n" for line in csv.splitlines())
    )


def _first_cells(html: str) -> list[str]:
    """Each body row's first cell, in the chart's table (not the filter panel's)."""
    body = html[html.index('<article class="fireflyer-chart'):]
    return re.findall(r"<tr[^>]*>\s*<td[^>]*>\s*(?:<[^>]+>\s*)*([^<\s][^<]*?)\s*<", body)


def test_the_top_groups_rank_first_though_they_are_past_the_cap():
    """3000 groups: a cap before the sort would keep an arbitrary third of
    them (`group_by` has no order), the top three among them by luck only."""
    html = _dashboard("columns: [unit], measures: [revenue], sort: ['-revenue']", rows=3000).render_cell("t")
    cells = _first_cells(html)
    assert cells[:3] == ["u2999", "u2998", "u2997"]
    assert len(cells) == MAX_ROWS                                  # the cap still holds


def test_a_raw_tables_filter_finds_rows_past_the_cap():
    html = _dashboard("columns: [unit], filters: [{column: unit, op: in, values: [u1050, u1099]}]").render_cell("t")
    assert sorted(_first_cells(html)) == ["u1050", "u1099"]


def test_a_raw_tables_sort_ranks_every_row():
    html = _dashboard("columns: [unit, amount], sort: ['-amount']").render_cell("t")
    assert _first_cells(html)[:1] == ["u1099"]


def test_the_search_finds_a_row_past_the_cap():
    for chart in ("columns: [unit]", "columns: [unit], measures: [revenue]"):
        html = _dashboard(chart).render_cell("t", table_query="u1077")
        assert _first_cells(html) == ["u1077"]
