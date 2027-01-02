# Changelog

All notable changes to Fireflyer are documented here.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.49.0] - 2027-01-02

### Added

- **A dictionary column shows names on the dataset page.** Its bars of the
  most frequent values and its first values show the name of each id. Move
  the pointer on a name to see its id (`#7`). An id the dictionary does not
  have shows as **Unknown**. A viewer who can't read the dictionary sees the
  ids.

### Fixed

- **A dictionary a role can't read locks only the charts that use it.** It
  locked every chart of the dataset that looks it up, a total too. Now a
  chart locks only when it shows the dictionary's column or filters on it. A
  raw table shows every column, so it still locks.
- **A lock says what access is missing.** Under the chart's id it shows, for
  example, "no access to the dictionary common:zones" or "no access to the
  dataset orders". A permission that filters on a column the dataset does not
  have names that column.

## [0.48.0] - 2027-01-02

### Added

- **A chart in full screen.** In view mode, a button before a chart's filter
  badge shows the chart over the whole window. The same button or Esc closes
  it. It stays open when you filter or go to another page of the chart, and
  the link keeps it (`?full=<chart>`). It is CSS, with no script in the
  chart's output.
- **The rows or bars a page, in full screen.** A table and a bar chart get a
  number field beside the pager. The number is the viewer's: the dashboard
  does not save it, and it goes when full screen closes. The link keeps it
  (`&per=20`).
- **Pages of bars.** A bar chart of many categories shows them one page at a
  time, with a pager `‹ 2 / 7 ›` under the bars. `pagination` sets the bars a
  page: left out, 30 across and 20 down; 0 draws every bar and scrolls. A
  bar's height is measured against the biggest bar of all pages. A date axis
  keeps its scale.

### Changed

- **A category axis opens on its biggest bars.** Past 30 categories it opened
  on the smallest 30, with the date axis's scale. Now it opens on page 1.
- **A filter sends the charts back to their first page.** A page then holds
  other bars. A date axis goes back to its most recent bars. The chart you
  clicked keeps its page, so the bar you clicked stays in view.
- **A heat map's column names are at the top, written flat.** They were at
  the bottom, against the colour scale, and a long one stood on its side. A
  column is now as wide as its name, up to 140 px.
- **Esc closes an open filter panel** in full screen, before full screen.

### Fixed

- **The firefly loader looks as the mock does.** A column is a head and a
  trail of two dots, and the three columns rise 20 px from one line. The
  disc behind a busy chart is gone: the chart fades and the fireflies fly
  over it.

## [0.47.0] - 2027-01-01

### Added

- **A firefly shows while a chart loads.** The logo's three columns of
  fireflies rise, gold on dark and amber on light. It replaces the ring
  spinner in a cell that loads for the first time.
- **A chart that draws again now shows that it is busy.** After a click on
  a table's page, a tree's + or −, a grain, a legend page, or a filter, the
  chart fades and the firefly shows over it. It waits 150 ms, so a quick
  answer shows nothing. A request for a part of the filter panel, such as a
  value list, does not fade the chart. It is CSS only, with no script. With
  reduced motion, the fireflies stand still.

### Changed

- **A slow request no longer makes other requests wait.** 66 routes did
  their work (the database, S3, a dataset, a password hash) on the server's
  event loop, so every other request, the health probes too, waited for it.
  They are now plain routes in the server's thread pool. With 12 cells and
  4 calendars loading at once on S3, `/healthz` took 226 ms, now 11 ms.
- **The cells of a dashboard draw in parallel.** At most 4 renders run at
  once, where there was one. On S3 with 2 CPUs, 12 cells took 585 ms, now
  413 ms. The limit keeps the memory of the renders in flight bounded.
- **The filter panel opens faster.** A filter's fields read the dataset once,
  and read only the dictionary they show. On S3, a date column's fields (the
  calendar) took 38 ms, now 10 ms, and the panel's + took 14 ms, now 6 ms.
  The field list still checks the viewer's access to each dictionary. The
  chart form reads its dataset once, where it read it 6 times.

## [0.46.4] - 2027-01-01

### Changed

- **Big dashboards draw faster.** For a dashboard of 124 charts (73 KB of
  YAML), page 2 of a table on a dictionary of 100,000 items took 285 ms on
  S3, and now takes 23 ms. The first request took 372 ms, now 69 ms.
  - The server parses a dashboard's YAML once for each text, with libyaml.
    The check of repeated tab names uses the same parse. It took 200 ms, now
    3 ms. A changed dashboard is parsed again, and a text over 1 MiB each
    time.
  - Polars builds a dictionary's names, not Python: a render makes no map of
    every item. A filter finds only the items that it names.
  - The server reads and checks a dictionary once for each build. It reads
    it again when the dictionary is built again. Access is checked on each
    request.
  - One render opens each Parquet file once and finds each source once. On
    S3, each new scan sent a request for the schema.
  - No data or results are kept: a table's next page computes again, and the
    next render reads a new build.

## [0.46.3] - 2026-12-31

### Changed

- **Charts draw faster.** A chart that reads a dataset with a long history
  draws several times faster. For a dataset with 20 versions and two
  dictionary columns, one chart took 470 ms, and now takes 11 ms.
  - One render reads the details of each dataset once, not several times. It
    reads a dictionary once, also when two columns use it.
  - Mappings and the documents of datasets are read with libyaml, when
    PyYAML has it.
  - A stored mapping is brought up to date once, not on each read.
  - The details of a dataset read its mapping once, not five times
    (`column_map.details`).
  - The server parses the document of a dataset once for each text that the
    catalog gives. A changed document is parsed again.
  - A chart reads a dictionary only when it uses its column: it shows the
    column, or a filter names it or one of its levels. For a number chart on
    a dataset with a dictionary of 50,000 items: 27 ms, now 3.5 ms.

## [0.46.2] - 2026-12-31

### Fixed

- **A slow chart no longer blocks the health probes.** A dashboard's cells and
  the chart form's preview render on one background worker, not on the
  server's event loop. `/healthz` and `/ready` answer while a chart builds.
  - Only one cell renders at a time, so a large dashboard does not use more
    memory than its largest chart.
  - Each request keeps its own time zone.

## [0.46.1] - 2026-12-31

### Fixed

- **A `lookup()` must name a dictionary.** If a column's `lookup()` names a
  dataset that is not there, or one that is not a dictionary, **Save** refuses
  the mapping. Before, the version was built and its charts showed the error.
  - The error names the column, for example "column 'city': there is no
    dictionary 'towns'".
  - A dictionary of another group must be one that you can read.
  - The edit form's check finds a `group:` reference too. Before, it checked
    only a dictionary of the dataset's own group.

## [0.46.0] - 2026-12-29

### Added

- **Explore: talk to a dataset.** The dataset page has a sixth mode,
  **explore** (the magnifying glass), while the AI assistant is on. Someone
  else's dataset gets a view | explore switch.
  - Ask a question about the data. The assistant answers in text, and adds a
    chart when a chart answers the question.
  - Each chart is a live dashboard card: its filter button, tooltips and
    clicks work as on a dashboard. A click on a bar filters every card of the
    thread.
  - **Chart | YAML** under an answer shows the chart's YAML in place of its
    card.
  - The column list stays on the left, with each column's description under
    its name. A click on a column puts it into the question.
  - The first questions come from the columns, for example "Sum of amount by
    Sales channel".
  - The assistant reads the columns only, never the rows.
  - The browser keeps the thread for seven days. **＋** starts a new one.
  - The dashboard button makes a dashboard of the thread, under the name that
    you give.

### Changed

- `/execute?editing=0` draws a dashboard with no editor controls.
- `/d/<group>/new` takes `yaml_text`: the new dashboard is that YAML, under
  the name given.
- The tests turn the AI assistant off, also when the machine has a key.

## [0.45.0] - 2026-12-27

### Added

- **A new dataset page.** View mode and edit mode are a list of the columns
  beside an inspector of the column that you pick.
  - The list starts with the dataset's own entry: its rows, columns, size,
    version, source and state, and checks such as "3 columns have no
    description". A click on a check filters the list.
  - The columns are A–Z by the name shown. **Dataset order** in the filter
    menu shows the mapping's order. Only there can you drag a column to
    another place.
  - A search (`/`) finds a key or a name. One filter menu has the order, the
    tags and the types. A pick shows as a chip.
  - The inspector shows the column's name, key, type, tags, description,
    formula, values and the dashboards that read it.
  - `?column=<key>` in the link opens the page on that column. ↑ and ↓ go to
    the next column. **E** opens edit mode.
- **A profile of each column's values.** The build counts the empty rows, the
  range of a number or a date, and the 10 most frequent values. The inspector
  shows the most frequent values as bars.
- **Tags on a column.** `tags: [money, sales]` in the mapping. Use them to
  find columns on the dataset page. A change to tags makes a new version with
  no build.
  - `hidden` is the tag of a service column (`service: true`).
  - Fireflyer adds **auto tags** that you can't edit: no description, not
    used and empty values.
  - The tag field offers the tags of the group's other datasets.
- **A dictionary column has its own icon** (the book), and a tree column the
  tree icon. The type filter lists them as types of their own. The column's
  type chip links to the dictionary.
- **Edit mode checks a formula as you write it.** A moment after a change, it
  shows the type and a few values from the upload's first 1000 rows, or the
  error. A badge beside **Save** counts the columns with an error.
  - **Read as** beside the formula wraps the column in `to_number()`,
    `str2dt()`, `to_bool()` or `to_list()`.
  - A `lookup()` of a dictionary that the group does not have is an error.
  - The list marks a changed, a new and a removed column. A removed column
    comes back with ↶ until you save.
  - ⌥↓ and ⌥↑ go to the next and the previous column, with the cursor in the
    same field.
  - The dataset's entry holds the settings: a dictionary's row limit, the
    uploads to keep and a query's SQL.

### Changed

- The dataset page has no columns table. Its filters and its value popover
  are now in the list and in the inspector.

## [0.44.0] - 2026-12-27

### Added

- **A calc can read the filters.** `filter_value(<column>)` is the filter on
  the column that narrows the chart's rows: its own, the dashboard's, a click
  on another chart, a role's and an aggregate calc's own.
  - On a date or a period, it is the range: `filter_value(stay)[0]` is its
    start, `[1]` its end. If two ranges are set, it is the dates in both.
  - On another column, it is the filter's values as text.
  - `filter_operator(<column>)` is the filter's operator: `in`, `ni` or
    `between`.
  - Both are for a dashboard's calcs. A dataset's mapping can't have them.
- **`greater()` and `lesser()`** give the largest and the smallest of two or
  more dates or numbers, for each row. They ignore an empty value. They work
  in a dataset's mapping too.
- **`stay[0]` and `stay[1]`** are the start and the end of a period.
- Together, they count the time inside the dates:
  `lesser(filter_value(stay)[1], stay[1]) - greater(filter_value(stay)[0], stay[0])`.
- A raw table shows a column calc with a `format` in that format.
- The YAML completion offers the functions in a calc's `formula`.

### Changed

- A date minus a date is a number of seconds everywhere: in a column calc and
  in a dataset's mapping too, as in an aggregate's formula before.

## [0.43.0] - 2026-12-26

### Added

- **A period column.** `to_period(<start>, <end>)` makes a column with a start
  and an end from two date-and-time columns of the mapping, or in a
  dashboard's column calc.
  - A filter on it uses the date picker. `between` keeps every row whose
    period overlaps the dates. Both ends are in, and an empty start or end is
    open.
  - A raw table shows it as `2026-06-08 14:00 – 2026-06-11 11:00`, sorts it by
    its start, and a click on it filters to its start and end. A bar, a pie, a
    heat map or a grouped table can't group by it.
  - The data stays in the two date columns, so a filter reads them directly.
    A part with `service: true` stays in the data but is hidden from people.
  - The build refuses a part that is not a date and time, and a row that ends
    before it starts.
  - The dataset page shows a period with its own icon. In edit mode, a part
    renamed in its row is renamed in the period too. The assistant and the
    YAML completion know it.

## [0.42.0] - 2026-12-25

### Added

- **A name and a description for a dataset's column.** The mapping takes
  `name:` and `description:` beside `formula:`. The name is one line of at most
  60 characters, in any script; the description has at most 500.
  - The name shows in place of the key wherever a column shows: a table's
    header, the bar, pie and heat tooltips, the filter panel, and the dataset
    page. The description shows on hover.
  - The editor's column pickers, the filter **+** form and YAML completion show
    the key, then the name. A search finds either.
  - A dashboard's column calc over the column wins with its own `name` and
    `description`. A dictionary's level takes them from the dictionary's column.
  - The assistant gets them with each dataset's columns.
  - The dataset page has a **Name** column. The description is a line of its
    own under the column's row, so the row stays one line. In edit mode, a Name field is between the key and the
    formula, and a description field is on the line under them.
- A version that changes only names and descriptions is published at once,
  with no build.
- The usage datasets name and describe each of their columns. The demo
  dashboard names and describes every column and every calc.

### Changed

- **The bar, pie and heat tooltips** name each column before its item
  (`Order status · paid`), and the column's description under it. An icon
  leads each line: the chart's own icon for a column, Σ for the calc. A description shows at
  most two lines. The card grows with the screen, up to 400px, and the value
  never runs out of it. A heat map's card stays in the window.
- A table's header breaks a line between words only. Before, a narrow column
  could split a word (`Orde` / `r`).
- **The exact value in a tooltip** has 12 significant digits: `1,742.3`, not
  `1,742.3000000000002`.

## [0.41.0] - 2026-12-24

### Added

- **Units in a calc's format.** A unit in `<…>` straight after the number
  pattern names the unit of the value. The number moves up to the biggest unit
  that fits, and the value is cut, not rounded. A space before `<` puts a space
  before the unit.
  - `<k>`: a count or amount, `k` `m` `b` `t` (`0.0<k> $`: 23400 → `23.4k $`).
  - `<s>`: seconds, shown as a **duration**. Each decimal adds one part:
    `0<s>` → `1h`, `0.0<s>` → `1h 2m`, `0.00<s>` → `1h 2m 5s`.
  - `<B>`: bytes, `KB` `MB` `GB` `TB`, 1024 for each step (`0.0 <B>` →
    `1.2 MB`).
  - `<m>`: metres, `km`. `<ft>`: feet, `mi`.
- An unknown unit (`<sec>`), or a unit with no number pattern, is the calc's
  error.

### Changed

- **Breaking: `a` is plain text.** `0.0a` does not shorten numbers any more;
  use `0.0<k>`. `0a` now shows `23400a`, and `0am` shows `9am`. The demo, the
  scenes and the docs use `<k>`.
- **The pie's centre total** with no format uses `0.0<k>`: the value is cut,
  not rounded (1,999 → `1.9k`).

### Fixed

- **A date difference** (`closed_at - opened_at`) in an aggregate calc is
  seconds. Before, it was microseconds (an average of 1h 2m 5s showed as
  `3,725,000,000`).

## [0.40.1] - 2026-12-21

### Changed

- **A heat map's cell shows its share** of the cells drawn, as a pie's slice
  does (`57.7%`, one decimal). The tooltip shows the value and the share. If a
  value is below 0, or a tree column is on an axis, the cells do not add up:
  the cell shows the value, with no share.

## [0.40.0] - 2026-12-20

### Added

- **A heat map chart** (`type: heat`): a grid of `y` (rows) by `x` (columns),
  each cell coloured by a calc's value on one ramp of the theme's accent, from
  0 to the largest value, with a legend bar under the grid. See
  [Show two dimensions in a heat map](docs/use-cases.md#show-two-dimensions-in-a-heat-map).
  - A pair with no rows is an empty outline: no data is not 0.
  - A cell shows its value when it is wide enough; a hover shows the card the
    other charts show.
  - One `sort:` list orders both axes: an axis's column by name, the calc by
    total. With none, the rows go by total and the columns by name.
  - `limit` (100) is the most rows and the most columns; a note says what it
    left out. The grid scrolls, and the names stay in view.
  - A date on an axis buckets as the bar's does, with the bar's grain picker
    for a date on `x`.
  - A click on a cell filters both dimensions; on a name, that one.
  - The demo has one: revenue by channel over time.

## [0.39.1] - 2026-12-20

### Fixed

- **A table's 1000-row cap comes last.** A grouped table cut its groups to the
  first 1000 before its `sort:`, so a ranked table could miss its top groups.
  A raw table read its first 1000 rows before its filters and its sort, and
  the search looked in those 1000 only. Now the order is: filters, grouping,
  search, sort, the first 1000 rows, the page. A sorted or searched raw table
  reads every filtered row of its columns: about 50 ms for 2 million rows.

## [0.39.0] - 2026-12-20

### Added

- **A chart groups by a dictionary's level**: a table's
  `columns: [product.group_name]`, a pie's `column:`, a bar's `x:` or `y:`.
  Each row counts under its item's level; an id with no item, or an item with
  no value at the level, counts under Unknown. A click on a value filters the
  other charts on it. See
  [Group a chart by a dictionary level](docs/use-cases.md#group-a-chart-by-a-dictionary-level).
  - In the chart form, the column fields and the table's lists fold each
    column's levels under it, as the filter's column list does.

### Fixed

- **A column a chart groups by or shows that its dataset lacks is an error.**
  A table left it out without a word and showed one total; a pie and a bar
  gave Polars' own message. Now each says which column, and when the name
  looks like a level, that its column has no dictionary.
- **A filter on a level's Unknown** keeps the rows whose id has no item and
  those whose item has no value at the level. It kept none.

## [0.38.1] - 2026-12-20

### Fixed

- **A conditional calc keeps every group.** A calc with `filters` lost a
  group that had none of its rows: grouped by unit, a unit with no successful
  report showed an empty `successful` and an empty success rate, while the
  number widget showed 0%. Now every group of the rows given stays, its
  `count`, `dcount` and `sum` are 0, and a ratio over them is a number. A
  division by zero stays empty: it is undefined. A chart computes all its
  aggregates in one pass (`CalcSet.aggregate_many`), so the table, the number
  widget and the other charts agree.
- **A group with no value is one row.** With a calc made of two aggregates, a
  group whose key was null showed as one row for each aggregate.
- **`values: [true]` matches a yes / no column.** A YAML `true` was compared as
  `True` and matched nothing.

## [0.38.0] - 2026-12-19

### Breaking

- **A date in a filter has a time and an offset**: `'2026-06-01 00:00+02:00'`.
  A date alone (`2026-06-01`) in a `between` is an error, and its message
  gives the new form. Nothing rewrites a stored dashboard: change each one in
  code mode. A link with a bar's click from before opens with no filter there.
- **Both ends of a `between` are in**, also on dates: June is
  `['2026-06-01 00:00+00:00', '2026-06-30 23:59+00:00']`. Before, a date range
  was half-open.
- **One type for dates and times.** `str2dt()` always gives an instant in UTC:
  a date with no time is 00:00. A table shows a time to the minute, and 00:00
  as the date alone. Parquet built before holds a Date or a time with no zone:
  it is read as UTC, so no dataset needs a new build.
- **A date column takes `between` only.** An instant is equal to another only
  to the minute, so `in` and `not in` mean nothing on a date. The filter panel
  offers `between` alone there, and a YAML filter with `in` or `ni` on a date
  column makes that chart show an error. A click on a date — a pie's slice, a
  table's cell — filters the range of its minute.
- **A dataset keeps fixed dates.** A relative cell (`day-6d`) in a dataset's
  mapping fails the build: a dataset is built once, so the date would stop
  there. Relative cells are for a dashboard's inline data.
- **The zone of `str2dt()` goes in brackets** after the pattern, as RFC 9557
  writes a zone after a time: `str2dt(day, YYYY-MM-DD[Europe/Kyiv])`.

### Changed

- **A switch holds every tab.** Every tab's charts load with the page, and a
  click on a tab shows it at once, with CSS (a radio for each tab). The tabs
  work in `to_html()` too. Tabs that do not fit scroll sideways.
  `fireflyer/dashboard.js` is gone: a dashboard has no script.

### Added

- **Default filters**: a top-level `filters:` list. A link with no filters
  opens with them, on every chart with the column. See
  [Open with default filters](docs/use-cases.md#open-with-default-filters).
  - In a chart's panel a default has a pin. A viewer changes or removes it as
    any global filter.
  - Two icons at the right of the panel's line: **remove all filters**, and
    **back to the defaults**. With none left, the link keeps `f=-`, so a
    reload does not bring the defaults back.
  - In edit mode the global filters *are* the defaults: what you add, change
    or remove in a panel is written to `filters:`. Click **Save** to keep it.
- **Relative dates**: an anchor and steps, resolved on each render —
  `[day-6d, now]` (the last 7 days, today in), `[month-1m, month-1min]` (last
  month), `now-24h`. Anchors: `now`, `day`, `week`, `month`, `year`, `monday` …
  `sunday`. Units: `y`, `m`, `w`, `d`, `h`, `min`. They work in the defaults, a
  chart's and a calc's `filters:`, and a global filter. A link keeps them
  relative, and the filter panel and the date field show it as written
  (`day-6d – now`, a quick option's too), with the days it is now beside it,
  faint (in the panel, in the tooltip). A role's permissions
  take fixed dates only.
- **Time zones.** Every date shows in the viewer's zone: a bar's days, a
  table's times, "today" in a filter. The viewer's zone is the link's `z`,
  else the dashboard's top-level `zone:`, else the browser's.
  - `zone: Europe/Kyiv` is the business zone: every viewer sees its days. It
    is set in the YAML only.
  - `str2dt(day, YYYY-MM-DD[Europe/Kyiv])` says the zone of text with no
    offset. With no zone, the text is UTC.
  - A connection has a time zone, for a database that keeps local times. A
    query's dates and times with no zone get it in their `str2dt()`.
  - A filter can name its own `zone:`.
- **The date picker**, new: the start and the end as text (a date or a
  relative value), a zone — a dropdown with a search, **Auto** (the viewer's
  zone) first; a zone picked stays with the filter and its link — quick options (Today, Yesterday, Last 7 days, This
  month, Last month, This year), and two calendars — the left one sets the
  start, the right one the end — each with its own arrows and month and year
  selects. Today is marked. It stays open until you apply the range. In a
  chart's filter panel it opens inside the panel. A click on a date filter's row
  opens it at once.
- **Relative dates in inline data**: a cell `day-3d` is read by `str2dt()` on
  each render, so sample data stays recent. The demo uses it, opens with two
  default filters — one of them relative, from the 1st of last month — and
  shows the days of Kyiv (`zone: Europe/Kyiv`).
- `tzdata` is a dependency: a slim image has no time zones of its own.

## [0.37.0] - 2026-12-16

### Added

- **Switches: tabs inside the layout.** A mapping item of a layout list —
  tab name → layout list — shows one of its tabs in one place. A tab holds
  rows, headers, separators and other switches, at any depth. Only the open
  tab is read and drawn, and a click on a tab draws that switch alone. See
  [Switch between charts](docs/use-cases.md#switch-between-charts).
- **The open tabs are in the link**, after `#`, by name: `#Detail#Statuses`.
  The dashboard's own tab is there too, so a link opens the same tabs.
- **A tab is coloured** while a chart in it, not on the screen, filters the
  page with a click — a dashboard's tab and a switch's tab. The chart that a
  kept click came from has a thin accent line at its top.
- **Too many tabs:** when a switch's tabs do not fit, `<` and `>` scroll them
  and "…" opens a menu of all of them. This is the dashboard's one script,
  `fireflyer/dashboard.js`, inline in each dashboard. Charts have no script.
- **Editor:** **Switch** in the **+** menu between rows (the rows below become
  its first tab), a **+** at the end of a switch's tabs, and the tools of a tab:
  rename, move in its bar, delete. A chart moves in and out of a tab in move
  mode: a click on a tab opens it and the move stays. A tab that a move or a
  delete empties goes; a switch with one tab left goes, and its rows take its
  place.
- The demo dashboard has a switch on its Breakdowns tab. The assistant knows
  switches.

### Changed

- **A tab name twice in one mapping of `layout:` fails** — of the dashboard's
  tabs or of a switch. YAML kept the last one and dropped the rows of the
  first one with no word.

## [0.36.0] - 2026-12-16

### Changed

- **Two items of a dictionary can have the same name.** Only the `id` must be
  unique: the id is the item. For example, West and South can each have an
  office "Mykolaiv". The charts show two items "Mykolaiv", each with its own
  numbers, and a filter keeps only the one it picks. See
  [Show two items with one name](docs/use-cases.md#show-two-items-with-one-name).
- **The id is in a tooltip**: a muted `#8` after the name in the bar and pie
  tooltips, and the tooltip of a legend item, a table cell, a row of a tree
  and a value of a filter. The search of a table reads the name only.
- A chart reads a dictionary's item as its name and its id, with a separator
  between them that no id or name can hold. A dictionary whose `id` or `name`
  holds the character U+E000 or U+001F does not build.

### Added

- **The number of distinct values** of each column, after its examples on
  the page of a dataset. The build counts them on all the rows, and keeps
  them with the version. A list column counts the distinct items of all its
  lists. A reader through a role with filters sees the count of the rows of
  that role, which the same build counts. A version built before this
  release shows no count until it builds again.

### Fixed

- In a tree, a filter on one of two units with the same name started the
  table at both of them.

## [0.35.0] - 2026-12-02

### Added

- **Tree columns.** A column can hold, for each row, a list of a dictionary's
  ids from the row's own unit to the root: `lookup(to_list(unit_ids, ;), units)`.
  Or the dictionary keeps the list for each unit, and the row only the unit's
  id: `lookup(unit_id, units, path)`. Nobody sees the list itself. A filter
  keeps the rows whose list contains the units it picks, and its values are
  the units in the data. See
  [Show a tree of units](docs/use-cases.md#show-a-tree-of-units).
- **A table shows the tree.** It starts with **All** and the root under it. A
  **+** opens the units one level down, each with the measures of all the rows
  under it. The rows of a unit itself show as "(North)". Each open unit has
  its own pages. A click on a unit filters the other charts to it and the
  units under it, and the tree stays open as it was. What is open is in the
  URL, so a reload or a link opens the same tree.
- **Pie and bar on a tree column** show the root, or each unit that a filter
  picks. If one row is in two slices, the pie shows no percentage.
- **The `brainstorm` skill** (`fireflyer/BRAINSTORM_SKILL.md`): it asks the
  questions about a new feature, round by round, before any code.

### Changed

- **`lookup()` takes the column first**: `lookup(city_id, cities)`. A mapping
  or a calc with the old order, `lookup(cities, city_id)`, now fails, and its
  message gives the new order. Change each one by hand.
- A filter value `null` on a list column keeps a list that is empty, or that
  has an item with no value.

## [0.34.0] - 2026-11-29

### Changed

- **Charts have no code for dictionaries.** A chart reads a column of a
  dictionary's ids as the names, and an id that the dictionary doesn't have as
  no value. The dashboard keeps ids: it changes filters into names before a
  chart reads, and a clicked name into its id. A new chart type shows names
  with no more work.
- **Every chart shows the rows with no value as one item, Unknown**, in italic
  and muted, on any column. A click on it selects those rows. Before, it was a
  blank item that a click did not select, or `(no date)` on a time axis.
  A table row with an empty value is now clickable too, and an empty cell of
  a column reads Unknown.
- **Each name in a dictionary is there and unique**, as each `id` is. A chart
  shows an item by its name, so two items with one name were two items that
  look the same. A build, a new dataset and an inline dictionary refuse a
  repeated name or an item with no name.
  A chart reads a dictionary through the same check: if a dictionary that
  you have has a repeated name, its charts show the error. Change the names
  to show them again.

## [0.33.0] - 2026-11-29

### Added

- **Dictionaries.** A dataset with `type: dictionary` in its mapping gives each
  item an `id`, a `name` and other columns, its levels. Every column is text,
  and each `id` is there once. A dictionary has at most 100 000 rows; set
  `row_limit:` to change this. Its permissions are full or nothing.
- **The type of a dataset is an icon before its name**: a table for a regular
  dataset, a book for a dictionary. The datasets list shows it too. In edit
  mode, a click on the icon switches the type, and a field over the columns
  sets the row limit. The **New dataset** dialog has a **Type** switch, and
  it refuses a file that can't be a dictionary.
- **`lookup(<dictionary>, <column>)`** marks a column of another dataset as
  the ids of a dictionary. Write it in the dataset's mapping, or as a calc of
  a dashboard for inline data. Pie, bar and table charts show the names. The
  ids that the dictionary doesn't have show as one item, **Unknown**.
- **Filters on a dictionary's column** list the names and keep the ids. The
  value `null` selects Unknown. A dashboard's filter can also choose a level,
  for example `city.region`.
- A dictionary that a dataset uses can't be removed or made regular. If you
  rename a dictionary or one of its levels, the datasets and dashboards that
  use it change too.
- **Use cases**: make a dictionary, show names from a dictionary and filter on
  a dictionary level, each with a recording.

### Changed

- **A column name has only letters, digits and `_`**, and doesn't start with
  a digit. It has no dot and no space. An upload, a query result or an inline
  dataset with another name is refused, and the message names the column to
  rename. This applies also to the key of a column calc.
- **A filter value `null` matches a row with no value.**

## [0.32.2] - 2026-11-25

### Fixed

- **The AI assistant works with OpenAI reasoning models.** These models do
  not accept tools in the Chat Completions API, so the assistant could not
  change the dashboard. Now the assistant uses the Responses API. OpenAI keeps
  no copy of the conversation (`store: false`). To use a gateway such as Azure
  OpenAI or LiteLLM, set `OPENAI_BASE_URL`. The gateway must serve
  `/responses`.

## [0.32.1] - 2026-11-24

### Fixed

- **The portal starts behind a Kubernetes Service named `fireflyer`.**
  Kubernetes sets `FIREFLYER_PORT=tcp://<ip>:<port>` for that Service. The
  portal read this value as its port and stopped. Now it ignores a `tcp://`
  value and listens on `8000`. To set the port, use `FIREFLYER_LISTEN_PORT`.
  A number in `FIREFLYER_PORT` still works. If a port is not a number from 1
  to 65535, the portal does not start and names the variable.

## [0.32.0] - 2026-11-17

### Added

- **The AI assistant runs on Claude or on OpenAI.** `FIREFLYER_AI_PROVIDER`
  selects the provider: `anthropic` (the default) or `openai`. The key is in
  `ANTHROPIC_API_KEY` or `OPENAI_API_KEY`. `FIREFLYER_AI_MODEL` selects the
  model. OpenAI has no default model, so you must set it. If a setting is
  wrong, the app does not start and tells you which setting.

### Changed

- **The default Claude model is `claude-sonnet-5-5`.** It was
  `claude-sonnet-4-6`. To use another model, set `FIREFLYER_AI_MODEL`.

## [0.31.3] - 2026-11-16

### Fixed

- **The tests give the same result on every machine.** They use the timezone
  data of the `tzdata` package, not the files of the machine. On a machine with
  a wrong `UTC` file, three `str2dt()` tests failed: Python showed `+03:00`
  for UTC. The `test` extra installs `tzdata`. Without it, the tests stop and
  tell you to install it.

## [0.31.2] - 2026-11-16

### Fixed

- **A dataset upload whose change is possibly saved** answers 503 with that
  message, as every other request does. Before, it answered 502 "Storage
  error". The upload was not sent twice in either case.

## [0.31.1] - 2026-11-16

### Fixed

- **A change is never sent to the database twice.** If the connection broke
  during a change, the portal sent the change again on a new connection. But
  the database can commit a change and then lose the connection before its
  reply arrives, so the change could be done twice. Now only a read runs
  again. For a change, the portal answers 503 with the message that the change
  is possibly saved. Check it before you do it again. The next request opens a
  new connection.

## [0.31.0] - 2026-11-16

### Added

- **[Single sign-on](docs/use-cases.md#sign-in-with-single-sign-on)** through
  OpenID Connect, for Keycloak or any other provider. Set the four
  `FIREFLYER_OIDC_*` settings. The login page then shows **Single sign-on**.
  The portal uses the authorization code flow with PKCE, and checks the
  signature, issuer, audience, expiry and nonce of the ID token. A new person
  gets a user with no roles and a group of their own. Their name comes from
  their username at the provider: `ann.lee` stays `ann.lee`. The portal finds
  them again by the
  provider's id, so a new username at the provider is the same user.
  [How to connect a provider](docs/deployment.md#single-sign-on).
- **`--host-rules`** for `scripts/record.py`, and the `sso` scene.

### Changed

- **A user name can hold a dot between two parts**: `ann.lee`, with the group
  `_ann.lee`. A group name can hold one too. A dot is never at an end or next
  to another. Dataset names do not change.
- **Single sign-on is a module of its own**, `fireflyer/web/oidc.py`. The app
  adds its routes in one line. `CLAUDE.md` has a new rule, **Keep it simple**.
- **Users have a `subject` column**: the provider's id of a user from another
  system. It is added on the first start.
- **The `portal` extra installs PyJWT and httpx.** The `test` extra installs
  PyJWT.

## [0.30.0] - 2026-11-15

### Added

- **Health probes.** `/healthz` answers while the process runs. `/ready`
  answers 200 when the portal's database and its dataset storage answer within
  3 seconds, else 503. Both answer without a login. The answer does not tell
  why a check failed.
- **A deployment image.** `docker build .` makes the `portal` image: the
  portal and its drivers, no test tools, a user that is not root, and
  `python -m fireflyer.portal` as its command. Docker Compose builds the `dev`
  image.
- **[Deploy the portal](docs/deployment.md)**: the settings, the database, the
  storage, the probes and an example for Kubernetes.

### Changed

- **The portal is one process with no reloader.** Set `FIREFLYER_RELOAD=1` for
  development. Docker Compose sets it.
- **The portal does not start without `FIREFLYER_PASSWORD` and
  `FIREFLYER_SECRET`.** Their defaults are public. Docker Compose sets both.
- **The portal connects to its database again by itself.** Before, a database
  restart broke every request until the portal restarted.
- **S3 storage uses path-style addresses** for uploads too, as the reads
  always did. An `http://` endpoint is read over plain HTTP. An `https://`
  endpoint keeps its TLS checks.

### Removed

- **`cryptography` as a core dependency.** Only the portal's HTTPS certificate
  uses it, and the `portal` extra installs it. The `test` extra now names
  `httpx`, which the route tests use.

## [0.29.0] - 2026-11-15

### Changed

- **A connection's password is an environment variable.** A connection gives
  the name of the variable that holds its password (`password_env`), not the
  password. Fireflyer reads the value when the connection opens and keeps it
  nowhere. The dialog shows the allowed variables: `PGPASSWORD`, the portal's
  own, and the names in `FIREFLYER_CONNECTION_PASSWORDS`. A key beside the
  name shows the variable. The key is red when the variable is not set.
- **A URL holds no password.** A connection with a password in its URL is
  refused.
- **`internal` uses the portal's password.** It names `PGPASSWORD`. If
  `DATABASE_URL` has a password in it, that password is the portal's.

### Removed

- **Stored connection passwords.** On the first start, the `secret` column is
  removed. A connection to the portal's own database names `PGPASSWORD`. Give
  each other connection a variable.

### Security

- **`PGPASSWORD` leaves the environment at start-up**, and `PGPASSFILE` points
  to nothing. Before, libpq could send the portal's password to each Postgres
  server that a connection names without a password.

## [0.28.0] - 2026-11-13

### Added

- **Connections.** A dataset's data can come from a SQL query on a database.
  A new **Connections** tab (admins only; everyone where there is no login)
  lists the databases by name, with a SQLAlchemy URL and a password. The
  password is encrypted with `FIREFLYER_SECRET` and is never shown again. Edit
  a connection with fields or as YAML, and test it with the plug button: it
  shows a check, or a cross and the error of the database.
- **Datasets from a query.** The datasets list's **+** has a **CSV | SQL**
  switch: select SQL to make a dataset from a query. The query is in the
  dataset's YAML (`source:` names the connection), so compare and restore
  cover it. Edit mode shows the connection and the SQL in a box under the columns.
  The SQL is a code editor: line numbers, Tab indent and undo.
  **Refresh** (↻) runs it again into the next version. Fireflyer finds the
  column types from the result. The database checks the SQL: its error, with
  the line, is what you see.
- **Dataset history.** A dataset keeps only the upload in use (by default).
  When a new upload or refresh is in use, Fireflyer deletes the older uploads
  and their versions. To keep more, set `history:` in the dataset's YAML, or
  click the clock beside the ＋ in edit mode: the number of uploads to keep
  before the one in use.
- **`to_bool()`** reads text as yes / no (`true`, `yes`, `1` and `false`,
  `no`, `0`).
- **Usage analytics.** The portal makes a connection `internal` to its own
  database, five `usage_*` datasets on it and a **Fireflyer Usage** dashboard
  in `_admin`, once: active users, actions by day, the most opened dashboards,
  errors with their messages, dashboards nobody opens, datasets nobody reads
  and storage by group. The queries give usernames only.
- **Error messages in the activity log.** A failed action keeps why it failed
  (`detail.error`): the route's message, or the start of the answer.

### Changed

- In a dataset's edit mode, the ＋ that adds a column is in the header of
  the actions column, as on the list pages.
- SQLAlchemy and `cryptography` are now core dependencies.
- The list pages are wider (1200 px). The name column takes the free space
  and cuts a long description; the other columns stay on one line.

## [0.27.0] - 2026-11-12

### Added

- **File sizes.** The datasets list has a **Size** column: what a dataset
  keeps — every upload's original and the built Parquet — with the exact
  bytes in its tooltip. In a dataset's version history, each upload shows its
  file's size on its first version, and the version in use its built data's
  size — the only built data kept; any other version is rebuilt from its
  upload and mapping when restored. Sizes are recorded on upload and build;
  datasets from before are measured from their files once.

## [0.26.0] - 2026-11-09

### Added

- **List columns.** `to_list(<column>)` reads text that holds a list — a JSON
  array `["a", "b"]`, `[a, b]`, a Postgres array `{a,b}`, `('a', 'b')` or plain
  `a, b` — into a list of text; `to_list(<column>, <separator>)` splits on
  another (`to_list(tags, ;)`, `to_list(words, ' ')`); an empty cell is an
  empty list. Best in a dataset's
  column mapping, where it's built once and stored as a list column. A filter
  on one tests what it holds: `=` (in) keeps a row whose list contains any of
  the values, `≠` (not in) one whose list contains none, an empty one
  included — one vectorised pass,
  under a millisecond on 100k rows. The value picker lists the items, a table
  shows them joined (and its search finds one), and a list has its own type
  icon; it's never offered as a pie's column or a bar's axis. Tested for
  every op against every kind of row, and wherever a filter is set: a chart's
  own, a calc's, a viewer's global quick filter and a role's rows.
- Use cases: filtering has its own section, **Filters** — the four sources,
  then a section and a clip per kind of column: text, numbers, dates, yes / no
  and lists (`scripts/record.py filter-text`, `filter-number`, `filter-date`,
  `filter-yes-no`, `filter-list`). The cross-filter one lists what each click
  filters on. The demo orders gain a `gift` (yes / no) and `tags` column, read
  with `to_list(tags, ;)`.

### Fixed

- A raw table's own filter on a column the table doesn't show was ignored —
  the column was picked away before the filter ran. It now narrows the rows.
- Adding or changing a filter while scrolled down a dashboard threw the page to
  its bottom: scroll anchoring held the old dashboard in place while the new
  one replaced it. The dashboard opts out (`overflow-anchor: none`).
- On a short window a filter badge's column list ran past the bottom edge, its
  last columns out of reach. It opens inside the panel now, which flips above
  its badge when there's no room below.

## [0.25.0] - 2026-11-08

### Added

- **A live preview in the chart modal.** Editing or adding a chart shows it
  beside the form as the fields would draw it — at its size on the dashboard,
  redrawn a moment after any change (type, dataset, columns, calc, filters,
  title). The preview is live: its filter button, descriptions and
  tooltips work, and a table's paging and search, a legend's paging and a
  bar's time grain redraw the preview (crossfilters stay the dashboard's).
  Nothing is saved until Save; a form that wouldn't save says why in the
  preview. `POST /chart/config/preview`, `config_edit.edited_chart`.
- **A table's columns, measures and sort are lists to arrange** in the chart
  form, not comma-separated text: a row per entry, dragged to reorder, ✕ to
  remove, + to add from a searchable menu of the dataset's columns (its calcs,
  for measures; the table's own columns and measures, for sort), and an arrow
  to flip a sort key between ascending and descending. `ListParam`,
  `static/list-builder.js`; the YAML is unchanged.
- Use case "Edit a chart with UI", with its clip (`scripts/record.py edit-chart`).

## [0.24.0] - 2026-11-08

### Added

- **Groups** (portal mode): every dataset and dashboard lives in a group, and
  names are unique only inside one. Each user has their own, `_<name>` (the
  admin login's is `_admin`), made and removed with them; an admin adds,
  renames and removes **shared** groups on a new **Groups** tab. A chart reads
  `dataset: orders` from its dashboard's group and `dataset: sales:orders` from
  another. The topbar's **group picker** splits shared and personal groups (opening
  on the shared ones; on the list pages only — an opened dashboard or
  dataset, in local paths mode too, shows its group read-only), and
  every list gets a **Group** column.
- **Access is enforced.** A signed-in user reads their own group and, elsewhere,
  only what a role of theirs is granted — with that grant's row filters applied
  first on every read: charts, filter value lists, column types, the
  assistant's dataset list. A chart on data you can't read shows a lock. A list
  shows everything and greys, last, what isn't all shared with you; it still
  opens. Someone else's dashboard opens **view-only, without its YAML**; their
  dataset shows its columns and the example values your grant lets through.
  Only an admin can view as a role or a user.
- The chart form's dataset field has a **group pick** beside its search.
- Cloning into another group rewrites bare references to `group:name`, so the
  copy reads the same data.

### Changed

- **URLs carry the group**: `/d/<group>/<name>` and `/datasets/<group>/<name>`
  (and every route under them); `/` opens your own group. Old links aren't
  redirected. Local paths mode uses the path as the group in the URL; the
  `ff_path` cookie and `/path/<name>` are gone. Plain local mode's datasets are
  at `/datasets/local`.
- **Names**: group and dataset names are letters, digits, `_` and `-`; a user
  name is lowercase latin letters then letters or digits, and **never changes**
  (their group carries it). A dashboard name is free text — `/`, `\`, `~` and a
  leading dot are escaped in its URL. An SSO name the rule refuses can't sign
  in yet.
- Renames cascade across groups: a dataset's (and a build's column renames)
  reach every group's dashboards, as does a shared group's rename.
- A dataset can be removed while only other groups' dashboards read it (the
  confirm lists them; their charts lock); its own group's still guard it.
  Removing a user or a group removes everything in it.
- The activity log has a `group_name` column; `X-FF-Dashboard` is
  `<group>/<name>`.
- Everything from before groups moves into `_admin` on start-up — dashboards,
  history, the dataset catalog and files; a dataset whose name breaks the rule
  is renamed (dashboards follow). Users whose names break it stop the portal,
  listed, for an admin to fix.

### Fixed

- A dashboard named with an emoji couldn't be created or saved.
- Removing or renaming a dataset on a local disk left its empty folders behind.

## [0.23.0] - 2026-11-03

### Added

- **Activity log** (portal mode, on Postgres): every action is a row in the
  portal database's `activity` table — who (`actor`), what (`action`: `login`,
  `open`, `save`, `move`, `filter`, …), on what (`object_type`,
  `object_name`), the response's `status_code` (so refusals and failures are
  there: a bad login is 401, a non-admin 403, a guarded delete 409), the
  action's parameters (`detail`, JSON — filter values included; never a
  password or a dashboard's YAML), `ip` and `user_agent`. Logins, page opens,
  every render, filter, tab, editor gesture, save, assistant prompt, dataset,
  role and user change are logged; rows are kept a year
  (`FIREFLYER_ACTIVITY_DAYS`). No page shows it yet.

### Changed

- **No more UUIDs**: dashboards, roles and users are keyed by their **name**,
  which must be unique (and can't hold `/` or `\` or start with a dot — it's
  in the URL). Links and routes are `/d/<name>`, `/access/<name>/…`,
  `/users/<name>/…`. Saving a new `name:` renames a dashboard, history and all
  (the editor follows to the new address); renaming a role or user carries its
  holdings. A taken name is refused. Existing tables migrate on start; a
  repeated dashboard name becomes "Sales 2". `SqliteStore` and `PostgresStore`
  are one `SqlStore`.

- **Portal mode runs on Postgres only.** Without a `postgresql://`
  `DATABASE_URL` (or `portal.yaml`'s `database_url`) it stops before serving
  and says what to set; the local `portal.db` sqlite fallback is gone. sqlite
  stays for local mode's roles file and the tests.

### Fixed

- `portal.py` caught `DashboardError` without importing it.

## [0.22.0] - 2026-10-31

### Fixed

- The test suite under pytest 9.2: its `monkeypatch.setattr` now restores
  from the instance `__dict__`, which Starlette's `app.state` doesn't use, so
  the undo deleted state (`roles`, …) and every later test errored. Tests set
  `app.state` through a small `app_state` fixture (`tests/conftest.py`) instead.

### Changed

- Every list page (Dashboards, Datasets, Access, Users) puts its **+** at the
  head of the table's actions column instead of the topbar; an empty list keeps
  its header (and the +) over a "No … yet" row.

### Added

- **Users** (portal mode): a fourth list tab beside Dashboards, Datasets and
  Access — add, edit and remove users, each with a name, an optional first
  name, surname and email (shown under the name, as a role's description is),
  and the roles they hold. Kept in the roles database (`users` + `user_roles`, by role id, so a
  renamed role stays held; a removed one is dropped).
- The user dialog picks roles from a **multi-select dropdown with search**
  (chips for the picked ones; ↑ ↓ Enter, Backspace drops the last) — a shared
  control, `portal.multi_select` + `static/multi-select.js`/`.css`, for any
  other multi-pick.
- A user holds **at most one role per dataset**: the user dialog turns off a
  role that would read a dataset another ticked role reads, and the server
  refuses it — on a user's save, and on a dataset's permissions change (the
  access form or the mapping YAML) that would give a user two roles there.
- **Built-in admin** (portal mode): the `admin` role — every dataset in full,
  so no dataset's permissions name it — and the admin user (the login,
  `FIREFLYER_USER`) who holds it. Neither can be renamed, edited or removed:
  a padlock where their actions would be, and the accent colour on their rows,
  the admin chip and their entries in the view-as picker.
- `docs/use-cases.md` → "Add users and their roles", with its recording;
  `scripts/record.py` records a use case's clip (dev-only: Playwright + Pillow).
- **Passwords** (portal mode): an admin sets a user's password in the user
  dialog (never shown back; empty keeps it, the trash removes it) and the user
  signs in with it. Stored only as a salted scrypt hash, checked in constant
  time; setting or removing a password, or deleting the user, signs them out
  everywhere. Only admins (the login, or a user holding `admin`) manage users
  and roles.
- **Users from other systems** (SSO, LDAP, …): a user's `source` says who
  proves who they are. `app.sign_in` starts every session and provisions an
  outside identity as a user the first time (no roles, no password; profile
  refreshed after); an `Authenticator` can name its `source`, and routes under
  `/auth/` are left open for a provider's redirect and callback. External users
  show their provider, keep their name and have no password here.
- **HTTPS for portal mode**: `python -m fireflyer.portal` serves HTTPS by
  default — a self-signed certificate for localhost is made on first start
  (kept in `data/tls`), so local development works out of the box; a team sets
  its own certificate for its domain (`tls.cert` / `tls.key` in `portal.yaml`,
  or `FIREFLYER_TLS_CERT` / `_KEY`; then HSTS too), or turns it off behind a
  TLS proxy (`FIREFLYER_TLS=off`, forwarded headers trusted from
  `FIREFLYER_FORWARDED_ALLOW_IPS`). The session cookie is `Secure` over HTTPS.
  `cryptography` joins the `.[portal]` extra, and the `.[test]` one for its tests.
- **View as a user**: the editor's view-as picker has a roles | users switch at
  the head of its menu, one list at a time, and a search that narrows it
  (Enter picks the first match); picking one renders the dashboard through that user's roles
  (`?user=<name>` in the URL, as `?role=` for a role).

## [0.21.0] - 2026-10-27

### Added

- An empty dashboard shows one big **+** in the editor that adds its first
  chart (switching to edit mode when needed).
- A chart's **dataset** field is a search: the uploaded and inline datasets,
  each with its description, narrowed as you type; picking one fills the
  form's calcs and columns, adding or editing.
- `docs/use-cases.md`: one short use case per feature — creating a dashboard
  (UI, code and the AI assistant), arranging the layout (likewise), filtering
  (built-in, cross-filter, global, role), comparing versions; a dataset's
  upload, column edits (form and YAML), versions and permissions — then two
  end-to-end walkthroughs (prototyping on the AI's sample data; a CSV of your
  own turned into a dashboard by the AI), each with a recording in `media/`.

### Changed

- Adding a chart: once its dataset is typed, the form fills in that dataset's
  calcs and columns (a new pie's calc list was empty).
- The README, rewritten for a first visit: a one-line pitch over the
  upload-and-build recording, the quickstart next (the AI key optional, the
  Python install folded away), the three ways to build with the new
  recordings (`media/create-*.webp`; the old `.webm` clips are gone), a
  feature list linking the use cases, one YAML example instead of two, and
  the license stated.

### Fixed

- A new dashboard couldn't take its first chart or header from the editor
  ("no `charts:` section"): its `charts: {}` / `layout: []` weren't
  recognised.
- A number chart cut off a long figure (`$92,537.10` in a narrow card): its
  size now follows the figure's length.
- The AI assistant didn't know `to_number()`, so a sum over an uploaded
  (text) column failed; its prompt now teaches it.
- Waiting on the AI assistant froze the whole server — every other page and
  chart — until it answered; the request now waits off the event loop.
- The AI assistant charted a trend on a text `month` column, so the bars ran
  by size, not by time; its prompt now points it to a `str2dt()` date column.
- The AI assistant didn't know about tabs — asked for some, it made headers;
  its prompt now teaches the tab mapping, as the spec has it.
- The editor no longer drops comments on lines it keeps: a chart's form, the
  calcs manager, layout edits (moving, resizing, renaming a header or tab) and
  the title card's description all keep them. A comment after a section key
  (`layout:  # …`) no longer breaks layout edits.
- Editing a chart: a setting the YAML leaves out showed as off rather than
  its default — saving a pie's form switched its centre total off.
- Adding a chart: the title followed a type change only once typed; a mere
  default ("Table") now follows the type.
- The chart-type picker's chosen type: its icon sat high, against the name.
- A map of an uploaded dataset was empty: its `lat`/`lng` arrive as text, and
  the map now reads them as numbers.
- A pie in a short row was cut off at the bottom: the donut was a fixed 220px
  square under the title and legend; it now shrinks to fit the card.
- A pie's long centre total (`$20,549.80`) ran over the slices; it shrinks to
  fit the hole.
- A bar chart with many bars in a short row lost its tallest bars and the
  grain picker under the title; the plot now shrinks to fit the row.
- A number chart of a bare `count` showed 0: a chart that reads no column
  scanned a frame with no columns, and so no rows.

## [0.20.0] - 2026-10-25

### Added

- **Access tab.** A third segment beside Dashboards and Datasets lists roles —
  name, description (also each role's tooltip elsewhere), last change and the
  datasets granting it access — with add, edit and remove. Roles live in a `roles`
  table: in the portal database, or locally in a sqlite file
  (`<FIREFLYER_DATA>/fireflyer.db`) shared by every path.
- **Dataset permissions.** A dataset page's mode switch gains a fifth mode,
  permissions: a Role | Filters | Rows table of the roles that may read the
  dataset, Rows counting what each one sees (recounted as its filters change).
  A role's filters read as a chart's filter panel lists them (type, column,
  op, values; edit, remove), over the chart builder's own fields where a new
  one is built and ✓ adds it. No filters is **Full** — the fields' column
  picker's first entry, set apart from the columns. A role not listed has no
  access; the header's **+** gives one access — or makes a new role right
  there — and the trash takes it away. Kept in the
  dataset's **mapping YAML** under a `permissions:` key, by role name
  (`viewer: [filters…]`, `admin: full`) — so they're **versioned** with the
  columns: a change is the next minor, shown in code mode and compare, and
  restorable; a new upload carries them forward; the published version's are
  in force. Renaming or removing a role writes a new version of every dataset
  naming it. Permissions kept beside the versions earlier move into the
  mapping on first load.
- **View as a role.** In view mode the dashboard editor's topbar has a role
  picker (every role; picking the active one again stops). Picking one renders the dashboard as that
  role sees it: each chart narrowed by the role's filters — listed first in its
  filter panel, under a role icon — and a lock in place of a chart whose
  dataset the role can't read (or whose role filter names a column the data
  lacks). Inline data is the dashboard's own and never locked. The pick rides
  in the URL (`?role=`) and holds only in view mode.

### Changed

- The filter builder is one implementation for every page that builds
  filters: its styles moved from `editor.css` to a shared `filters.css`, and
  its behaviour (add / remove a row, pick a column, search values) from
  `editor.js` to a shared `filter-builder.js` — the chart modal, the calcs
  manager and a dataset's permissions all run it.
- A filter panel's source icons are one monochrome tone (no red / blue click
  icons, no dimmed lock); the tooltip still names the source.

### Fixed

- The Built-in source's tooltip was see-through — the lock's dimming faded the
  bubble inside it too.
- Gallery dialogs: fields touched each other and ran past the dialog's edge,
  and the name field drew the browser's focus ring.
- A dropdown's hidden entries still showed (a `display` rule overrode
  `hidden`).

## [0.19.0] - 2026-10-25

### Added

- **Service columns.** A dataset column can be marked `service: true` (a
  crossed-out eye in the edit form): it stays in the dataset — on its page,
  with its formula, type and values — but is left out of the data charts read
  and of the columns dashboards are offered, so no dashboard can use it.
- **Which dashboards use each column.** A dataset's page lists, per column,
  the dashboards whose charts read it (a Dashboards column; a raw table reads them all).
  Its columns filter by name (search), by type (an icon per type present)
  and by dashboard (any, not used, or one).
- **Charts declare the columns they read, and read only those.** Every chart
  parameter says what its value reads — nothing, a column, a list of columns, a
  calc (its formula's and filters' columns), calcs, filters — and a chart is
  handed only the columns its parameters declare, so using an undeclared one
  fails at once. A new chart gets this for free from its parameters; a test
  holds every chart to it.
- **What each dashboard reads is indexed on save** — `(dataset, column)` pairs
  in a `dashboard_uses` table in portal mode, a `uses.json` beside a path's data
  locally (re-indexed when a dashboard file changes on disk) — so the dataset
  and dashboard overviews are lookups rather than a parse of every dashboard.
- **The lists show what's tied to what.** The dashboards list has a Datasets
  column linking each dataset a dashboard reads (one that isn't uploaded shows
  dashed, unlinked); the datasets list a Dashboards column linking each
  dashboard reading it.
- **Tabs swap places.** Moving a tab lights slots in the tab bar between the
  other tabs; dropping there moves the tab with all its rows. The first tab
  can move too now. (Dropping on a between-row strip still moves just the
  tab's boundary.)
- **The assistant's conversation survives a reload.** It's kept in the
  browser per dashboard for seven days after its last message, then dropped;
  a ＋ beside the input starts a new one.
- **Versioned datasets.** A dataset is `name:major.minor`. Every upload is a
  new major, and its original file is kept; the minor counts changes to the
  column mapping — one counter that never resets, so an upload keeps it
  (1.3 → 2.3) unless the mapping it carries changed (new columns: 2.4), and a
  saved mapping is the next one. Only the latest computed Parquet is kept — the
  one charts read. The version chip beside the name opens the history, grouped
  by upload (a check marks the version in use); an upload other than the one
  in use can be deleted, with all its versions. Compare lists the mapping's
  revisions (`#3`), not every version.
- **Column mapping: each column a formula.** A dataset's columns switch
  between view, edit (a form: a name and a formula per column — rename, drop,
  add), code (the mapping as YAML) and compare (two versions side by side).
  Formulas use the calc grammar over the uploaded columns, so a column can be
  computed (`to_number(price) * to_number(qty)`). A column's type isn't picked:
  it's what its formula gives — text as uploaded, a number from the new
  `to_number()` (whole numbers stay integers), a date from `str2dt()` — and is
  shown in view mode with its first five values. A new upload carries the
  mapping forward.
- **Built in the background.** Saving a mapping or uploading a file returns at
  once; the new version is computed with Polars behind the scenes while charts
  keep reading the previous one. A value that won't read as its type fails the
  build — the message names the column, how many values and one of them — and
  the previous version stays in use.
- **Renamed columns follow into dashboards.** Renaming a column rewrites every
  dashboard using it — only where a column is named (`x`, `column`, `columns`,
  `sort`, filters, the dataset's calcs), never a title or a comment.

### Changed

- Compare mode (a dashboard's and a dataset's) has ↓ / ↑ to step both sides
  one version older or newer — v3 ⇄ v4 becomes v2 ⇄ v3 — each shown only when
  that step exists.
- The theme switch is in the topbar on every page — the gallery's too, which
  now follows it instead of only the OS — rather than inside the profile menu
  in portal mode. One choice carries across pages.
- Save is a floppy-disk icon (a check for a moment once saved), and a ✕
  before it discards — one quiet segmented group, like the mode switch's
  resting segments — on the dashboard editor and a dataset's page, shown only
  with unsaved changes; Discard puts the last save back, after asking.
- In the dashboard's code editor, the `calcs` chip lists every calc as
  `dataset / calc` and the `datasets` chip the inline datasets, like `charts`
  and `layout` list theirs; picking one jumps to it. A chart's `title` and a
  calc's `name` are the items' tooltips.
- **Uploads read every column as text** until the mapping gives it a type —
  no more guessing that turns `007` into `7`. Datasets from before versions
  become version 1.0 with their guessed types kept, so dashboards read them as
  before.
- A dataset's YAML — details, versions and mappings — lives in the portal's
  database in portal mode, and as `datasets/<name>/dataset.yaml` beside its
  files locally.
- The Datasets list shows each dataset's version.

### Fixed

- In a tabbed layout, dropping a chart (or adding a row, header or separator)
  below a tab's last row puts it at the end of that tab — it used to land at
  the top of the next one.
- A pie's centre total is shown in its calc's `format` (`0.00`), as its
  slices are; the compact form (`1.4k`) is only for calcs without one.

## [0.18.0] - 2026-10-16

### Added

- **Version history.** Every save of a dashboard is kept as a numbered
  version, with when (shown in your local time) and who saved it. A save that
  changes nothing adds no version. In the portal it lives in a
  `dashboard_versions` table; in local paths mode, beside the path's datasets
  (`<FIREFLYER_DATA>/<path>/history/`), never in your dashboards folder. A
  dashboard from before history gets its last state as version 1 on its next
  save.
- **Compare versions.** A compare mode, next to code in the mode switch, shows two YAMLs side
  by side, as a git client shows a diff: changed lines and words marked,
  unchanged stretches folded, a +added −removed count. Pick either side from
  any saved version or "Now" (unsaved edits included), swap them, and restore
  an older version into the editor as an ordinary unsaved edit. What's
  compared is in the address bar (`?compare=v3..v5`), so a link or a reload
  opens the same comparison — unless there are unsaved edits, which a link
  couldn't show.
- **Unsaved work survives closing the window.** Unsaved edits are kept in the
  browser and restored when the dashboard is opened again, with a note — and a
  pointer to compare versions if the saved dashboard has changed since.

- **Jump around the YAML.** A row of chips above the code editor, one per
  top-level key (`name`, `calcs`, `charts`, `layout`, …), takes you to its
  line; the chip of the section you're in is lit. `charts` opens a list of
  every chart, each with its type's icon, and `layout` — when it's split into
  tabs — a list of the tabs (from the ▾; the name itself still jumps to the
  key). A hop highlights the key's whole block.
- **Links to lines.** As on GitHub: click a line number to highlight it,
  shift-click for a range, and the address bar says so (`?line=12`,
  `?line=12-20`); outline hops do the same. A link with it opens the code
  editor on those lines. The highlight follows edits above it.

### Changed

- **The demo dashboard is a compact tour of every feature**, each shown once
  and explained in a line or two: built-in chart filters (`in`, `ni` and
  `between`, on dates and on numbers), a row span, tabs, headers and rules,
  every chart type and its options, every calc kind (overlay and `str2dt`
  columns, every aggregate, conditional aggregates, derived ratios), and a
  second inline dataset with its own calcs. Shorter than before (361 lines,
  from 447), with the same 120 orders.
- The dashboard's description shows under its name in the editor's top bar —
  one small line, cut with an ellipsis, whole on hover.
- Renaming and describing a dashboard or a dataset happen in a small card
  under its title (a name field over a description field) rather than by
  editing the title in place; the title — now with the description's first
  line under it — follows as you type, clicking away keeps the change, Esc
  undoes it. In the dashboard's view mode the card shows the description,
  read-only.
- The code editor's fold and problem gutters are narrower.
- Times read one way everywhere — `2026-10-16 14:52:07`, to the second, in your
  local time: the dashboards and datasets lists, a chart's "Last updated at",
  the compare view's versions, the restored-draft note. A dashboard exported
  as plain HTML, with no script to convert it, says it in UTC.

## [0.17.0] - 2026-10-16

### Added

- **A code editor for the YAML.** The `code` panel is now a real editor
  (CodeMirror 6, vendored — no npm, no build, works offline): syntax
  highlighting that follows the theme, line numbers, folding, bracket
  matching, multiple cursors and rectangular selection, search and replace
  (Cmd/Ctrl+F), go-to-line, toggle comment (Cmd/Ctrl+/), smart indentation
  where Tab indents with two spaces (YAML forbids tab characters), and Alt+Z
  to wrap long lines.
- **Live problems.** As you type, the dashboard is checked the way the
  renderer would: a YAML syntax error is underlined where it is (and says
  where an unclosed bracket opened), a dashboard error on the token it's about
  — in plain words (`'bogus' isn't a key a bar chart takes`) — with a gutter
  marker and a count in the status bar.
- **Completion that knows the dashboard**: top-level keys; each chart's keys
  for its `type:`; chart types; datasets; the chart's dataset's columns and
  calcs; `op` values; chart ids in the layout — in block and `{...}` style.
  Tab or Enter accepts.
- A status bar: line and column, cursors and selection, and ✓ Valid or the
  problem count (click it for the list).
- **The editor works offline.** CodeMirror and htmx are served from
  `static/vendor/` (fetched once by `scripts/vendor.py`) instead of a CDN, so
  the editor makes no outside requests — the map chart's tiles aside, which
  are online-only images. Should the editor ever fail to load, the plain text
  area is still there and works.

## [0.16.0] - 2026-10-16

### Added

- **Number ranges.** `between` (`↔`) works on number columns too: a *from* and
  a *to* field over a long two-handle slider spanning the column's values, as a
  shop filters on price — drag a handle or type a number. A dragged handle
  lands on a round step (1 for whole numbers) without cutting off the rows
  beneath it, and one left at an end keeps the column's exact min or max.

### Changed

- **`between` on numbers includes its upper bound** (`values: [10, 20]` matches
  20); dates stay half-open, so a month still ends where the next begins. A
  hand-written numeric `between` now also takes rows equal to its `high`.
- **Filter rows lead with where the filter comes from, as an icon** — a lock
  for one built into the chart, a globe for a global one, an arrow cursor for a
  click's selection (red when this chart selected it, blue when another did) —
  then the column's type icon and name. Hovering or clicking the icon names the
  source: the chart, by its type icon and title, or just *Built-in* / *Global*.
  The Source column is gone, which gives the values more room; they sit on one
  line, ending in an ellipsis when long (hover for all of them).
- **Operators read as symbols**: `=` for *in*, `≠` for *not in*, `↔` for
  *between* — in the filter rows and every op dropdown, the word as the
  symbol's title and accessible name. The YAML still says `in` / `ni` /
  `between`.
- **The filter table drops its column headings** (Column / Op / Values): a
  funnel icon leads the divider between the dataset and its filters, and each
  row says what it is by its icons.
- **The filter row's column field shows type icons in every browser.** It was
  a `<select>`, which can draw an icon in its options only in Chrome/Edge 135+
  — elsewhere the native menu showed bare names. It is now a small dropdown of
  buttons, each column led by its type icon, the same everywhere (the
  dashboard's panel, the chart builder, the calcs manager). Its "Column"
  placeholder is no longer listed as a choice.
- A managed dataset's date in the filter panel reads *Last updated at …*.

## [0.15.0] - 2026-10-13

### Added

- **Descriptions, on a dashboard, a chart and a dataset.** All optional:
  - **Dashboard** — top-level `description:` in the YAML, the *New dashboard*
    dialog, or the editor: clicking the name to rename it also opens a
    description box under it. In view mode the name isn't editable: a click
    opens the same box read-only, to read the description. The dashboards list
    shows it as an ⓘ.
  - **Chart** — `description:` on any chart, also in the chart builder. It opens
    the chart's filter panel (the badge), which is where a viewer goes to find
    out what they're looking at.
  - **Dataset** — a managed one's description (set on upload or *Edit*) and,
    new, an inline one's: the `datasets:` block takes a longer form,
    `name: {description: ..., csv: |...}`, beside the plain `name: |...`. It
    shows as an ⓘ in the datasets list and on the dataset's page, and under the
    dataset's name in every chart's filter panel.
- The assistant knows the new keys and writes descriptions where they add
  something the title doesn't.

### Changed

- **A dataset's page edits its name and description in place**, as the editor
  does a dashboard's: click the name to rename it, and a description box opens
  under it; leaving both saves them (renaming updates every dashboard that uses
  the dataset) and the page reloads at the new name. The toolbar's edit button
  is gone; the datasets list keeps its Edit dialog. The description shows as an
  ⓘ in the datasets list; on its page, in the box (no ⓘ there, nor a line of
  text under the name).

### Fixed

- A tooltip in a gallery table's last row was clipped at the table's edge.

## [0.14.1] - 2026-10-10

### Changed

- **The tab icon is redrawn for its size.** At 16px the logo's fine, graduated
  dots blurred into a smudge, so the favicon is now its own `favicon.svg`: the
  same three rising columns with fewer, larger dots, no background, and colours
  that follow the browser theme — gold with a glow on dark tabs, deeper amber on
  light ones. `logo.svg` is unchanged.
- **The social preview uses the bolder favicon design**, which stays legible at
  the small sizes link cards are shown at.

## [0.14.0] - 2026-10-09

### Added

- **A logo.** Three columns of glowing dots rising like fireflies
  (`fireflyer/web/static/logo.svg`), at the top of the README.
- **A favicon.** Every page — the editor, the dashboards / datasets gallery and
  the login page — uses the logo SVG as its tab icon. Just the one file: no PNG
  copies.
- **A GitHub social preview** (`.github/social-preview.png`, 1280×640) — set it
  under the repository's *Settings → Social preview*; GitHub doesn't read it
  from the repo.

## [0.13.0] - 2026-10-09

### Added

- **Global quick filters.** Every chart's filter panel ends in a **+** row —
  column, operator, values — that adds a filter applied across the whole
  dashboard (to every chart whose data has the column). It is viewer state, like
  a crossfilter: never written to the YAML. Listed as **Global** in the panel,
  with an edit (pencil) and a remove button.
- **Filter state in the URL.** All filters in play — clicks and global filters —
  ride in one compressed `?f=` parameter, so a reload or a shared link reopens
  the same view, and a YAML edit in the editor keeps them.
- **Remove any filter from the panel.** Every row but a declared one has a ✕;
  removing a click filter clears every click behind the row. The panel stays
  open through the change.
- **Value picker with search.** `in` / `not in` list the column's distinct values
  as checkboxes (sorted by the column's own type), with a search box once there
  are more than 10 — server-side, so high-cardinality columns are pickable too.
  Ticked values stay pinned whatever the search.
- **Date-range picker.** `between` on a date column is one field opening a
  two-month calendar: click the first and last day, or type Start / End. The last
  day is inclusive, and whole-day ranges read that way in the panel.
- **Chart and column type icons.** Each chart folder ships a required `icon.svg`
  (shown in the chart-type picker and as a filter's source); each column shows
  its type (number / text / date / boolean) in pickers and filter rows.

### Changed

- **Operators follow the column type**: `in` / `not in` everywhere, `between`
  only on dates. Op and values stay disabled until a column is picked, and the
  panel's **+** shows only once the row is complete.
- **One filter-panel template** (`filter_panel.html`) serves both render paths;
  only one panel is open at a time, and it stays on screen (anchor positioning).
- **The chart builder and calcs manager share the panel's filter fields** —
  same pickers, same parser.
- **The editor's CSS, JS and markup are files** (`web/editor.html`,
  `web/static/`), served from `/static` and read per request, so editing them
  needs no restart.

### Fixed

- A column calc sharing a raw column's name was listed twice in column pickers.

## [0.12.0] - 2026-08-25

### Changed

- **The editor is one mode switch instead of a row of toggles.** Six icon
  segments — **view / edit / code / chat / calcs / docs** — sit at the left of
  the topbar, before the dashboard name, with exactly one active, so the lit
  icon always says what the screen is showing. It replaces the Preview button
  and the three separate panel toggles.
- **The dashboard is full width by default.** The two-column split with its
  draggable divider is gone: `view` is where you land and the dashboard has the
  window to itself. `edit` keeps it full width and switches on the on-canvas
  affordances — drag-to-resize, chart toolbars, add buttons — so nothing covers
  what you are rearranging.
- **Panels open beside the dashboard, never over it** (`code`, `chat`, `calcs`,
  `docs`), because every one of them is used *while* looking at the dashboard.
  The split is **draggable and the width is remembered** across sessions in
  `localStorage` — how much room you want for YAML is a property of you, not of
  a dashboard you share. It clamps so neither pane can be dragged away.
- **Chrome removed**: panels have no close buttons (the switch is the only way
  in or out, with Esc as a shortcut) and no headers.
- **Every button in the calcs manager is an icon** — add, edit, delete, save,
  cancel, and the filter builder's add/remove, which the chart edit modal shares.
  Meaning moved to `title`/`aria-label`, per the project's icon-first style.
- The pencil icon lost its underline stroke, so the one in the mode switch, the
  calcs manager and the gallery all match the chart toolbars', which never had
  it. The assistant's speech bubble became a robot.

### Fixed

- **Leaving `code` mode left its column behind.** `setMode` removed the mode
  classes from a hand-written list that `code` was never added to, so the grid
  survived: the dashboard stayed pinned in a column beside an empty one. The
  list is derived from `MODES` now, and the split is keyed off a single
  `panel-open` class rather than per-mode rules, so neither can drift again.
- **The panels were nested inside the output pane**, where `grid-area` could not
  place them — the split silently did nothing and the YAML rendered below the
  dashboard. They are direct children of `.layout` now, asserted against the
  parsed DOM rather than the CSS, which cannot catch a structural mismatch.
- **A programmatic YAML change left the topbar stale.** `syncNameFromYaml` ran
  only from the textarea's `input` event, which setting `.value` never fires —
  so renaming a dashboard through chat kept the old name in the topbar. `run()`
  now refreshes it alongside Save state, which every rewrite path passes through.


## [0.11.0] - 2026-08-21

### Added

- **Inline datasets — CSV carried in the dashboard YAML itself.** An optional
  top-level `datasets:` block maps a name to CSV text (first line the header),
  and a chart references it exactly as it would an uploaded one:

  ```yaml
  datasets:
    order_data: |
      id,status,amount
      1,paid,42
  ```

  The point is prototyping without leaving the editor — invent a table, chart
  it, iterate — and a dashboard that carries its own data is a single file you
  can paste to someone. The assistant's prompt now tells it to write such a
  block when asked to mock up or demo something, so "make me some sample sales
  data and chart it" is one turn.

  Each block is converted to Parquet once and cached **by content checksum** in
  the temp dir: an unchanged block costs a `stat`, an edited one lands on a
  fresh path, and two dashboards with the same sample data share a file. The
  write is a rename, so concurrent renders can't read a half-written file. A
  name defined inline **shadows** a managed one — the block is part of the file
  being rendered, so reading someone else's stored data would be a surprise —
  and anything not defined inline falls through to the store as before.
  `Dashboard.dataset_names()` excludes inline names, so a chart reading inline
  data doesn't hold a stored dataset against deletion in the portal's guard.
  Managed datasets are unchanged and remain the home for real or large data.

  The block holds **CSV and nothing else** — a path or a header-only line is
  rejected with a message saying so, because either would otherwise parse as a
  valid one-column, zero-row table and fail much later complaining about a
  column the chart names.

### Changed

- **The starter dashboard is a file, not a string.** It lived as a 440-line
  literal in `app.py`; it now sits in `demo/dashboards/orders-overview.yaml` and
  is read at import, taking ~440 lines out of that module. docker-compose maps
  the folder in as the `demo` path (`./demo:/paths/demo`), so what you open in
  the browser **is** the file in git — nothing is copied or seeded, and
  `_seed_demo_path` is gone. Editing the demo in the UI edits that file;
  `git checkout demo/` undoes it. The path is hardcoded and the file is required
  — missing it is a broken checkout, so the import fails and says so rather than
  quietly serving a blank dashboard.

- **The starter dashboard carries its own data**, so a fresh checkout renders
  with nothing uploaded and nothing seeded. `files/orders.parquet` is gone (a
  derived binary in git), and the `orders` dataset is no longer seeded at
  startup in either local or paths mode. **`files/` is gone entirely** — the
  sample data now lives in the dashboard that uses it, so a CSV on disk, a
  generator to produce it, the Dockerfile `COPY` and the compose bind-mounts
  were all machinery around a file nothing read any more.
- **The route tests carry their own data too.** They had leaned on that seeded
  dataset — which meant they were passing off a leftover file on the
  developer's disk and would have failed on a clean checkout. The suite now
  runs with no dataset store present at all.


## [0.10.0] - 2026-08-21

### Changed

- **BREAKING — `measures:` is now `calcs:` and `dashboard:` is now `layout:`.**
  The two top-level YAML keys are renamed, and a chart's `measure:` key is now
  `calc:`. The old names are **not** accepted — an existing dashboard must be
  updated (rename the two block keys and every chart's `measure:`). The rename
  goes all the way through the code too: `fireflyer/measures.py` →
  `calcs.py`, `measures_edit.py` → `calcs_edit.py`, `MeasureSet` → `CalcSet`,
  `MeasureError` → `CalcError`, `MeasureParam` → `CalcParam`. The editor's
  measures manager is now the **calcs** manager (`/calcs/*` routes,
  `.ff-calcs-*` classes). Bundled sample dashboards and the seeded `demo` path
  were migrated.
- **The bar legend pages instead of scrolling** — `◀ n/m ▶`, the same control
  the pie legend uses. Neither legend scrolls now; a scrollbar under a legend
  read as chart furniture rather than a control.
- **Fixed: a segment click lit every bucket of that series.** The chart marked
  a segment active by comparing the series *value*, so a two-dimensional
  selection highlighted the whole row of it. Segments now match on the whole
  token, so exactly the clicked (x, y) cell lights; the legend still marks the
  series, which is what a legend row means.
- **Sideways bars align left in their cell** rather than being centred by
  letterboxing (upright bars stay centred — pinning those left only moves the
  gap to the right), and the sideways layout's label gutter is now measured from the
  labels instead of fixed — an ISO date reserved room for a name twice its
  length, leaving a block of empty chart before the bars started. Together those
  cut the dead space on the left roughly in half for date labels.
- **Horizontal bars align left.** A handful of bars now start at the axis at a
  fixed slot pitch rather than being spread across the whole plot, with leftover
  width on the right and the baseline stopping where the bars do — matching the
  sideways layout, which already packs from the top. Two bars used to sit
  marooned at the third-points of an otherwise empty plot.
- **Fixed: bar tooltips could appear beside the wrong bar.** They anchored to
  their SVG `<rect>`, which isn't a reliable CSS anchor — and when an anchor
  doesn't resolve, a `position: fixed` card with `inset: auto` falls back to its
  *static* position, landing wherever it sat in the tooltip list. Each card now
  carries its own placement as a share of the viewBox and positions itself
  absolutely, clamped so it can't leave the canvas — and anchors to a zero-size
  marker element carried inside the SVG rather than to the shape, so it still
  escapes the chart card instead of truncating — and being in the drawing's own
  coordinate space, letterboxing can't shift it off its segment. The card is
  opaque and sized to its text, rather than translucent with a minimum width. (The pie was never affected:
  its canvas is a fixed 220×220 with a 1:1 viewBox, so its inline px placement is
  correct with or without the anchor.)
- **The number KPI's tooltip uses the shared card layout.** Its exact value now
  sits at the right of the name row, as in the bar and pie, instead of on a line
  of its own under a rule — which left the row's right-hand side empty and read
  as a different kind of card.
- **Fixed: tooltips could hang off the side of the screen.** Every tooltip is
  centred on the item it describes, so one in the first or last column
  overflowed sideways — and the only `@position-try` fallback flipped it
  *vertically*, which never notices horizontal overflow. All three charts now
  carry fallbacks on both axes (near-edge alignment, tried before the vertical
  flip, plus the combinations). The `!important` on the pie's and bar's anchor
  rules is gone too: it can stop a `@position-try` block applying, and source
  order in the `@supports` block already wins.
- **Fixed: the pie's tooltips didn't show the exact value.** The slice card
  showed the *formatted* figure, so an abbreviated chart had no way to reveal
  what it stood for, and the centre total's plain-title fallback disagreed with
  its own rich card. Every chart tooltip now shows the same thing — the
  unrounded, thousands-separated value — and a test pins the four of them
  together.
- **Exact values are thousands-separated.** The unrounded figure in a tooltip
  (`exact_value`, shared by the bar, pie and number KPI) now groups its digits —
  `1,234,567` rather than `1234567`. It's shown precisely because someone is
  reading the digits. Precision is unchanged: whole numbers stay integers and
  floats keep every digit (`1,234.5678`). The helper was named `raw_value` while
  its contract was "no formatting at all"; grouping made that name wrong.
- **The bar's segment tooltip is now a proper card**: the bucket as a header,
  the series and its unrounded value, and the calc's description. It's anchored
  to its own segment — hanging off the top edge, where the eye already is —
  rather than centred over the canvas, and escapes the chart card via CSS anchor
  positioning instead of being clipped.
- **New bar chart `top`** — keep only the N biggest bars (0 = all). Selection
  is by calc value, not position, so a date axis keeps its N busiest buckets and
  still draws them oldest-first. Dropped rows leave the frame, so the value
  scale and the legend describe what's drawn.
- **New bar chart `direction`** — `horizontal` (the default, unchanged:
  categories left-to-right, bars growing up) or `vertical` (categories
  top-to-bottom, bars growing rightward from a left-hand axis, labels flat in a
  gutter rather than tilted). Sideways bands are a fixed height, so the canvas
  grows downward and scrolls instead of squeezing.
- **A bar chart's `y` is now optional.** Omit it for plain one-bar-per-category
  bars: a single series, no stacking, no legend, and a click filters the one
  dimension there is. The stacked path is unchanged. The editor's column
  dropdown gained a blank choice, without which a `y` could be set but never
  cleared.
- **Fixed: an emitting chart's badge counted differently.** A red badge showed
  only what that chart emits and a blue one only what narrows it, so the same
  dashboard state read as different numbers across the row. A chart is exempt
  from its own crossfilter, so its applied list is short by exactly what it
  emits — the badge now shows the sum (the two lists are disjoint), and an
  emitter that's also downstream lists both groups in its tooltip.
- **Fixed: another chart's badge drew over an open filter tooltip.** The tooltip
  sits inside its badge's stacking context, so its own `z-index` could only
  order it against that badge's siblings; against a *different* cell's badge at
  the same level, later-in-DOM won. The badge is now lifted while its tooltip is
  open, which takes the tooltip with it.
- **A `between` filter reads as `low–high` in the indicator**, with a midnight
  time trimmed off each bound — a bucket edge is midnight by construction, so
  `2026-02-01 00:00:00+00:00` said nothing the date didn't and two of them
  overflowed the tooltip. Display only; the stored bounds still round-trip
  exactly in the crossfilter token, and a non-UTC midnight is left alone since
  it isn't the same instant as the bare date.
- **Fixed: a `between` filter rendered as "not in" and truncated.** The filter
  indicator assumed every op was `in` or its negation, so a range was labelled
  as its own opposite; and a single nowrap line cut off the end of the range —
  the half that says where it stops. It now reads `from <low> to <high>` and
  wraps.
- **Fixed: a filter on a column calc was reported as not applied.** The
  indicator resolved column names against the bare Parquet schema, which has no
  column calcs, so a `date()`-derived filter showed as inactive even though the
  chart really was filtered by it — the indicator contradicted the data.
- **A bar segment click filters both dimensions.** A segment is an (x, y) cell,
  so clicking one now crossfilters the bucket *and* the series. Both ride in a
  single token and toggle as a unit — clicking again clears both halves, never
  one. Legend rows still filter the series alone, since that's what a row means.
- **New `between` filter op** (owner-approved addition to the in/not-in model).
  Half-open, `low <= v < high`, exactly two values. It exists because a bucketed
  axis is a *range*: a bar labelled `2026-06` covers all of June, which no list
  of exact values can express — an exact filter would have matched only the 1st.
  Half-open is what makes adjacent buckets tile without double-counting. It's
  available in YAML `filters:` and the editor's filter builder too. Bounds
  compare numerically when both parse as numbers, textually otherwise (ISO dates
  sort chronologically as text; `"10" < "9"` does not).
- **The bar legend crossfilters.** Clicking a legend row toggles that series
  exactly as clicking one of its bar segments does — matching the pie, whose
  legend has worked this way since 0.9.1.
- **Legends show a colour and a label only.** The per-entry values are gone from
  both the pie and bar legends — they're already on the slices/bars and in the
  hover tooltips, and the shorter rows fit more entries per legend page.
- **The pie legend moved above the donut and pages** — `◀ n/m ▶`, like Superset
  — instead of being a column beside it that made the whole chart scroll. The
  donut still shows every slice, so paging hides legend rows and never data. The
  pager posts to `/dashboard/cell`, so only that chart re-renders; the page is
  ephemeral and resets on a full re-render. Page size is fixed, since how many
  entries actually fit depends on label lengths and pixel width, neither
  knowable server-side. The bar legend is capped and scrolls, so many series
  can't eat the plot's height.
- **The bar legend places itself.** It now sits in a horizontal row above the
  plot by default, moving to a right-hand column only in an extremely wide,
  short cell. The drawing is `min(width, aspect × height)` across, so a
  right-hand legend costs ~150px of width against ~26px of height for one above
  — and width is what a bar chart is short of, so above wins in every cell that
  isn't past roughly 3:1 (a typical dashboard cell is ~2:1). Decided by a
  container query, since the cell's size isn't knowable server-side. No setting.
- **Grain and window changes re-render only their own chart.** They change
  nothing for the other charts on the dashboard, so they post to
  `/dashboard/cell` and swap that cell alone instead of replacing the whole
  dashboard and re-fetching every cell. The page-level grain state rides back as
  an htmx out-of-band swap, since a cell response doesn't otherwise touch it.
  Crossfilter still goes wide — it really does change every chart's data.
- **A long bar axis is windowed, with a draggable scale to move it.** Past 30
  buckets the chart renders only that many — the most recent by default — and a
  scale underneath moves the window: the whole range as 40 hoverable segments
  with the current window lit, plus ‹ / › to step one window. Each segment names
  the dates it would show in a tooltip, so moving across the scale reads the
  timeline out as you go, and clicking jumps there. **No JavaScript** — a
  drag-slider would need it to label the live position, which chart output
  forbids. The SVG, the DOM and the label count stay bounded however long the
  range is. Windowing needs an
  endpoint to post to, so it applies inside a dashboard only; standalone the
  whole axis is drawn and scrolls as before.
- **Fixed: a bar chart resized when you switched grain.** The viewBox grew one
  slot per bar, so every grain drew at a different aspect — a 60-bar window
  became a 9:1 letterbox unreadable at any size, while a two-bar year view was
  tall enough to overflow its cell and push out a vertical scrollbar. Any view
  shown whole now uses one fixed plot width, so the viewBox is identical at two
  bars and at thirty, and the SVG is absolutely positioned to fill its cell
  (which is what makes `height: 100%` resolve instead of falling back to the
  intrinsic aspect). Bar width is capped too, so a two-bar view spreads out
  rather than rendering two billboards.
- **Timeline lens + ruler on a long bar axis.** The scroll canvas's horizontal
  scrollbar is styled into a grabbable lens — drag to scroll, click the track to
  jump — because the platform default is invisible until you already scroll,
  which made a long axis look broken rather than scrollable. Beneath it, an axis
  longer than the automatic grain's target gets a ruler of five evenly spaced
  marks naming the whole range. *(The ruler and the position readout were
  dropped again in favour of the scale's own per-segment tooltips.)*
- **Fixed: a bar chart with many categories rendered nothing.** The plot width
  was capped while the gap between bars was not, so past ~200 bars the gaps
  alone exceeded the whole plot and every bar came out *negative* wide. Each bar
  now owns a slot and the gap is a share of it, so widths stay positive at any
  scale; the ceiling rose to about 400 bars at full width, so a manually picked
  fine grain scrolls properly instead of being squeezed into the cell.
- **Bar chart data prep moved into Polars.** Labelling, zero-dropping, ordering
  and totals are vectorized frame operations rather than a Python loop over
  every (x, y) pair — about 5× faster on a 2000-bucket axis. Only the final SVG
  geometry still walks rows.
- **Zero values are no longer drawn** on a bar chart. A zero gets no segment,
  no legend row and no slot on the axis, so an all-zero group stops eating axis
  width for an invisible bar labelled `0`.
- **A bar chart with a temporal `x` is ordered chronologically** instead of by
  stack total — a date axis reads as a timeline, not a ranking. Non-temporal
  axes are unchanged (still largest bar first).
- **A temporal bar axis picks its own time grain.** No setting and no YAML key:
  the chart counts how many buckets each candidate grain (day → week → month →
  quarter → year) would produce and takes the finest that fits the readable bar
  cap, so a year of daily rows draws ~12 month bars instead of 365 hairlines. It
  counts real buckets rather than estimating from the calendar span, so three
  rows spread over two years stay on `day`. Day is the floor — sub-daily
  timestamps land in their day's bucket — and year the ceiling, so a long enough
  range overflows and scrolls as before. Bucketing happens **before** the calc
  aggregates, so a month's bar is the calc over that month's rows rather than a
  roll-up of daily results (which would break `avg`/`dcount`). Labels follow the
  grain: `2026-06`, `2026 Q2`, `2026`.
- **Section headers sit just off the edge** (`--ff-header-indent`, 4px) instead
  of flush against it. A test keeps the value between the two things that looked
  wrong — zero, which read as touching, and the card's own text inset, which read
  as detached from the cards below.
- **Chart tooltips are opaque and sized to their text** across pie, bar and
  number — translucency let the chart show through, so one card read as several
  different shades, and a `min-width` padded a two-word row into a panel. The
  dashboard's filter-indicator tooltip is separate chrome and is unchanged.

### Added

- **In-chart grain picker.** Inside a dashboard a temporal bar axis carries a
  segmented control **directly beneath the plot**, on the axis it governs — `A`
  (auto) then `Y Q M W D`, coarsest to finest — that re-renders the chart at the
  chosen grain. It sits outside the scroll container, so it stays put when a
  long axis scrolls. The choice is per **viewer**, not per dashboard: it rides the page's hidden inputs beside the
  crossfilter tokens, so it survives crossfilter clicks and tab switches but is
  never written to the YAML, and `A` restores the automatic pick. Standalone
  charts have no endpoint to post to, so they get no picker — the same rule
  crossfilter follows.
- **Calculated columns.** A third kind of calc: a row-level formula that
  produces a **dimension**, not a value. It's materialized onto the scan, so its
  key works anywhere a column name does — a chart's `x`, `y` or `column`, a
  filter, or another calc's formula — and it shows up in the editor's column
  dropdowns (values still come from the calc dropdown). Column calcs apply in
  declaration order, so a later one can build on an earlier one. Pointing a
  chart's `calc:` at one is rejected at parse time.

  **Nothing in the YAML names the kind.** `agg` still means aggregate, and a
  bare `formula` is sorted into derived vs column by what it references:
  sibling calcs make it a derived value, dataset columns (or a `str2dt()` call, or
  another column calc) make it a calculated column. One consequence: a typo'd
  calc reference is now indistinguishable from a column name, so it surfaces at
  read time instead of parse time.
- **`str2dt(<column>, <pattern>)` in calc formulas** — the expression grammar's
  one function. It turns a text (or integer) column into a real Date/Datetime,
  which is what lets a `YYYYMMDD` string column go on an axis:

  ```yaml
  calcs:
    orders:
      order_day: {formula: 'str2dt(order_date, YYYYMMDD)'}
  charts:
    by_day: {type: bar, dataset: orders, x: order_day, y: status, calc: revenue}
  ```

  Patterns are written the way people write dates — `YYYY`, `YY`, `MM` (month),
  `DD`, `HH`, `mm` (minute), `ss`, `Z` (UTC offset) — with everything else a
  literal separator (`YYYY-MM-DD HH:mm:ss`, `DD/MM/YYYY`,
  `YYYY-MM-DDTHH:mm:ssZ`). A pattern with a time part — `Z` counts — yields a
  Datetime, otherwise a Date. Rows that don't match the pattern become null
  rather than failing the render.

  `Z` handles offset timestamps like `2024-06-26 17:14:03+03:00`, with or
  without the colon (`+0300`), and a bare `Z` (Zulu); the result is
  **normalized to UTC**, so that value buckets and labels as `14:14:03`. `ss`
  accepts optional fractional seconds, so `17:14:03` and `17:14:03.123456` need
  the same pattern — the alternative silently nulls every row over an export
  detail nobody knows they have.
- **Unparsed dates get a named bucket.** Rows whose timestamp doesn't match the
  pattern collect into one `(no date)` bar at the end of a temporal axis instead
  of a blank one, so a partial-parse problem is visible rather than looking like
  a rendering glitch.
- **Table: `columns`, `measures` and `sort`.** The table can now aggregate.
  `measures` is a list of calc keys, each rendered as one column; when it's set,
  `columns` become the **grouping keys** (and with no `columns` you get a single
  grand-total row). With no `measures` nothing changes — raw rows, with `columns`
  picking which to show. `sort` is a list of keys, most significant first, each
  optionally prefixed `-` for descending or `+`/bare for ascending
  (`sort: ['-revenue', '+status']`); it can name a grouping column or a measure.
  A measure column is headed by the calc's `name` and formatted with its
  `format` token, and aggregation goes through the shared calc engine, so
  per-calc filters and derived ratios behave exactly as they do on the other
  charts. An unknown measure key fails at parse time like a bad `calc:` does; a
  column calc is rejected as a measure, being a dimension.
  The **1000-row cap now means different things per mode**: raw, it caps the rows
  *read*; grouped, it caps the **groups returned**, because totalling the first
  1000 rows of a larger file would report a wrong number.
- **The bundled `orders` sample is regenerated** (`files/make_orders.py`, fixed
  seed, 120 rows) with the shape the guide needs: 10 weeks of dates in one year
  so the bar's grain picker has D/W/M to switch between, **8 channels** so a
  legend actually pages, a **nullable `segment`** so null grouping is visible in
  the demo rather than a surprise later, and `qty` + `unit_price` beside
  `amount` so a calc can show a row-level formula (`unit_price * qty`) that
  agrees with the stored column. The generator is checked in so the sample is
  reproducible rather than a mystery binary.
- **The starter dashboard is now a commented quick guide.** "Orders overview"
  was a plain example; it's rewritten as a worked tour with ~75 lines of
  comments explaining each key as you scroll — what a calc's three kinds are and
  why you never write the kind down, what `columns` vs `measures` does to a
  table, what `top`/`direction` do to a bar, and how `layout` rows, widths,
  headers, separators and tabs fit together. Three tabs (Overview / Tables /
  More charts) so each feature has somewhere to be shown rather than crammed
  into one screen. Two tests guard it: every chart in it must render, and the
  comments must still be there.
- **A column calc can relabel a column it overlays.** Give one a `name` and
  `description` and every viewer-facing use picks them up — the table's column
  header, its header tooltip, and the filter indicator — while `columns:`,
  filters, crossfilter tokens and other formulas keep using the key. Nothing is
  renamed; the label just overlays it. This needed a rule change: a
  **self-reference in a formula now means the dataset column**, since a calc
  cannot reference itself. Without it `status: {formula: status}` was classified
  as a derived calc referencing a derived calc and rejected outright, so the
  obvious way to write an overlay didn't parse. `CalcSet.column_label` /
  `describe_column` are the shared lookup and pass a plain column through
  unchanged.
- **Table: clicking a row crossfilters the dashboard.** The row emits one token
  naming every dimension in it, toggling as a unit — grouped, the `columns:` it
  groups by; raw, every column shown, so a click drills to that record. Measures
  are never filter terms. The emitting table stays unfiltered with the selected
  row tinted and the rest dimmed, matching the pie and bar. Token values use
  Polars' string cast, the same one `filters.predicates` compares against — with
  Python's `str()` a temporal dimension would build a token that matches no rows.
- **Table: hover tooltips on measure cells.** The same card the other charts
  show for an item — the row's dimension values as the header, then the calc's
  name with its **exact** value (unrounded, thousands-separated), then the
  description. A measure cell is formatted by the calc's `format` token, so
  `1.9m $` on screen against `1,943,458` in the card is exactly the case that
  rule exists for. A grand-total row (no grouping columns) drops the header.
  Dimension and raw-row cells get none: their text is already the full value, and
  a card per cell across a thousand rows is real page weight.
- **Table: narrower columns.** Header labels were `nowrap`, so a long calc name
  reserved a whole line of column width — headers, not data, were what made
  columns wide. A label now wraps to at most two lines within `--ff-header-max`
  (16ch) and ellipses past that, with the tooltip carrying the full name. A
  header long enough to be cut gets that card even with no description, so the
  name is always recoverable.
- **Table: column header tooltips.** A header whose column resolves to a calc
  with a `description` shows a hover card — the header, then the description.
  Covers a **measure** column (headed by the calc's `name`) and a **column calc**
  shown as a dimension; a plain dataset column has none and gets no card.
  Described headers get a dotted underline and a `help` cursor, since a column
  heading doesn't otherwise invite a hover. CSS-only, and the header cell is
  itself the anchor — a real CSS box, so no marker element is needed, unlike the
  SVG charts. Via anchor positioning it escapes the scrolling table body and the
  dashboard cell, flipping on either axis to stay on-screen. A table with no
  described columns emits byte-identical markup to before.
- `ListParam` (`params.py`) — comma-separated list widget backing the three new
  keys in the edit modal. A text field rather than a multi-select: all three are
  order-sensitive and `sort` carries `+`/`-` prefixes.

### Fixed

- **A chart that cannot render now shows an error card instead of spinning
  forever.** Cells arrive by htmx, which only swaps a 2xx response, so any
  exception below `render_cell` left the placeholder spinner turning with the
  reason visible only in the server log. A failed chart becomes a card naming
  the chart and the problem — Polars' resolved query plan is trimmed off, since
  it is pages long and says nothing a reader can act on. The cell wrapper
  survives so the grid doesn't collapse, and the other cells are unaffected.
  The usual trigger is a dashboard that has outrun its data: a calc naming a
  column the dataset no longer has.
- **A grouped table split a null grouping key across one row per measure.** The
  measures are joined on the grouping columns, and a join follows SQL — null
  never equals null — so the null group failed to match itself and its values
  landed on a diagonal, one per row. The join now treats nulls as equal
  (`nulls_equal`), matching what `group_by` already does. Relatedly, a row with
  any null dimension is no longer clickable: dropping the null part from its
  crossfilter token would have selected a superset of the row.
- **A header's or separator's move/edit/delete badge ignored every click.** The
  badge reuses `.fireflyer-chart-tools`, which parks itself `pointer-events:
  none` while hidden (opacity:0 alone does not stop clicks, so an invisible
  toolbar would otherwise eat hovers meant for the resize handle under it). The
  cell's reveal rule hands pointer events back; the header/separator one never
  did, so the badge appeared on hover and then did nothing. A test now asserts
  every reveal rule restores them — it fails against the old CSS.
- **A table inside a dashboard lost its calcs when searched or paged.** Its
  controls called `/chart/table`, which rebuilds the chart from URL params and
  has no access to the dashboard's `calcs:` block — so the rebuilt table dropped
  its column calcs (a pre-existing bug: a column-calc column vanished on page 2)
  and would have dropped `measures` entirely. Embedded tables now post to
  `/dashboard/cell`, the same cell-scoped endpoint the bar's grain buttons use;
  standalone tables still use `/chart/table`. Covered by route-level tests.

- **Pie tooltips opened in the corner of the page.** The per-slice point was
  emitted as an inline `left`/`top`, which outranks any stylesheet rule: the
  anchored block's `inset: auto` lost while its `position: fixed` still applied,
  so canvas coordinates resolved against the **viewport**. The placement now
  travels as `--ff-tip-x`/`--ff-tip-y` custom properties, leaving the override an
  ordinary cascade. The bug was latent until the block's `!important` was removed
  — that removal is what exposed it.
- **Pie tooltips sat on top of the donut, or well away from their slice.** The
  anchored placement dropped the card centred *below* its anchor, discarding the
  outward offset the non-anchored path applies — so the two paths disagreed and
  the card covered the ring for every slice on the left. Both now use one
  geometry: the card hangs beside the donut on its slice's side, level with the
  slice, 8px clear of the donut's **bounding box**. Anchoring to the arc point
  instead (the previous attempt) still overlapped, because a circle bulges back
  out past a card offset sideways from its upper or lower arc — clearing a point
  on a curve doesn't clear the curve. The gap is one custom property both paths
  read, and the four quadrant rules collapse to two sides.
- **Pie tooltips anchored to nothing.** `anchor-name` sat on the slice `<path>`
  and on the centre `<circle>`, and an SVG shape isn't a CSS box, so the anchor
  silently failed. Both now anchor to a 1px marker `<div>` in a `<foreignObject>`
  inside the SVG — the same fix the bar chart got.
- **A stale duplicate in `bar/chart.css` was overriding the rebuilt tooltip.**
  The stylesheet had accumulated a 225-line duplicated region plus a pre-rebuild
  `.fireflyer-bar-tooltip` rule *after* the current one, so the bar tooltip
  rendered with its old design — translucent, `white-space: nowrap`, pinned to
  the canvas top rather than to its segment — while the new rule sat inert
  earlier in the file. Also removed an orphaned copy of the anchored rule sitting
  **outside** its `@supports` guard, which pinned cards at their static position
  wherever anchor positioning isn't supported. Dead `-tooltip-label` /
  `-tooltip-meta` / `.legend .meta` rules dropped with it.
- **Chart CSS comments may no longer write a bare tag their own template emits.**
  A stylesheet is inlined into the chart's output, so a comment mentioning
  `<rect>` or a header tag lands in the HTML and gets matched by any test that
  scrapes markup — it cost real debugging three times. The guard derives each
  chart's emitted tags from its `chart.html`, so `<html>` in a theme comment
  stays fine while a tag the chart actually renders does not.
- **`tests/test_chart_css_is_coherent.py`** guards the class of bug that hid all
  of the above: it fails on a duplicated top-level selector, unbalanced braces, an
  anchored rule outside its `@supports` guard, or a translucent tooltip. It
  caught a second duplicate (`.fireflyer-number-body`) on its first run.

## [0.9.1] - 2026-08-09

### Added

- **Calc `description` in hover tooltips.** When a calc has a
  `description`, both the number KPI's value and the pie's donut-centre total
  show a **styled tooltip card** on hover — calc name, description, and the
  exact figure — so a chart explains what its number means, not just the raw
  value. CSS-only (no JS), themed like the existing tooltips; charts without a
  description are unchanged. The number card's tooltip escapes the cell (dropped
  below the value) so it isn't clipped in short KPI rows.
- **Richer pie slice tooltips.** A slice's hover tooltip now leads with the
  category as a header, then a `calc · value · percent` row and the calc's
  `description` (when set); tooltip value lines show the exact, unformatted
  figure, and is anchored **next to the hovered slice** (on the outer edge at the
  slice's mid-angle, offset outward and hanging into the canvas so it stays
  on-screen). Slices wide enough now show their **percent on the slice** (small
  ones skipped), and percents are shown to two decimals. A label is drawn only
  when it **fits** its slice (checked against the ring thickness and the arc), so
  it never spills the ring or a neighbour.
- **Semi-transparent tooltips.** Chart tooltips (number, pie, bar, and the
  dashboard filter indicator) now use a translucent background with a light
  backdrop blur so they read over content without fully hiding it.
- **Tooltips never truncate.** The number and pie tooltips use CSS anchor
  positioning (`position: fixed` + `@position-try`) as a progressive enhancement,
  so they escape the chart card and the scroll pane and flip to stay on-screen
  instead of being clipped. Documented in `fireflyer/chart/SKILL.md` → "Tooltips".
- **Clickable pie legend.** Inside a dashboard the pie legend rows crossfilter
  like the slices — click a category (or slice) to toggle it.
- **Pie slice pop-out on hover.** A hovered slice scales up radially from the
  donut centre (and its percent label gets a highlight box), so the active slice
  stands out. The centre-total tooltip now hangs **below the donut** instead of
  over it, so it no longer overlaps the ring.

### Changed

- **Bar chart scrolls a long axis.** With few categories bars fill the cell as
  before; with many, the plot grows so each bar keeps a minimum width and the
  canvas scrolls horizontally (title + legend stay put) instead of squeezing
  bars into hairlines. CSS-only (native scroll); an extreme category count is
  capped.
- **Number KPI value auto-sizes to its cell.** The big figure now scales with the
  cell (CSS container-query units) instead of the viewport, and no longer wraps —
  so a long number shrinks to fit a short/narrow KPI cell instead of overflowing
  the card.
- **Abbreviated number format (`…a`) drops trailing zeros.** The pattern's
  decimals are now the *maximum* shown: the abbreviated value is truncated (not
  rounded) to them and trailing zeros dropped, so `0.0a` renders 1971 as `1.9k`
  and 2000 as `2k` (was `2.0k`). Uses `Decimal` to avoid binary-float artifacts
  (2300 → `2.3k`, not `2.2k`).

## [0.9.0] - 2026-08-09

### Changed

- **AI assistant is a left-pane overlay** toggled from the topbar (`#ff-chat-btn`),
  mirroring the docs/measures overlays — it replaces the old bottom collapsible
  panel. The input is taller and vertically resizable.
- **The assistant now gets the datasets' schemas** (each column's name + type,
  **no data**) alongside the YAML, so it builds charts and measures from real
  columns and won't invent datasets/columns. The DSL system prompt is corrected
  to the current model — there is no `datasets:` block; datasets are managed
  separately and referenced by name.

## [0.8.0] - 2026-08-07

### Added

- **Dashboard measures.** Aggregation moves out of charts into a top-level
  `measures:` block, **keyed by dataset**. A measure is an **aggregate** (`agg`
  ∈ `count`/`sum`/`dcount`/`min`/`max`/`avg` over a row-level `formula` such as
  `amount` or `price * qty`, with optional `filters` for conditional
  aggregation) or a **derived** ratio (`formula` over other measure keys, e.g.
  `revenue / orders_count`). Measures carry `name`, `description`, and a
  `<prefix><0,.pattern>[a]<suffix>` `format` token (`0.00$`, `0.0%`; an `a`
  after the pattern abbreviates big numbers → `0.0a $` = `23.4k $`; no
  percentage auto-scaling). Empty/undefined results are dropped. New engine in
  `fireflyer/measures.py` (tiny `+ - * /` expression parser, Polars translator,
  format renderer).
- **Measures manager** in the editor: a topbar overlay (styled like the docs
  reference) lists measures per dataset with add / edit / delete, backed by
  `fireflyer/measures_edit.py` (surgical `measures:` block edits, re-validated
  through `Dashboard.from_yaml`). Charts pick a measure via a new `MeasureParam`
  dropdown in the edit modal.

### Changed

- **Charts reference a measure instead of aggregating themselves.** `number`,
  `pie`, `bar`, and `map` drop `agg`/`value`/`column`(number)/`format`(number)
  in favour of a single `measure:` key (default: row count). `pie`'s centre
  total is now the measure re-aggregated over the whole dataset (so a `dcount`
  total is distinct-over-all, not summed slices); `map` accepts a `count`/`sum`
  measure as the per-hex weight; `number` keeps its own `title` and inherits the
  measure's format.

### Removed

- The per-chart `agg` / `value` / number `format` fields. **Breaking** — update
  existing dashboards to define measures and reference them by key (no
  auto-migration).

## [0.7.0] - 2026-07-24

### Added

- **Pie aggregation + centre total.** A pie can now size its slices by an
  aggregation of a value column, not just row count: `agg: count | sum | dcount`
  with a `value` column (only additive measures — a donut's angles are
  proportions, so no max/min/avg). The donut **centre shows the grand total** of
  the shown slices by default (compact, filter/crossfilter aware); `total: false`
  hides it. Backward compatible — existing pies (no `agg`) still count rows.

## [0.6.0] - 2026-07-24

### Added

- **Chart documentation in the editor.** A **documentation** button (book icon)
  in the editor topbar toggles a **chart reference** overlay over the output
  pane: each chart type (table / pie / bar / map / number) as a collapsible
  section showing its `spec.md`, rendered by a tiny in-house markdown→HTML
  (headings, bullets, `**bold**`, `` `code` ``). Built once at import from the
  chart folders; Esc or ✕ closes it.

## [0.5.0] - 2026-07-14

### Added

- **Managed datasets.** Datasets are first-class named entities, not inline CSV
  paths: upload a CSV in the new **Datasets** tab → **Parquet** in object storage,
  referenced by **name** (`dataset: orders`); metadata (schema, rows, description,
  delimiter, author) is a YAML sidecar. `datasets.py` (`DatasetStore`) over
  `storage.py` (`ObjectStore`: a local folder, or **Garage/S3** via the
  `.[portal]` extra, chosen by `FIREFLYER_S3_ENDPOINT`).
- **Datasets tab** — list + upload / replace / rename / remove, and a detail view
  (per-column type icons + 20-row preview). **Delete-guard** (can't remove a
  dataset a dashboard uses) and **cascade-rename** (rewrites `dataset:` refs).
- **Local paths mode** (`FIREFLYER_PATHS`, `web/paths.py`) — a non-portal,
  no-DB/no-login way to manage many dashboards + datasets on your filesystem. Each
  host folder you Docker-map is a switchable **path** (dashboards as
  `<path>/dashboards/*.yaml`, datasets in an isolated per-path blob store); a
  **`demo` path** is seeded on first run. Data-free dashboard YAML is meant to be
  kept in git and deployed by a coming CLI/API — a **GitOps** workflow; datasets
  stay server-side.

### Changed

- **Dashboard YAML dropped its `datasets:` block.** `dataset:` is now a name
  resolved to Parquet at render (`Dashboard.from_yaml(text, datasets=<store>)`),
  or a path/URI directly when no store is given. Required top-level keys: `name`,
  `charts`, `dashboard`.
- **Charts read Parquet efficiently** — lazy `scan_parquet` with projection +
  predicate pushdown, so only the needed columns/row-groups are read.
- **Gallery / editor navigation.** List pages lead with a **Dashboards | Datasets**
  switch on the left and (local paths mode) a **path dropdown** on the right;
  selected items (a dataset detail, the dashboard editor) lead with a **back
  button** + name and keep the path dropdown, no switch. The Fireflyer brand text
  is gone from the editor.

## [0.4.0] - 2026-07-10

### Added

- **Portal mode** (`FIREFLYER_PORTAL`, `python -m fireflyer.portal`, compose
  `portal` profile) — an opt-in, DB-backed way to store and browse many
  dashboards, reusing the editor unchanged. `/` becomes a gallery table (name,
  author, last updated) with per-row **Edit / Clone / Remove** and **+ New**; each
  opens in the editor with a **Save** button. Dashboards are stored as an opaque
  YAML blob (validated on save, never decomposed), so every stateless editor route
  keeps working. Two backends in `web/portal.py`: stdlib **sqlite** (dev/tests) and
  **Postgres** (the optional `.[portal]` extra). An owner-approved exception to the
  no-persistence anti-goal, scoped to `web/`.
- **Portal login** (`web/auth.py`) — a simple auth gate, default **admin/admin**,
  with a topbar profile dropdown + **Log out**. A deliberately small, swappable
  backbone — an `Authenticator` protocol and an HMAC session cookie are
  independent, so an SSO/OAuth callback just reuses `set_session` (recipe in
  `architecture.md`); none implemented. Local mode has no login.
- **Required top-level `name:` key** — the dashboard's display name, part of the
  definition (same in local and portal); `Dashboard.from_yaml` rejects an empty
  name, and portal re-derives its listing name from the YAML on every save.
- **Editor topbar + refresh-on-edit preview.** The Run button and status text are
  gone; editing the YAML greys the (still-interactive) preview and shows a **↻
  Refresh** overlay. **Save** appears only when there are unsaved changes (⌘/Ctrl+S,
  with a navigate-away guard), and a **3-segment Auto / Light / Dark** icon theme
  switch replaces the old toggle. Fixed two resize snap-back bugs — block-style
  row-height drags, and column drags on tabbed dashboards.

## [0.3.1] - 2026-07-09

### Added

- **CI + release automation** (`.github/workflows/`). On every PR into `main`,
  `ci.yml` runs the pytest suite and checks that `pyproject.toml`'s version was
  bumped versus `main`; both are intended to be required status checks so a PR
  can't merge until tests pass and the version is updated. On merge to `main`,
  `tag-on-merge.yml` reads the version and pushes the matching `vX.Y.Z` tag.
  Snapshot tests were made checkout-path independent (the absolute dataset path
  and the SHA-1 chart ids derived from it are normalized in the `snapshot`
  fixture) so the suite passes on CI, not just the author's machine.

## [0.3.0] - 2026-07-08

### Added

- **Dark theme.** Dashboards and every chart now ship a light *and* a dark
  palette as CSS custom properties. Selection is automatic —
  it follows the viewer's OS preference (`prefers-color-scheme`) — and can be
  forced with a `data-ff-theme="light|dark"` attribute: `Dashboard.to_html(...)`
  and each chart's `to_html(...)` take a `theme="dark"|"light"` argument, and an
  explicit choice overrides the OS preference. The browser editor gains a topbar
  **Theme: Auto / Light / Dark** toggle (persisted in `localStorage`) that themes
  the editor chrome, the dashboard preview, and all charts at once. Tokens are
  mirrored across `dashboard.css` and each chart's `chart.css` (no shared
  stylesheet, by design); the map's basemap tiles and hex overlay stay fixed
  since the tiles are always a light raster.
- **Contributor guides tracked in-repo.** The chart- and param-authoring guides
  now live in the repository as `fireflyer/chart/SKILL.md` and
  `fireflyer/PARAM_SKILL.md` (previously only local, gitignored Claude Code
  skills). `CLAUDE.md` links both, and the skills point at these files as the
  single source of truth.

## [0.2.0] - 2026-07-08

### Added

- **Dashboard tabs.** A dashboard's `dashboard:` section can now be a mapping of
  tab name → layout list, splitting the page into tabs; a flat list stays the
  no-tabs form, unchanged. Only the active tab's charts load — switching is lazy
  via htmx — the tab bar is sticky, and crossfilters stay global across tabs. In
  the browser editor: add a tab from the row **"+"** menu (with a forced rename;
  cancelling undoes the add), rename a tab inline, move a tab's boundary between
  rows (switching tabs to reach a target row), and delete a tab — a non-first tab
  merges into the previous, and the first dissolves all tabs back to a flat list.
  Charts can be moved across tabs in move mode.

## [0.1.0] - 2026-07-07

First public release — an early MVP. Under heavy development and not yet
production-ready.

### Added

- **Charts from CSV.** `table`, `pie`, `bar`, `map`, and `number` chart types.
  Each takes a `dataset` and `title` plus a couple of chart-specific fields, and
  renders to standalone HTML (server-rendered, htmx-only, no build step).
- **YAML dashboards.** Declare datasets, charts, and page layout in a single
  YAML file via a compact layout DSL (`["@<height>", "<chart>:<width>", ...]`,
  headers, and separators). Render with `Dashboard.from_yaml(text).to_html()`.
- **Crossfiltering.** Click a chart value and every other chart narrows to
  match, with no page reload. Fixed `filters` can also be declared per chart.
- **Browser editor.** Two-pane editor: write YAML on the left, live preview on
  the right. Add charts from a menu with a form, drag rows and columns to
  resize, move charts, and edit each chart through a modal. Every edit is
  written back as clean YAML so the visual and code views stay in sync.
- **AI assistant.** Built-in chat edits the dashboard from plain-English
  requests, validating each change before applying it. Runs on Claude; gated by
  an `ANTHROPIC_API_KEY` and disabled gracefully when no key is set.
- **Use as a library.** `import fireflyer as ff`; charts render inline in
  Jupyter via `_repr_html_` or expose their HTML through `to_html()`.
- **Run with Docker or locally.** `docker compose up --build` for the editor
  with hot-reload, or `pip install -e ".[test]"` and `python -m fireflyer.web`.
- **Snapshot test suite.** Each test pairs an input CSV + chart/dashboard
  definition with the exact expected HTML in `tests/snapshots/`.
- **Source-available license.** Apache-2.0 with the Commons Clause.

[Unreleased]: https://github.com/dankor/fireflyer/compare/v0.49.0...HEAD
[0.49.0]: https://github.com/dankor/fireflyer/compare/v0.48.0...v0.49.0
[0.48.0]: https://github.com/dankor/fireflyer/compare/v0.47.0...v0.48.0
[0.47.0]: https://github.com/dankor/fireflyer/compare/v0.46.4...v0.47.0
[0.46.4]: https://github.com/dankor/fireflyer/compare/v0.46.3...v0.46.4
[0.46.3]: https://github.com/dankor/fireflyer/compare/v0.46.2...v0.46.3
[0.46.2]: https://github.com/dankor/fireflyer/compare/v0.46.1...v0.46.2
[0.46.1]: https://github.com/dankor/fireflyer/compare/v0.46.0...v0.46.1
[0.46.0]: https://github.com/dankor/fireflyer/compare/v0.45.0...v0.46.0
[0.45.0]: https://github.com/dankor/fireflyer/compare/v0.44.0...v0.45.0
[0.44.0]: https://github.com/dankor/fireflyer/compare/v0.43.0...v0.44.0
[0.43.0]: https://github.com/dankor/fireflyer/compare/v0.42.0...v0.43.0
[0.42.0]: https://github.com/dankor/fireflyer/compare/v0.41.0...v0.42.0
[0.41.0]: https://github.com/dankor/fireflyer/compare/v0.40.1...v0.41.0
[0.40.1]: https://github.com/dankor/fireflyer/compare/v0.40.0...v0.40.1
[0.40.0]: https://github.com/dankor/fireflyer/compare/v0.39.1...v0.40.0
[0.39.1]: https://github.com/dankor/fireflyer/compare/v0.39.0...v0.39.1
[0.39.0]: https://github.com/dankor/fireflyer/compare/v0.38.1...v0.39.0
[0.38.1]: https://github.com/dankor/fireflyer/compare/v0.38.0...v0.38.1
[0.38.0]: https://github.com/dankor/fireflyer/compare/v0.37.0...v0.38.0
[0.37.0]: https://github.com/dankor/fireflyer/compare/v0.36.0...v0.37.0
[0.36.0]: https://github.com/dankor/fireflyer/compare/v0.35.0...v0.36.0
[0.35.0]: https://github.com/dankor/fireflyer/compare/v0.34.0...v0.35.0
[0.34.0]: https://github.com/dankor/fireflyer/compare/v0.33.0...v0.34.0
[0.33.0]: https://github.com/dankor/fireflyer/compare/v0.32.2...v0.33.0
[0.32.2]: https://github.com/dankor/fireflyer/compare/v0.32.1...v0.32.2
[0.32.1]: https://github.com/dankor/fireflyer/compare/v0.32.0...v0.32.1
[0.32.0]: https://github.com/dankor/fireflyer/compare/v0.31.3...v0.32.0
[0.31.3]: https://github.com/dankor/fireflyer/compare/v0.31.2...v0.31.3
[0.31.2]: https://github.com/dankor/fireflyer/compare/v0.31.1...v0.31.2
[0.31.1]: https://github.com/dankor/fireflyer/compare/v0.31.0...v0.31.1
[0.31.0]: https://github.com/dankor/fireflyer/compare/v0.30.0...v0.31.0
[0.30.0]: https://github.com/dankor/fireflyer/compare/v0.29.0...v0.30.0
[0.29.0]: https://github.com/dankor/fireflyer/compare/v0.28.0...v0.29.0
[0.28.0]: https://github.com/dankor/fireflyer/compare/v0.27.0...v0.28.0
[0.27.0]: https://github.com/dankor/fireflyer/compare/v0.26.0...v0.27.0
[0.26.0]: https://github.com/dankor/fireflyer/compare/v0.25.0...v0.26.0
[0.25.0]: https://github.com/dankor/fireflyer/compare/v0.24.0...v0.25.0
[0.24.0]: https://github.com/dankor/fireflyer/compare/v0.23.0...v0.24.0
[0.23.0]: https://github.com/dankor/fireflyer/compare/v0.22.0...v0.23.0
[0.22.0]: https://github.com/dankor/fireflyer/compare/v0.21.0...v0.22.0
[0.21.0]: https://github.com/dankor/fireflyer/compare/v0.20.0...v0.21.0
[0.20.0]: https://github.com/dankor/fireflyer/compare/v0.19.0...v0.20.0
[0.19.0]: https://github.com/dankor/fireflyer/compare/v0.18.0...v0.19.0
[0.18.0]: https://github.com/dankor/fireflyer/compare/v0.17.0...v0.18.0
[0.17.0]: https://github.com/dankor/fireflyer/compare/v0.16.0...v0.17.0
[0.16.0]: https://github.com/dankor/fireflyer/compare/v0.15.0...v0.16.0
[0.15.0]: https://github.com/dankor/fireflyer/compare/v0.14.1...v0.15.0
[0.14.1]: https://github.com/dankor/fireflyer/compare/v0.14.0...v0.14.1
[0.14.0]: https://github.com/dankor/fireflyer/compare/v0.13.0...v0.14.0
[0.13.0]: https://github.com/dankor/fireflyer/compare/v0.12.0...v0.13.0
[0.12.0]: https://github.com/dankor/fireflyer/compare/v0.11.0...v0.12.0
[0.11.0]: https://github.com/dankor/fireflyer/compare/v0.10.0...v0.11.0
[0.10.0]: https://github.com/dankor/fireflyer/compare/v0.9.1...v0.10.0
[0.9.1]: https://github.com/dankor/fireflyer/compare/v0.9.0...v0.9.1
[0.9.0]: https://github.com/dankor/fireflyer/compare/v0.8.0...v0.9.0
[0.8.0]: https://github.com/dankor/fireflyer/compare/v0.7.0...v0.8.0
[0.7.0]: https://github.com/dankor/fireflyer/compare/v0.6.0...v0.7.0
[0.6.0]: https://github.com/dankor/fireflyer/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/dankor/fireflyer/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/dankor/fireflyer/compare/v0.3.1...v0.4.0
[0.3.1]: https://github.com/dankor/fireflyer/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/dankor/fireflyer/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/dankor/fireflyer/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/dankor/fireflyer/releases/tag/v0.1.0
