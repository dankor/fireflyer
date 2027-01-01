# Heat map

## Purpose
A grid of cells: the values of one column down (`y`, the rows), the values of
another across (`x`, the columns). Each cell's colour shows a calc's value for
that pair, on one colour ramp — two dimensions at a glance, such as "who uses
what, and when".

## Behavior
- Reads its data as every chart does (`scan_chart`), applies its `filters`,
  then computes the calc for each `(y, x)` pair in one pass
  (`CalcSet.aggregate`). A dictionary column reads its names, a level
  (`product.group_name`) is a column of its own, a null is **Unknown**, and a
  tree column reads its first level — with no code here.
- **A date on an axis** buckets as the bar's does: to the finest grain (day,
  week, month, quarter, year) that keeps its buckets within `limit`, in time
  order (`chart/bar` `pick_grain`, `label_expr`). A date on `x` has the bar's
  grain picker (A Y Q M W D) under the grid; a date on `y` has the automatic
  grain only.
- **The order** comes from one `sort:` list, as the table's: each axis takes
  the first key that is about it — its own column (by name), or the calc (by
  the row's or the column's total); `-` descends. With no such key the rows go
  by total, the biggest first, and the columns by name. A date axis is in time
  order whatever the list says; Unknown is last.
- **`limit`** (100) is the most rows, and the most columns, drawn: the biggest
  by total on a category axis, the latest buckets on a date axis. A note
  under the grid says what it left out: "+3 rows · +1 columns not shown".
- **The colour**: the theme's accent, mixed into the card's colour by the
  cell's share of the ramp — from 0 (or the smallest value, when one is below
  0) to the largest value. The lowest value is a faint tint, not the card's
  colour. A pair with **no rows** is an empty cell: an outline, no colour — no
  data is not 0. An undefined value (a division by zero) is empty too.
- **The text in a cell** is its share of the cells drawn, as a pie's slice:
  `57.7%`, one decimal. When the cells do not add up — a value below 0, or a
  tree column on an axis, where a row is in two cells (`chart/pie`
  `overlaps`) — the text is the value in the calc's `format`, with no share.
  It shows when the cell is wide enough for it: one rule for each length of
  text, a container query on the cell's width. The text is light on a strong
  cell (past the middle of the ramp), the ink colour on a faint one.
- **The legend** under the grid: the ramp, its two ends in the calc's
  `format`.
- **The tooltip** (on hover): the row's column and item (`Order status ·
  paid`), the column's column and item (`Channel · web`), each with its
  column's description; then the calc's name, its exact value
  (`calcs.exact_value`) and the share, and its description when it has one.
  Each line is led by an icon (the heat map's own icon for a column, Σ
  for the calc), a description shows at
  most two lines, and the card is as wide as its text, up to
  `clamp(240px, 30vw, 400px)`. Under the cell, centred on it, and moved in
  where it would leave the window at a side —
  the card the other charts show. It is anchored to its cell (a real CSS box)
  with `position: fixed`, so the grid's scroll can't cut it off; without CSS
  anchoring it sits above the cell.
- **The grid** is HTML, a CSS grid of cells, not one SVG. It fills the card;
  a cell keeps its smallest size (24 px high; as wide as its column's name,
  36 to 140 px), and past that the grid scrolls
  down and sideways inside the card. The row names (left) and the column
  names (top) stay in view (`position: sticky`). A column name is written
  flat, over its column, so the ramp under the grid stays clear. A column is as
  wide as its widest name (`COL_MAX` at most); a longer name ends in "…", and
  its tooltip has all of it.
- **A click** (inside a dashboard): on a cell, a filter on both dimensions in
  one token, as a bar's segment (`h|channel=web|unit=North`); on a row's or a
  column's name, a filter on that one. A date bucket filters its range,
  both ends in. The chart that clicked lights the cells it selected and
  fades the rest.
- Both `x` and `y` are required, and they are two columns. A column the
  dataset lacks is the chart's error.

A **period** (`to_period()`, see `architecture.md` → Periods) can't be the
heat's `x` or `y`: a heat groups its rows, and a period puts a row in no one
group. The chart then shows an error (`scan.ColumnError`), and the column
picker doesn't offer it. A filter on a period works as on any column.

## Theming
- Every colour is a theme token: the card, the names, the empty cell's
  outline, and the ramp, which mixes `--ff-accent` into `--ff-panel` — light
  cells on a light card, dark ones on a dark card. The light text on a strong
  cell is the one fixed colour (white).

## Parameters
- `dataset: str` — the dataset.
- `title: str` — chart title.
- `description: str = ""` — what the chart shows, in a sentence; read in the
  dashboard's filter panel.
- `y: str` — the rows: a column, a column calc or a dictionary's level.
- `x: str` — the columns: the same.
- `calc` — a calc **key** from the dashboard's `calcs:` block, or an inline
  calc dict standalone. `None` means a row count.
- `sort: list = []` — keys, `-` for descending: an axis's column or the calc.
- `limit: int = 100` — the most rows, and the most columns.
- `filters: list = []` — declarative pre-filter, applied first.

## Editor params
Edit-modal schema (`Heat.PARAMS`): dataset, title, description, `y` and `x`
(the column picker, a dictionary's levels folded under their column), calc,
sort (a list), limit (number), filters (filter builder). Widgets live in
`fireflyer/params.py`.
