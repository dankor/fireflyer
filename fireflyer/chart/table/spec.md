# Table chart

## Purpose
Display the contents of a CSV as a tabular HTML view.

## Behavior
- Reads the CSV.
- **Two modes, chosen by whether `measures` is set.**
  - **No measures — raw rows.** Row by row, no aggregation, at most 1000
    rows (the cap below). `columns` picks which columns to show and in what order; with no
    `columns`, every column shows, including the dataset's **column calcs** (they're
    materialized onto the scan, so a table on that dataset lists them too).
  - **With measures — grouped.** `columns` become the grouping keys and each
    measure is one output column. A measure is a **calc key** from the
    dashboard's `calcs:` block, computed by the same engine the other charts
    use — so per-calc `filters` and derived ratios behave identically here.
    `measures` with no `columns` gives a single row of grand totals.
- **A time** shows in the viewer's zone, to the minute (`2026-06-01 09:30`), and
  a time of 00:00 as the date alone; the filter panel names the zone.
- A measure column is headed by the calc's **`name`** and formatted with the
  calc's own **`format`** token, so a figure reads the same as it would in a
  number KPI on that calc. Measure columns are always right-aligned.
- **The 1000-row cap comes last**: the filters, the grouping, the search and
  the sort apply first, then the first 1000 rows of that answer, then the page.
  So a sort ranks every group (or row), and a filter or the search finds a row
  past the first thousand. A sorted or searched raw table reads every filtered
  row of its columns, in one top-k pass; with neither, the read stops once it
  has its rows.
- **A column calc relabels the column it overlays.** A dimension column headed
  by a column calc shows that calc's **`name`** and its `description` in the
  header card — so `status: {name: Order status, formula: status}` retitles the
  column without renaming it; `columns:`, filters and crossfilter tokens all keep
  using the key. A plain dataset column shows its own name (see architecture.md,
  "Calcs").
- **A column calc with a `format`** shows each cell in that format: a
  number of seconds with `0.0<s>` reads `11h`, as a measure would. A date
  difference is seconds (see architecture.md, "Calcs"), so
  `inside: {formula: 'lesser(filter_value(stay)[1], stay[1]) - greater(filter_value(stay)[0], stay[0])', format: 0.0<s>}`
  shows the part of each stay inside the filter's dates.
- **A null grouping key is one group.** Polars' `group_by` treats every null as
  a single group, and every measure is computed in that one `group_by`
  (`CalcSet.aggregate_many`), so no join splits it. The cell renders blank, not
  `None`.
- **Filters** apply first, in both modes: before the grouping, and before the
  cap.
- **`sort`** is a list of keys, most significant first, each optionally prefixed
  `-` for descending or `+` for ascending (bare = ascending): `['-revenue',
  '+status']`. It can name a grouping column or a measure. A key the frame
  doesn't have is skipped rather than raised on, matching how a filter treats an
  absent column.
- Right-aligns numeric columns; left-aligns everything else.
- Formats numeric cells with thousands separators (e.g. `1,234,567`).
- **Measure cell tooltip.** Every measure cell has a hover card, the same one the
  other charts show for an item: the row's dimension values as the header
  (`paid · 2026-06-01`), then the calc's name with its **exact** value —
  12 significant digits and thousands-separated — then the calc's `description` when it has
  one. The cell itself is formatted by the calc's `format` token, so `1.9m $` on
  screen and `1,943,458` in the card is precisely what the exact value is for
  (see SKILL.md "Tooltips"). With no grouping columns the row isn't *about*
  anything, so the card drops the header and leads with the name/value row.
  **Dimension and raw-row cells get no card** — their text is already the full
  value, so one would only repeat what's on screen, and a table can render a
  thousand rows.
- **Header labels wrap to two lines, then ellipse.** A header is uppercased and
  was `nowrap`, so a long calc name reserved a whole line of column width —
  headers, not data, were what made columns wide. The label now wraps within
  `--ff-header-max` (16ch) to at most two lines and ellipses past that; the
  tooltip carries the full name, so nothing is lost. The clamp lives on an inner
  span because changing a header cell's `display` would drop it out of the table
  layout. A line breaks between words, never inside a word
  (`overflow-wrap: break-word`). Only a single token wider than 16ch breaks,
  at the max.
- **Column header tooltip.** A header with a description shows a hover card:
  the header, then the description. This covers a **measure** column (headed by
  the calc's `name`), a **column calc** shown as a dimension, and a **dataset
  column** whose mapping has a `name:` (the header) and a `description:` (see
  architecture.md → "Names and descriptions") — the description is where you
  find out what the label stands for, the same role it plays in the
  pie/bar/number cards. A column with no description gets no card — **unless its name
  is long enough for the two-line clamp to cut it**, in which case the card
  carries the full name (`HEADER_CLAMP_CHARS`, a heuristic: real glyph widths
  aren't knowable server-side, so it errs toward showing). Described headers
  carry a dotted underline and a `help` cursor, without which the explanation
  would be undiscoverable; a header that is merely clamped gets no underline,
  since the ellipsis already announces itself. CSS-only; the header cell is itself the anchor (a real CSS
  box, no marker element needed), and via anchor positioning the card escapes the
  scrolling table body and the dashboard cell, flipping on either axis to stay
  on-screen (see SKILL.md "Tooltips").
- **Row click crossfilters.** Inside a dashboard, clicking a row emits a filter
  naming **every dimension in that row** — one token with a part per column,
  toggling as a unit (click again to clear the whole combination), the same shape
  the bar uses for its two-dimension segments. Grouped, the dimensions are the
  `columns:` the table groups by; raw, they're every column shown, so a click
  drills to that one record. Measures are values, never filter terms. A null
  dimension is Unknown, and its part of the token is `∅` (null): clicking
  `(name=null, team=x)` filters on both, not on `team=x` alone. Token
  values come from Polars' string cast — the same cast `filters.predicates`
  compares against. A date is the exception: a date column takes `between`
  only, so its part is the range of the cell's minute (`filters.value_part`).
  The emitting table is **exempt from its own filter** (it keeps showing every
  row), with the selected row tinted and edge-marked and the rest dimmed — the
  same treatment the pie and bar give a selection. Standalone there's no
  dashboard to emit into, so rows aren't clickable.
- Alternating row backgrounds; hover highlights the row under the cursor.
- An empty dimension cell reads **Unknown**, in italic and muted. `sort` puts
  Unknown last, in both directions, and the search box finds it by that word.
  An empty measure cell stays blank.

A column of a dictionary's ids (`lookup()`, see `architecture.md` →
Dictionaries) needs no code here: the table reads each item's key (its name
and its id), so two items with one name are two rows. A cell shows the name,
with the id as its `title` (`#7`); the table sorts by name, then by id, and
its search reads the name only. An id the dictionary doesn't have is Unknown.
A dictionary's **level** in `columns` (`product.group_name`, see
`architecture.md` → Dictionaries → A level as a dimension) is a column of its
own: the table groups by it, Unknown for an item the dictionary lacks or one
with no value there. A name in `columns` that the dataset lacks is an error —
the table no longer leaves it out.
A tree row shows its unit's name, with the id as its `title`.

A **period** (`to_period()`, see `architecture.md` → Periods) is a raw
table's column only (`takes_periods`); in a table with `measures` it is an
error, as a table can't group by it. A cell shows its start and its end,
`2026-06-08 14:00 – 2026-06-11 11:00`, and an empty end as `…`. `sort`
orders it by its start, then its end, an empty start first. The search box
does not read it. A click on its row carries the period's own start and end
(an empty end: the start), as `between`, with the row's other columns. With
no `columns`, the table shows the period, never its hidden parts.

## Tree

A **tree column** in `columns` (a list of a dictionary's ids, from the row's
own unit to the root — see `architecture.md` → Dictionaries → Tree columns)
makes a grouped table a tree. No param turns it on. The code is in `tree.py`.

- **All** is the first row: the measures of every row the filters let through.
  Under it are the units of the **first level**: the root, or each unit that a
  filter picks. A row under two picks counts in both, so they can add to more
  than All.
- **+** opens a unit: the units one level down, each from the rows whose list
  holds the unit — the item just before it. **−** closes it. All closes too.
  Neither changes a filter (the button's click is its own: `consume`).
- The rows of a unit itself — its list *starts* with the unit — are a row
  "(North)", in italic, so the units under a unit add up to it. A unit row is
  computed from its own rows, so `dcount` and `avg` stay right.
- An id the dictionary doesn't have, or an empty list, is **Unknown**, which
  doesn't open.
- Units sort by `sort` (by name when it names no column); "(North)" and
  Unknown come last.
- Each open unit pages its units, `pagination` at a time, with a pager
  "‹ 1/3 ›" under them. `pagination: 0` shows them all.
- **Columns before the tree column** group the table as usual (the main pager
  pages the groups); each group has its own All, closed. **Columns after it**
  split each row of the tree: one row for each of their values, the unit's
  name on the first.
- **What is open** is kept by the page: a hidden `tree` input per table,
  `<cid>|<state>` (JSON: the keys of the open rows and their pages,
  `tree.State`), beside the filters, and in the URL as `t` — so a reload, a
  link, or a click that filters the dashboard keeps the tree as it is. A
  + / − or a page posts `set_tree` to its cell, which writes the page's
  state back out of band. With none, All is open (with columns before the
  tree, nothing).
- A click on a unit row is a crossfilter on "the list contains the unit"
  (with its group's and split's values). All and "(North)" rows are no
  click. There is no search box.
- One tree column in a table: two are the chart's error. Without `measures`
  (raw rows) a tree column shows each row's own unit, never the list.

## Theming
Card, header, row stripes, hover highlight, borders, search input, and pagination colors come from the shared light/dark token set (see architecture.md "Theming"). The chart follows the viewer's OS preference unless a `data-ff-theme="light|dark"` override sits on the chart's `.fireflyer-chart-root`, the dashboard, or `<html>`; `to_html(theme=...)` forces one palette for standalone rendering.

## Parameters
- `dataset: str` — path to the CSV.
- `title: str` — chart title.
- `description: str = ""` — optional; what the chart shows, in a sentence. Not drawn on the
  chart: the dashboard shows it at the top of the chart's filter panel.
- `columns: list = []` — columns to show, in order. With `measures` set these
  are the **grouping keys**. Empty means every column (raw mode) or no grouping
  at all — one totals row (grouped mode). A column calc's key works here, since
  it acts as a dimension.
- `measures: list = []` — calc **keys** from the dashboard's `calcs:` block,
  each rendered as one aggregated column. Empty means raw rows, no aggregation.
  A key must name a value (an aggregate or derived calc); a column calc is a
  dimension and is rejected at parse time, as it is for a chart's `calc:`.
- `sort: list = []` — ordering keys, most significant first, each optionally
  prefixed `-` (descending) or `+` (ascending; also the bare default), e.g.
  `['-revenue', '+status']`. Names a grouping column or a measure.
- `search: bool = True` — render a search input above the table that filters rows by case-insensitive substring match across all columns.
- `pagination: int = 5` — rows per page. `0` disables pagination (show everything in the 1000-row cap).
- `filters: list = []` — declarative pre-filter applied first: before the grouping, the search, the sort and the 1000-row cap. Each entry is `{column, op (in|ni), values}`. Filters whose `column` is absent from the CSV are silently skipped. See architecture.md "Filters".

## Search + pagination
- **Standalone**, controls hit `/chart/table` with `?q=...&page=N` and swap the
  chart fragment in place. **Inside a dashboard** they post to `/dashboard/cell`
  instead, re-rendering that one cell (the same endpoint the bar's grain buttons
  use). The reason is that only the dashboard holds the `calcs:` block: a chart
  rebuilt from URL params alone loses its `measures` — and its column calcs, which
  is a bug the old wiring already had. No other JavaScript.
- The chart's outer container has a stable id; htmx swaps the whole container so search and pagination state both re-render together.
- Search input fires on keyup (debounced) and resets to page 1.
- **In full screen** (architecture.md → Server-rendering, htmx-only → Full
  screen), a number field beside the pager sets the viewer's rows a page. It
  replaces `pagination` there, goes back to page 1, is never saved, and goes
  when full screen closes. It shows with one page too, so a viewer can ask
  for fewer rows.
- Search is applied before pagination — page count reflects filtered row count.
- Pagination footer shows prev / numbered pages / next. Hidden when only one page after filtering.
- When `to_html()` is invoked outside the Fireflyer web app, the controls render but htmx is absent, so they are inert. Acceptable for MVP.

## Editor params
Edit-modal schema (`Table.PARAMS`): dataset (dropdown), title (text), description (text), columns,
measures and sort (ordered lists), search (checkbox), pagination (number),
filters (filter builder). The three lists use `ListParam` — a row per entry,
dragged by its grip to reorder, ✕ to remove, a + to add from a searchable menu
— rather than a multi-select, because all three are order-sensitive: columns
offers the dataset's columns (column calcs too), measures its value calcs, and
sort the table's output (its columns — every one while that list is empty — and
measures), each sort row with an arrow for ascending / descending (`-name`).
The form still submits each list as comma-separated text. Widgets live in
`fireflyer/params.py`, the list's script in `web/static/list-builder.js`.
