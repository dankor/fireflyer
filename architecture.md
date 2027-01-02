# Fireflyer MVP Architecture

## Primary Goal

Fireflyer is a Python library for rapidly transforming CSV files into HTML visualizations.

The primary goal is developer experience.

Given a CSV file and a few lines of Python code, a developer should be able to immediately see a visualization in the browser.

This is an MVP.

The goal is not:

* scalability
* enterprise architecture
* plugin systems
* production readiness

When in doubt:

1. Prefer less code.
2. Prefer fewer abstractions.
3. Prefer hardcoded behavior.
4. Prefer implementation speed over flexibility.
5. Prefer developer experience over architecture purity.

The MVP is expected to be rewritten.

---

# Vision

Fireflyer turns tabular data into an HTML dashboard described by a single YAML
file. CSV is how data gets *in* — uploaded as a dataset, or written straight
into the dashboard's own `datasets:` block. It is converted to Parquet on the
way, and that is what a chart reads.

Example:

```yaml
name: Orders

charts:
  orders:
    type: table
    dataset: orders
    title: "Orders"

layout:
  - ["@40", "orders"]

datasets:
  orders: |
    id,status,amount
    1,paid,42
    2,pending,15
```

Fireflyer reads the data, generates HTML, and displays the result. The chart
classes are also importable (`ff.chart.table(dataset="orders.parquet", ...)`)
for ad-hoc rendering in a notebook or the editor, where `dataset` is a Parquet
path rather than a name.

The user does not interact with Polars directly.

Polars is an internal implementation detail.

---

# Scope

Supported in MVP:

* CSV upload → Parquet datasets (in object storage)
* Table chart
* Pie chart
* Dashboards (see Dashboard Layout DSL below)
* FastAPI application
* Browser-based code editor
* HTML rendering
* PicoCSS styling
* Docker development environment

Not supported:

* Authentication
* Authorization
* Multiple users
* SQL
* Data warehouses
* Joins
* Caching
* Plugins
* Streaming
* Large dataset optimization
* Realtime updates

Three **owner-approved exceptions** to this list: **Portal mode** (below) adds
persistence + a multi-dashboard listing, scoped to `web/`; **datasets** are
Parquet in object storage with efficient (pushdown) scans — so "only CSV" and
"large-dataset optimization" no longer hold for the dataset layer; and
**calcs** (see **Calcs**) add named aggregations with a tiny arithmetic
formula language — including per-calc row-level expressions, derived ratios and
calculated columns. None relaxes the rest: no auth beyond the portal's simple
login, no multi-user, no cache of data or results (the memos keyed by a text
or a build in **Charts are declarations** are owner-approved), no SQL/joins, and calcs stay an expression
language — no `case`/string ops, and `str2dt()`, `to_number()`, `to_bool()` and
`to_list()`, `greater()`, `lesser()`, `filter_value()` and
`filter_operator()` are the only functions, with the whole formulas `lookup()`
and `to_period()`. (A dataset's data can come from a SQL query
on a **connection** — see **Connections**. Charts and calcs still never run
SQL.)

---

# Core Flow

```text
CSV
 ↓
DataFrame
 ↓
Chart
 ↓
HTML
 ↓
Browser
```

The implementation should remain as close to this flow as possible.

Avoid introducing additional layers unless absolutely necessary.

---

# Charts

A chart describes how data should be visualized.

All charts must have:

* type
* title

Common optional parameter on every chart: `filters` (see Filters below).

Additional parameters are chart-specific.

```yaml
charts:
  orders:
    type: table
    dataset: orders
    title: "Orders"

  by_status:
    type: pie
    dataset: orders
    title: "Orders by Status"
    column: status
```

Charts are declarations.

A chart does not cache data or results. Each render scans the data again and
computes the chart again, also when only the page of a table changes.

Some reads give the same result until their input changes. A render does
them once, and keeps the result by what changes with the input:

* **For one render.** `render_cell` reads the details of each dataset that it
  needs (the dataset's document) once (`metadata`), finds the source of each
  dataset once (`resolve`), and opens each Parquet file once
  (`scan.one_render`). A new scan of a file reads its schema again, which on
  S3 is a request; the scans made from one open file share it. The render
  keeps these only while it runs, so the next render sees a new build.
* **For one text.** A dashboard's YAML is parsed once for each text
  (`dashboard._parsed`, 32 texts): one parse gives the data and the node tree,
  on which the check of repeated tab names runs (`column_map.safe_read`). A
  text longer than 1 MiB, such as a big inline `datasets:` block, is parsed
  each time. A dataset's document is parsed once for each text
  (`datasets._parsed`), and a mapping is upgraded once for each text
  (`column_map.upgrade`). A changed dashboard or document is a new text. Each
  caller gets its own copy, so a change to it changes nothing for the next
  caller.
* **For one build.** A managed dictionary is read and checked once for each
  build (`dictionaries._checked_build`, 8 builds), keyed by its file and its
  version: the version, the time of the build and the sizes of its data and
  its uploads. See **Dictionaries**.

No memo holds what depends on the viewer. The text's data does not hold the
resolver, the group or the grants: `from_yaml` adds them to its copy for each
request. Each request checks access before it uses a memo, and a role's rows
apply after the file is opened. Each process keeps its own memos, so the
replicas of a portal do not share them; each replica reads the version from
the shared catalog. The YAML of a mapping and of a dashboard is read with
libyaml when PyYAML has it (`column_map.safe_load`, `safe_read`), else with the
safe Python loader. Both refuse Python tags.

Whenever a chart is rendered:

1. Read CSV.
2. Execute chart logic.
3. Generate HTML.
4. Return HTML.

---

# Chart Specs

Each chart has its own spec file: `fireflyer/chart/<name>/spec.md`.

The spec is the source of truth for what the chart does. It is short — Purpose and Behavior sections only. Anything more detailed lives in the code.

This file lists which charts exist; it does not duplicate their behavior:

* `fireflyer/chart/table/spec.md` — table chart
* `fireflyer/chart/pie/spec.md` — pie chart

When adding a chart, write its `.md` first, then the code. When changing a chart's behavior, update the `.md` in the same commit.

---

# Filters

Every chart accepts an optional `filters` parameter. Filters narrow the chart's data before chart logic runs.

A filter is a small declarative shape:

* `column` — the dataset column to filter on.
* `op` — one of `in`, `ni` (not-in), `between`.
* `values` — a list of values to compare against; exactly two (low, high) for `between`.
* `zone` — optional, on a date range: the time zone its relative values count
  in (`Europe/Kyiv`). Without it, the viewer's (see **Time** below).

**On a list column** (text read by `to_list()`, below) `in` keeps a row whose
list **contains** any of the values and `ni` one whose list contains **none** of
them — so an empty list (an empty cell, under `to_list()`) is kept by `ni`, and
so is a missing one (a list from a file). For the same values every row is kept
by exactly one of the two:

| the row's list | `in [u1]` | `ni [u1]` | `in [u1, u3]` | `ni [u1, u3]` |
|---|---|---|---|---|
| `[u1, u2]` — holds a value | ✓ | | ✓ | |
| `[u3]` — holds another | | ✓ | ✓ | |
| `[]` — empty | | ✓ | | ✓ |
| missing | | ✓ | | ✓ |

A value matches a whole item, case and all (`u` finds nothing in `u1`).
`between` means nothing there and is refused. The
test is one vectorised pass over the items (`list.eval(is_in).list.any()` —
`filters.predicates`, which takes the frame's schema to tell a list column
apart); the editor offers a list column `=` / `≠` only, its value picker lists
the **items**, a table shows a list as its items joined by `, ` (and its search
finds one), and a table row's click leaves the list out of its token (a list is
many values). A list is never a chart's axis or slice: the single-column fields
(`ColumnParam`) don't offer it — a tree column, a list of a dictionary's ids,
is the one that is (see Dictionaries → Tree columns). `null` on a list column
keeps a list that is empty or has an item with no value.

**On a period** (`to_period()`: see **Versions and column mapping → Periods**)
`between` keeps a row whose period **overlaps** the dates, both ends in, and an
empty start or end is open. A period takes nothing else.

`filters` is a list of these; all must match (AND) for a row to pass. There is no `or` and no nesting.

**A value `null`** matches a row that has no value: `in [a, null]` keeps the
rows that are `a` or empty, and `ni [null]` keeps the rows that have a value.
A form and a click token carry only text, so there `null` travels as
`filters.NULL` (`∅`); `normalize`, the token reader and `parse_filters` change
it back to `None`, and the YAML keeps `null`.

**Unknown.** Every chart shows the rows with no value in a column it groups by
as one item, **Unknown**, in italic and muted (`filters.label_of`; `.is-unknown`
in each chart's CSS). Its key, and its part of a click token, is
`filters.NULL` (`filters.key_of`), so a click on it selects those rows. A bar
puts it after the other bars of the same total, and after the dates on a time
axis — a date that didn't parse is in it too; a table sorts it last in both
directions. On a column of a dictionary's ids, an id the dictionary doesn't
have is in Unknown too (see Dictionaries).

**A level of a dictionary** — `city.region` — is a filter's column when `city`
holds a dictionary's ids. The dashboard changes the filter into one on `city`,
on the names of the items whose `region` is in the values
(`dictionaries.to_names`), before the chart reads the data.

**`between` takes both ends** — `low <= v <= high`. A price from 10 to 20
takes 20; June 1 00:00 to June 30 23:59 takes all of June 30. Bounds compare as
numbers when both are numbers, else as text — `"10" < "9"` as text, so numbers
opt out. (Before 0.38.0 a date range was half-open; a person means both ends,
and the picker now writes the end as its last minute.)

**A date range** is a `between` whose bounds are instants. Each bound is:

* **fixed** — a date, a time and an offset, always: `'2026-06-01 00:00+02:00'`
  (`Z` for `+00:00`, `T` for the space). No seconds: a filter works to the
  minute. A date alone (`2026-06-01`, also unquoted, which YAML reads as a
  date) is an **error** with the right form in its message (`when.check`), and
  a click token or a link of the old form is dropped. A fixed bound is one
  instant for every viewer.
* **relative** — an anchor and steps, resolved on every render (`when.resolve`):

  | anchor | is |
  |---|---|
  | `now` | this minute |
  | `day` | today, 00:00 |
  | `week` | this Monday, 00:00 |
  | `month` | the 1st, 00:00 |
  | `year` | January 1st, 00:00 |
  | `monday` … `sunday` | the last such day, on or before today, 00:00 |

  A step is `±N` and a unit: `y`, `m` (month), `w`, `d`, `h`, `min`. `y m w d`
  are **calendar steps** in the zone — `day-1d` is yesterday's 00:00, also
  on a day of 23 hours — and `h min` are **exact** (`now-24h`). The calendar
  steps go first. The last 7 days, today in: `[day-6d, now]`; last month:
  `[month-1m, month-1min]`; yesterday: `[day-1d, day-1min]`.

A date column compares **instants**: the row's time is cut to its minute and
compared with the bounds as microseconds since 1970 (`filters._between`), so
the zone the column is shown in does not matter. Dates kept as text (no
`str2dt()`) compare as UTC wall times, `2026-06-01` as its 00:00. A relative
range counts in the filter's `zone`, else the viewer's — `[day, now]` is
another stretch of time in Kyiv and in New York. A role's `permissions:` take
fixed dates only (`column_map._permissions`): the build counts the rows a role
sees, and a range that moves would make the count wrong the next day.

## Time

**One type.** Every date and time is an **instant**, kept in UTC, and shown in
the **viewer's time zone** (`fireflyer/when.py`). `str2dt()` always gives a
UTC Datetime, a date with no time at 00:00 (see Calcs). Parquet built before
0.38.0 can hold a Date or a Datetime with no zone: the scan reads both as UTC
(`scan.in_zone`), so no dataset needs a new build.

**The viewer's zone** is, in this order (`when.zone`):

1. the link's **`z`**, when it has one — written by hand, so a link can show
   another zone;
2. the dashboard's top-level **`zone:`** — the business zone, so every
   viewer sees the same days (`zone: Europe/Kyiv`; YAML only, no editor
   control);
3. the **browser's** zone;
4. UTC.

A browser sends no time zone; only a script can read it. Every page that shows
a dashboard in the app is the editor page, whose `editor.js` sends, with each
request, the link's `z` (header `X-FF-Zone`, empty for none) and the
browser's zone (`X-FF-Browser-Zone`). It writes nothing into the URL. A
middleware in `app.py` sets both for the request (`when.set_zone`); a route
sets the dashboard's when it reads the YAML (`when.set_dashboard_zone`, in
`_dashboard_for` and `_yaml_for`); a zone that does not exist is none.
`to_html()` has no request: it uses the dashboard's `zone:`, else UTC
(`when.dashboard_zone`). `scan.in_zone` converts each date
and time column to the zone, so every chart works in the viewer's days with no
code of its own: a bar buckets by them (`dt.truncate` on a zoned column), and
its click carries the bucket's first and last minute with the zone's offset
(`2026-06-01 00:00+03:00` – `2026-06-30 23:59+03:00`); a table shows a time as
`2026-06-01 09:30`, and 00:00 as the date alone; the panel shows a date
range's zone after its dates. A range that moves with the clock reads as
written, a quick option's too (`day-6d – now`, not `Last 7 days`), and its
title gives the days it is now
(`Filter.written_text`). A click on a date that is not a bar's bucket —
a pie's slice, a table's cell — carries the range of its minute
(`filters.value_part`, `[t, t]`), as a date column takes `between` only. A test stops the clock with
`when.viewing(zone, at)`; Polars runs a Python function in a thread of its own,
so code there gets the clock as an argument.

A local time that the clocks skip (03:30 when they go 03:00 → 04:00) moves
forward by the gap, to 04:30; one they pass twice takes the earlier — the rule
of RFC 5545 and `java.time` (`when.localize`; in `str2dt()` Polars' `ambiguous`
and `non_existent` options).

## Default filters

A top-level `filters:` list holds the dashboard's **defaults**: the global
filters a link with no filters opens with.

```yaml
filters:
  - {column: status, op: ni, values: [cancelled]}
  - {column: order_day, op: between, values: [day-29d, now]}
```

* Each one is a global filter (below): it applies to every chart whose dataset
  has the column, and a chart without the column does not show it. A wrong
  column is no error. A chart cannot opt out.
* **A link with no `f`** opens with the defaults (`Dashboard.tokens_of`). A link
  with `f` opens with its filters only. The URL keeps no `f` while the filters
  are the defaults, and `f=-` (`filters.NO_FILTERS`) when a viewer removed every
  filter of a dashboard that has defaults (`Dashboard.state_of`).
* **The viewer** changes and removes a default as any global filter. Its row
  in the panel has a pin (source `default`); once changed, it is a global
  filter. The panel's header line has two icons for the whole page: **remove
  all filters** (`/dashboard` `clear`) and **back to the defaults** (`reset`),
  each shown only when it changes something.
* **In edit mode** the global filters *are* the defaults. Entering edit mode
  drops the link's `f`, so the page shows the defaults; `editor.js` sends
  `edit_defaults` with each request there, and `/dashboard` then writes the
  global filters into the YAML (`config_edit.set_default_filters`: one flow
  item a line, after `description:`; an item that stays keeps its line and
  its comment) and answers with `HX-Trigger-After-Settle: ff-defaults`, on
  which the editor takes the new YAML. **Save** keeps it. A click still
  filters there, but is no default.
* A column rename of a dataset the dashboard reads rewrites the defaults too
  (`rename_column_refs`).
* `to_html()` draws the defaults when it is given no filters.

## Declared filters

```yaml
charts:
  open_orders:
    type: table
    dataset: orders
    title: "Open orders"
    filters:
      - column: status
        op: in
        values: [open, pending]
```

## Crossfiltering

In a dashboard, clicking a chart element (e.g. a pie slice) emits a filter — `{column, op: in, values: [<clicked value>]}` — that is applied to every other chart on the page. This is the only built-in dashboard interaction in the MVP.

A **bar segment is an (x, y) cell**, so clicking one emits *both* dimensions in a single token, and the pair toggles as a unit: clicking it again clears both halves, never one. A bucketed x contributes a `between` range rather than an exact value: the bucket's first and last minute, in the viewer's zone (see **Time**). A bar's **legend row** means "this series", so it stays one-dimensional.

A **table row is a combination of its dimension values**, so the same rule scales up: clicking one emits a part per dimension column in a single token, toggling as a unit. Which columns those are follows the table's mode — grouped, the `columns:` it groups by; raw, every column it shows, which makes a row click a drill to that one record. Measures are values, never filter terms. The token's values come from **Polars' string cast**, not Python's `str()`, because that is what `filters.predicates` compares against — the two disagree for temporal columns, where a hand-built token would match nothing at all.

Rules:

* Clicking a slice sets that chart's crossfilter on its column. Clicking the same slice again clears it.
* Active crossfilters merge with each chart's declared `filters` by AND. A chart's declared filters are never removed by interaction.
* The emitting chart is exempt from its own crossfilter. The chart that produced the click keeps showing every category with the clicked one visually selected; only other charts apply the filter to their data. (a common crossfilter convention — clicking a slice doesn't reduce the source chart to a single slice.)
* A crossfilter applies to another chart only if that chart's dataset has a column with the same name. Charts without that column ignore it.
* Crossfilter state lives in the dashboard URL — shareable, htmx-friendly, no server-side session. See **Filter state in the URL** below.

## Global quick filters

Every chart's filter panel (the badge's click-to-open panel; a click outside it closes it — while open, the badge's `summary::before` covers the page under the panel, so that click is a click on the badge, with no script) ends in a **+** row: column, operator, values. Submitting it adds a **global quick filter** — a filter a viewer types rather than clicks, applied across the whole dashboard. The row is the chart builder's own filter fields (`params.filter_fields`, parsed by `params.parse_filters`), so a filter typed here reads exactly like one written in a chart's `filters:`; any of `in` / `ni` / `between` works.

Rules:

* A global filter is **viewer state**, like a crossfilter — never written to the YAML. It lives in the same state and the same URL as crossfilters.
* It applies to **every** chart whose dataset has the column (the crossfilter contract); a chart without that column ignores it and doesn't list it. No chart is exempt — nothing emitted it.
* It **ANDs** with every other filter. (Clicked `in` values on one column still merge across clicks; a typed filter is not one more click, so it never merges into them.)
* The panel lists it with source **Global**. Every row except a **declared** one (part of the chart's definition) has a remove button: a global filter's drops that filter; a crossfilter's drops every click behind the row — clicks on one column merge into one row — and a multi-part selection (a bar segment) goes whole, the unit a second click would clear. The **+** column list is that chart's own columns, column calcs included. It opens **inside** the panel, growing it, rather than floating under its field: the panel is kept on screen (flipped above its badge where there's no room below), and a list hanging out of it was cut off at a short window's bottom edge.
* Each row leads with its **source** as an icon, one monochrome tone for all
  — a globe (Global), a lock (built into the chart), a cursor (a click: this
  chart's or another's), a role (viewing as a role, see **Permissions**) — its
  tooltip naming which: Global, Built-in, the chart by its type icon and title,
  the role by its icon and name.
* A global filter can also be **edited**: a click on its row (any cell but the ✕) loads it into the panel's bottom row (`/filter/edit`, swapping only that row), and its row hides while it is edited (the row's number rides as `row` to the edit's `replace` input; the panel has a rule a row, `filter_panel.html`), the **+** becomes ✓ and a ✕ cancels back to a blank row. Saving replaces it **in place** — same position in the list — and stays viewer state. Click filters have no pencil: a click is undone by clicking.
* The bottom row does not offer a column that has a global filter already (typed or a default): that filter is edited, not added twice. The panel passes the columns as `taken` (comma-separated) through its re-fetches; an edit keeps its own column.
* Adding the same filter twice keeps one. A filter the model rejects (a `between` without exactly two bounds) is dropped.
* **The fields follow the column's type** (`params.column_type`: number / boolean / date / text, a `str2dt()` column calc counting as a date). Each column in the picker — and in the panel's filter rows — carries the type glyph the dataset page uses (`#`, `✓`, `◷`, `T`).
  * **Operators:** `in` / `not in` on every type but dates; `between` on **dates and numbers**. A **date takes `between` only**: an instant is equal to another only to the minute, so `in` means nothing there. The panel offers `between` alone on a date column, and a YAML filter with `in` / `ni` on one makes that chart show an error (`filters.predicates`). On other types an op a filter already has is always kept, so opening a hand-written YAML filter never changes what it says; switching to a column that can't take the current op falls back to `in`.
  * **`in` / `not in`:** a checkbox list of the column's distinct values (as text, sorted), at most 100 at a time. Past 10 values a **search box** sits above it: case-insensitive substring, searched on the server so a high-cardinality column (cities, customers) is pickable too — a note says when there are more than are listed. Ticked values stay at the top, ticked, whatever the search, so narrowing never drops a pick. Only the list re-renders (250ms after typing stops), so the box keeps focus; the box sits outside the form, so Enter can't submit the **+** and its text is never saved.
  * **Before a column is picked** the op and values are disabled. In the panel the **+** shows only once the row is complete — a column, and a value typed, ticked or both dates picked — in pure CSS (`required` + `:has()`).
  * **`between` on a date:** one field showing the range — a relative range as written, a quick option's too (`day-3d – now`), then faint the days it is now; or the dates (`Jun 1 – Jun 30, 2026`). Each of its text fields shows, faint at its right, the moment a relative value is now (`2026-12-17 00:00`), hidden while the field has the focus; typing redraws them out-of-band with the calendars (by the picker's `uid`) — that opens the picker (`fireflyer/date_range.py`). A click on a global date filter opens its row with the picker already open (`/filter/edit`, `open_picker`). Its **start** and **end** are text fields: a fixed value, a date alone (00:00 for the start, 23:59 for the end, in the picker's zone — `date_range.complete`) or a relative value (`day-6d`, `now`). Typing redraws the calendars alone (`part=body`), so the field keeps its focus. The **zone** is a dropdown with a search, as the column field is (a `<details>` and buttons): **Auto** first — labelled with the zone it is and where that comes from, `Europe/Kyiv · browser time zone` (`date_range.auto_label`) — then every zone (`date_range.zone_list`). Its list loads when it opens (`part=zones`, htmx `intersect once`), so a picker does not carry 400 zones, and its search narrows it on the server (`zone_q`, any case, a space for `_`). A pick is `pick_zone`. **Auto** (no zone) is the viewer's zone (link, dashboard, browser), carried as `auto_zone` and `auto_source`, so a request to the picker needs no dashboard; the fields are `hidden` text inputs, not `type="hidden"`, which every dashboard request carries. A new zone keeps the days (the wall time stays, the offset changes). The **quick options** — Today, Yesterday, Last 7 days, This month, Last month, This year (`date_range.PRESETS`) — write a relative range. A checkbox and its label (the field) open the picker, not a `<details>`, so the picker's parts can be the row's own (`.ff-range` is `display: contents`): the field stays on the filter's line, and the open calendar takes the line under it, **inside** the panel, as the column list does — the panel widens to 600px meanwhile, so nothing scrolls. In the chart builder it takes the row's second line. Two calendars, each with its own ‹ › and a month and a year select: a day of the **left** one sets the start (00:00), of the **right** one the end (23:59); a start after the end, or an end before the start, moves the other end to that day. Today has an accent ring. The picker stays open until the row's ✓ or **+** applies the filter. A zone picked (not Auto) stays with the filter as its `zone`, and so with the link (`params.parse_filters`); Auto writes none. It opens on the start's month, or for a new range on the latest month in the column's data. No JavaScript: a checkbox opens it, and each control is an htmx GET to `/filter/range` that carries the picker's fields (`hx-include` of the picker; the shared attributes sit once on `.ff-cal`, which htmx inherits) — never a surrounding form or the dashboard's hidden inputs — so the one control serves the panel and the editor's modals alike.
  * **`between` on a number:** a *from* and a *to* field over a long two-handle slider spanning the column's values (its min to max, read from the data), the chosen stretch shaded — as a shop filters on price (`fireflyer/number_range.py`). Both ends are **inclusive**. The fields are what's submitted; dragging a handle fills them on release (redrawing the whole picker), typing a number moves its handle (redrawing only the slider, so the field keeps focus). A handle lands on a round notch — 1 for whole numbers, about a hundredth of the span otherwise — rounding *from* down and *to* up so a dragged range never cuts off the rows under its handles, and a handle at an end takes the column's exact min or max. Same no-JavaScript pattern as the date picker: each change is an htmx GET to `/filter/number` carrying the picker's state.
  * Changing the column or op re-renders the row's fields from `/filter/fields`: over htmx in the panel, from the editor's JS in the chart builder and calcs manager — the same fields, ops, and pickers in all three.

On the wire it is a crossfilter token under the reserved emitter `*`, whose part is the whole filter as JSON — so `ni` and value text the click syntax reserves (`|`, `=`, `~`) round-trip intact.

## Filter state in the URL

All filter state — crossfilter clicks and global quick filters — rides in the page URL as one `f` query parameter, so reloading or sharing the page reopens the same view. It is the token list as JSON, zlib-compressed and base64url-encoded: always compressed, because typed values grow a URL fast and browsers and proxies cut long URLs off. A value that doesn't decode (a truncated link) opens the dashboard unfiltered rather than failing. **No `f`** opens with the dashboard's default filters, and **`f=-`** with none (see **Default filters**). A relative range stays relative in the state (`day-6d`), so a link opened tomorrow shows tomorrow's days. Beside it, **`z`** is a time zone for the whole page, when the link has one (see **Time**): the editor does not write it.

A filter change redraws the dashboard by swapping `#fireflyer-dashboard` whole; the dashboard opts out of **scroll anchoring** (`overflow-anchor: none`), which — holding the old copy in place while the new one went in above it — threw a scrolled page to its bottom. The `/dashboard` route writes it back with htmx's `HX-Replace-Url` header after every filter change — no JavaScript — replacing the history entry rather than pushing one, so Back leaves the dashboard instead of replaying clicks. The dashboard root carries `hx-history="false"` so htmx doesn't snapshot the page (its YAML and inline data) into `localStorage` on the way. The editor reads `f` on every render, so a YAML edit keeps the filters too — except in edit mode, which shows the defaults.
What the tree tables have open rides beside it as `t`, encoded the same way:
the `/dashboard/cell` route writes it (`HX-Replace-Url`) after a + / − or a
page of a tree, and `/execute` reads it.

The open tabs — of the dashboard and of each switch — ride **after `#`**, by
name: `#Detail#Orders#Pie`, each name encoded. A first tab is open with no
name, so a link stays short. Each switch opens the first of its tabs that the
list names, else its first tab; a name that is in no switch does nothing, and a
name in two switches opens in both. Names, not numbers: a link still works
after a tab moves, and opens the first tab after a rename. A browser does not
send what is after `#`, so the page keeps it in a hidden `open` input too; the
editor sends `location.hash` to `/execute` on a render, and the routes write it
back with `HX-Replace-Url` (`_url_with_state(open=)`).

## One model, two entry points

The Python/YAML `filters` field and the dashboard click path produce the same filter shape and flow through the same single application step before chart logic runs. There is one filter model, used two ways.

---

# Dashboards

A dashboard is a single YAML file. It declares everything it needs: the datasets it reads, the charts it composes from those datasets, and the layout that arranges those charts on a page. One file is the deployable unit.

The Python API (`ff.chart.table(...)`, `ff.chart.pie(...)`) stays for ad-hoc rendering in the web editor. Dashboards are the saved, shareable form.

## File shape

A dashboard YAML has three required top-level sections, plus optional
`description`, `zone`, `filters`, `calcs` and `datasets`:

```yaml
name: <string>
description: <string>   # optional
zone: <IANA zone>       # optional; the business time zone (see Time)

filters:            # optional; the default filters (see Default filters)
  - <filter>

calcs:              # optional; keyed by dataset name (see Calcs)
  <dataset>:
    <key>: <calc config>

charts:
  <id>: <chart config>

layout:
  - <layout item>
  - <layout item>

datasets:           # optional; inline CSV (see Datasets). Kept last by
  <name>: |         # convention — it is the least interesting part to read.
    <header row>
    <rows...>
```

* `name` — required. A short human-readable title for the whole dashboard,
  part of the definition. `Dashboard.from_yaml` rejects a missing or empty
  `name`; **Portal mode** lists dashboards by it.
* `description` — optional text: what the dashboard is for. Part of the
  definition, like `name` (stored in the YAML, never a database column). The
  editor shows it when you click the name — editable, except read-only in view
  mode — and the dashboards list as a small line under its name. Anything but
  text is rejected.
* `filters` — optional. The default filters: what a link with no filters
  opens with (see **Default filters**).
* `calcs` — optional. Named aggregations a chart references by key (see
  **Calcs**).
* `charts` — mapping of chart id → chart config. Any chart may carry an
  optional `description` — what it shows, in a sentence — which the chart
  doesn't draw: the dashboard shows it at the top of the chart's filter panel.
* `layout` — the page layout (the layout DSL, below). Either a flat list of
  layout items, or a mapping of tab name → layout list (see **Tabs**).
* `datasets` — optional. CSV carried in the file itself, keyed by dataset name
  (see **Datasets**). Inline only — never a path — and it overrides a managed
  dataset of the same name.

Chart ids are local to the file. There is no cross-file inclusion in the MVP.

## Datasets

A chart names its data with `dataset: orders` and never a file path. That name
resolves one of two ways.

**Managed** — the default, and the home for real or large data. A CSV is
uploaded, converted to **Parquet**, and stored in an object store; the dashboard
refers to it by its **unique name**.

**Inline** — CSV carried in the dashboard's own optional `datasets:` block:

```yaml
datasets:
  order_data: |
    id,status,amount
    1,paid,42
    2,pending,15
```

A dataset that wants a description takes the longer form — a mapping with the
CSV under `csv` (any other key is rejected, so a typo doesn't vanish silently):

```yaml
datasets:
  order_data:
    description: Last week's orders, one row per order.
    csv: |
      id,status,amount
      1,paid,42
```

A dataset's description — this, or a managed dataset's from the store — shows
as a small line under its name in the datasets list and on its own page's title
(where clicking the title edits it), and as an ⓘ in every chart's filter panel.

The first line is the header, the rest ordinary rows. The block holds **CSV and
nothing else** — no paths, no URIs; a single line is rejected, since it is
either a mistaken path or a header with no rows, and both would otherwise parse
as a valid one-column, zero-row table and fail much later complaining about a
missing column. Convention is to put the block **last**, after `layout:`, so the
readable parts of the file stay at the top.

Inline exists for prototyping without leaving the editor — invent a table, chart
it, iterate — and it makes a dashboard a single self-contained file you can hand
to someone. It is also what lets the assistant answer "mock me up some sales
data and chart it" in one turn. The starter dashboard uses it, so a fresh
checkout renders with nothing uploaded and nothing seeded.

An inline name **overrides** a managed one. The block is part of the file being
rendered, so quietly reading someone else's stored data instead would be the
surprising choice; anything the block doesn't define falls through to the store.

Each block is converted to Parquet **once** and cached by content checksum
(`inline_data.py`, in the system temp dir): an unchanged block costs a `stat`,
an edit lands on a fresh path, and two dashboards carrying the same sample data
share a file. The write is a temp-file rename, which is atomic, so concurrent
renders can't read a half-written Parquet. The cache is derived data — safe to
delete at any time, rebuilt on demand.

`Dashboard.from_yaml(text, datasets=<store>)` resolves each chart's dataset name
to its Parquet `(uri, storage_options)` at render time; charts read via lazy
`scan_parquet` with projection + predicate pushdown, so only the columns and
row-groups a chart needs are read. Without a resolver (standalone use, tests), a
chart's `dataset` is taken as a Parquet path/URI directly.

`Dashboard.dataset_names()` reports only the **managed** names: a chart on
inline data neither pins a stored dataset against deletion nor wants renaming
when one moves, so the portal's delete-guard and cascade-rename skip it.

**Groups.** In portal mode every managed dataset lives in a **group** (see
**Portal mode → Groups**), and a name is unique only inside its group. A chart
names a dataset by **reference**: bare — `dataset: orders` — for one of its
dashboard's own group, `group:name` — `dataset: sales:orders` — for another's.
A bare name always means the dashboard's group, whoever views it. YAML from
before groups stays valid: no name had a `:`. A reference is kept in its
**normal form** wherever two are compared (`groups.normal`): bare in its own
group, qualified elsewhere — `Dashboard.from_yaml` normalizes every chart's
`dataset:` and every `calcs:` key when its `datasets` knows the dashboard's
group (has `normalize`), so `orders` and `sales:orders` are one dataset to
calcs, crossfilters, the uses index and the editor's pickers (two keys naming
one dataset is an error). An inline dataset shadows a **bare** name only, never
a qualified one. Outside portal mode there are no groups: a `group:` reference
is a validation error ("there are no groups here"), shown by the YAML lint like
any other. Dataset names are `[A-Za-z0-9_-]`. Group names are the same, and
can also hold a dot between two parts (`_ann.lee`, `eu.sales`); a dot is never
at an end or next to another, so a group is never `.` or `..` in a file path.
`fireflyer/groups.py`
holds the rules, the reference helpers and the URL escaping.

A managed dataset's files live in an `ObjectStore` — a local folder for
dev/tests, S3-compatible **Garage** for portal runtime — and are managed in the
**Datasets** gallery tab (upload / column mapping / versions /
rename-with-cascade / guarded-delete). See **Portal mode** and
`fireflyer/datasets.py`, `fireflyer/column_map.py`, `fireflyer/storage.py`.

### Versions and column mapping

A managed dataset is **versioned**, `major.minor` — `orders:3.4`:

* Every **upload** is a new **major**, and its original file is kept
  (`datasets/<name>/raw/<major>.csv`).
* **History**: the mapping's `history:` key is how many majors to keep before
  the one in use — 0 by default (the key is then left out), so only the one in
  use. When a version is built and in use, the store deletes the older majors
  past the count of its mapping, each with its original and its minors
  (`DatasetStore._prune`). A failed or waiting build deletes nothing. The
  mapping carries it like `permissions:` (an upload or refresh keeps it), so a
  change is the next minor, and a smaller count deletes the older majors when
  that minor is built. In edit mode, the dataset's entry has a number field
  for it (`keepField`).
* The **minor** counts changes to the **column mapping** — one counter for the
  dataset, never reset by an upload (`datasets._next_minor`). A new upload keeps
  the minor when the mapping it carries forward is unchanged (1.3 → 2.3) and
  takes the next one when it changed (new columns: 2.4); saving a mapping is the
  next minor, computed again from the latest major's original. So the minor
  names a **mapping revision**, and compare lists revisions (`#3`), not every
  version — an upload that kept the mapping has nothing to diff.
* Only the **latest** computed Parquet is kept (`datasets/<name>/data.parquet`) —
  the one charts read. Charts always read it: a chart names a dataset, never a
  version. Older versions keep their mapping, so any two can be compared.
* A major can be **deleted**, with all its minors and its original — never the
  one in use, nor one still building.

**The column mapping** (`column_map.py`) lists the columns the dataset has —
the ones charts see — each with a **formula** over the uploaded columns. An
upload is read with **every column as text** — a CSV says nothing about types,
and guessing turns `007` into `7` — and the formulas make it what it should be.
They're the calc grammar (`+ - * /`, `str2dt()`, `to_number()`, `to_bool()`,
`to_list()`; see **Calcs**), so a column can be renamed, computed from several,
or left out. There is **no type to pick**: a column's type is what its formula
gives — text as uploaded, a number from `to_number()` (whole numbers stay
integers), a date from `str2dt()`, yes / no from `to_bool()` (`true`, `yes`,
`1` and `false`, `no`, `0`, in any case; anything else is empty), a **list of
text** from `to_list()`.

**`to_list(<column>)`** reads text that holds a list, written any of the usual
ways — a JSON array `["a", "b"]`, `[a, b]`, a Postgres array `{a,b}`, a tuple
`('a', 'b')` or plain `a, b`: brackets or braces around the whole are dropped,
it splits on commas, and each item is trimmed of spaces and quotes; an empty
item is no item, and an empty or missing cell is an empty list, like `[]`.
**`to_list(<column>, <separator>)`** splits on another — `to_list(tags, ;)`,
`to_list(path, /)`, quoted when it's a space (`to_list(words, ' ')`). One
function rather than a `split()` with characters to strip, because every
common shape is read the same way and there is nothing to get wrong; an item
can't hold the separator itself (it reads lists, not quoted CSV). Put it in the
**mapping**: the list is built once and stored as a list column, so a filter
tests membership without reading text again (35 ms to build 100k rows, under
1 ms to filter them). It works in a dashboard's column calc too, re-read on
every render.

It is YAML, so it's edited by hand as easily as through a form:

```yaml
columns:
  id:
    formula: to_number(id)
  order_status:          # renamed: a new key over the old column
    formula: status
  total:                 # computed
    formula: to_number(unit_price) * to_number(qty)
```

A column's key is its name (any script, written as it is); `formula` defaults to
the column of that name, and `name: formula` is the short form. Columns appear
in the order written; an uploaded column that isn't mentioned isn't in the
dataset. The dataset page shows each column's type — read from the built data —
and a profile of its values (see **The dataset page**); its edit form has a key,
a name, a description, tags and a formula per column (the trash drops one, ＋
adds one). A **rename** is the same formula under a new key. A new
upload **carries the mapping forward**: columns whose formulas still find what
they read are kept, columns new in the upload arrive as they are, and one
dropped before stays dropped. Mappings saved before formulas (a `type:` per
uploaded column) read as today's: a numeric column becomes
`to_number(<column>)`, a renamed one keeps its name.

**Names and descriptions.** A column can have a `name:` and a `description:`
beside its formula. They are for people: the key stays what YAML, formulas,
filters and links use.

```yaml
columns:
  net_amount:
    formula: to_number(amount) - to_number(discount)
    name: Net amount
    description: What the customer paid, after the discount, before tax.
```

* Both are plain text. A name is one line of at most 60 characters, in any
  script and case; two columns can have the same name. A description has at most
  500 characters, and its line breaks are kept (written as a `|-` block).
* The name shows in place of the key wherever a column shows: a table's header,
  the bar, pie and heat tooltips, the filter panel's rows, and the dataset page.
  The description shows on hover. The editor's column pickers, the filter **+**
  form and YAML completion show the key, then the name; a search finds either.
* A dashboard's column calc over the column (`status: {formula: status, name:
  State}`) wins: its own `name` and `description`, where it sets them. A calc
  does not take them from the columns that its formula reads. A dictionary's
  level (`product.group_name`) takes the name and the description of the
  dictionary's column. Inline data has no mapping: its column calcs give names.
* `dashboard.column_texts` makes the map (column → name, description) for each
  chart, from the store's `Dataset.columns` (`Column.label`,
  `Column.description`, read from the published mapping) on every render. The
  Parquet does not change. The charts read the map through `calcs.column_text`.
* The dataset page lists a column by its name, the key under it, and shows
  the description under the name in the column's inspector. Edit mode has a
  **Name** and a **Description** field for every column (a dictionary's `id`
  and `name` too).
* A version that changes **only** names, descriptions and tags is not built:
  `DatasetStore.build` gives it the data, the row count and the columns of the
  version in use (`column_map.only_labels_differ`).
* The assistant gets them in each dataset's schema, a line for each column that
  has one.

**Service columns.** `service: true` on a column marks it as part of the dataset
but never for dashboards:

```yaml
columns:
  row_key:
    formula: row_key
    service: true
```

It's built like any column — so a bad formula on it still fails the build — and
kept in the version's schema, shown on the dataset's page (a crossed-out eye
beside its name, with its formula, type and values; the `hidden` tag in the edit
form).
But it's **left out of the Parquet charts read** and out of `Dataset.columns`,
which is what dashboards' column pickers, autocomplete and the assistant are
offered: no chart can name it (one that does gets "column not found"), and
nothing suggests it.

**Tags.** A column can have `tags:`, labels to find it by on the dataset page:

```yaml
columns:
  amount:
    formula: to_number(amount)
    tags: [money, sales]
```

* A tag is lower-case letters, digits and `-`, at most 30 characters
  (`column_map.TAG`); a column's tags are unique. They are for the dataset's
  page only: charts, filters and the assistant do not read them, and a change
  to them alone is not built (`only_labels_differ`).
* **`hidden`** is the tag the page shows for `service: true`. `tags: [hidden]`
  reads as `service: true`; `dump` writes `service: true`, never the tag.
* The edit form's tag field offers `hidden` first, then the tags of the
  group's datasets with their counts (`DatasetStore.tags`, from the published
  mappings); Enter or a comma makes a new tag, Backspace removes the last one.
* Fireflyer gives a column **auto tags**, which nobody can edit and which are
  never stored: **no description**, **not used** (no dashboard reads it, from
  the uses index) and **empty values** (the profile counts an empty row). The
  list's filter menu shows them beside the column's own tags.

**Periods.** A period is a column with a start and an end: a stay, a
contract, a sprint. `to_period(<start>, <end>)` makes one of two of the
mapping's own date-and-time columns, its **parts** — a whole formula, of two
column names (`period.py`):

```yaml
columns:
  check_in: {formula: 'str2dt(check_in, YYYY-MM-DD HH:mm)', service: true}
  check_out: {formula: 'str2dt(check_out, YYYY-MM-DD HH:mm)', service: true}
  stay: {formula: 'to_period(check_in, check_out)', name: Stay}
```

* **For people, the period is the column.** The dataset's author decides if
  the parts show: a part with `service: true` stays in `data.parquet` under a
  hidden name (`.check_in` — a dot can't start a column's name), but is in
  nothing people pick (`period.shown`): not in `Dataset.columns`, the pickers,
  the filter panel's **+**, a raw table with no `columns:`, the assistant or a
  role filter. A service column that is not a part keeps the rule above.
* **The data stays in the parts.** Parquet has no period type, and a filter on
  the fields of a Struct column can't use the row groups' statistics (15 times
  slower, measured on 10 M rows). So a period is a Polars `Struct` whose two
  fields are named after its parts. The build writes it into `data.parquet`
  as a **marker** — the Struct with no values, which costs nothing — and each
  scan builds it again from its parts, after the dates are in the viewer's
  zone (`period.rebuild` in `scan.scan`) — before the column calcs, which
  may read it, and again after them, for their own periods. `scan_chart`
  reads a period's parts with it. A formula reads a part as `stay[0]` /
  `stay[1]` (see **Calcs**).
* **The build checks it.** Each part must be a date and time (`str2dt()`, or a
  date from a query): text or a number is refused, with the `str2dt()` to
  write. A row that ends before it starts fails the build, with its number.
  `to_period()` names two other columns of the mapping, neither a period.
* **Filter: `between` means "overlaps".** On a period, `between` keeps a row
  whose period overlaps the filter's dates: `start <= high and end >= low`,
  both ends in, to the minute. An empty part is open: no start is "from
  always", no end is "still open". A start equal to its end is one moment.
  The filter tests the parts as columns (`period.overlap`); a row whose end
  is before its start matches nothing (a column calc is not built, so this is
  its check). `in` and `ni` are refused, as on a date. The editor offers
  `between` only, with the date picker, opening on the latest start. Default,
  global, role and crossfilters all take it, and the URL token is the same.
* **No chart groups by a period.** A chart decides if a param takes one
  (`takes_periods`): only a raw table does. A bar's `x` / `y`, a pie's
  `column`, a heat map's `x` / `y` and a table with `measures` refuse it
  (`scan.ColumnError`), and the single-column pickers don't offer it. A raw
  table shows it as one cell, `2026-06-08 14:00 – 2026-06-11 11:00` (an
  empty end `…`), sorts it by its start, then its end (an empty start
  first), and its search does not read it. A click on its row carries the
  period's own start and end (an empty end: the start), with the row's other
  columns.
* A dashboard's column calc makes a period too, over inline data or a managed
  dataset's columns: `stay: {formula: 'to_period(check_in, check_out)'}`.
* The dataset page shows a period with its icon, and its first values as
  start – end. In edit mode, a part renamed in its row is renamed in the
  period's formula. The assistant sees its type as `period`.

**Permissions.** The mapping also says who may read the dataset —
`permissions:`, each role by name with `full` or the filters that narrow the
rows it sees (the `{column, op, values}` shape of **Filters**). A role not named
may not read it at all:

```yaml
permissions:
  viewer:
    - {column: order_status, op: in, values: [paid]}
  admin: full
```

They're **part of the mapping, so versioned with it**: a change is the next
minor — in code mode, in compare, restorable — a new upload carries them
forward, and the **published** version's are the ones in force. A permission
change rebuilds like any mapping change. (`column_map.dump(rules, permissions)`
writes them, `permissions(text)` reads them, `parse` refuses a malformed one.)

The dataset page's fifth mode edits them: a **Role | Filters | Rows** table of
the roles with access. A role's filters read as a chart's filter panel lists
them — type, column, op, values; ✎ edits, ✕ removes — over the chart builder's
own fields (shared with the chart modal and calcs manager: `filter-builder.js`,
`filters.css`), where ✓ adds the filter built there. With no filters a role is
**Full**, the fields' column picker's first entry. **Rows** counts what each
role sees, recounted as its filters change. A header **+** gives another role
access, or makes a new role on the spot; a row's trash takes it away. The form
is built from, and written back into, the YAML being edited, so Save, Discard
and compare treat a permission change as one more mapping edit.

**Viewing as a role** (the dashboard editor, view mode): a role picker in the
topbar renders the dashboard as that role would see it — each chart's filters
start with the role's on its dataset, listed first in the filter panel under a
role icon and not removable; a chart on a dataset the role can't read, or whose
role filter names a column the data lacks, or that uses a dictionary the role
can't read, shows a lock instead of data (never the unfiltered rows). Under the
lock are the chart's id and what access is missing ("no access to the
dictionary common:zones"): the text of `NoAccess`. Inline data is the dashboard's own and never restricted.
It can view as a **user** too (portal mode): the picker's menu leads with a
roles | users switch (people for roles, a person for users), one list at a time,
and a search that narrows it (Enter picks the first match). A user is viewed
through their roles — each dataset by the one role of theirs that may read it,
the built-in `admin` reading all of it in full; a user with no such role sees a
lock. The button shows the pick's name and icon. The pick rides in the URL
(`?role=<name>` or `?user=<name>`), holds only in view mode, and picking it
again turns it off. This is a **preview**: nothing yet ties a viewer to a role
or a user, so nothing is enforced.

**Builds run in the background.** Saving a mapping or uploading a file only
records the new version (`create` / `replace` / `remap` with `build=False`);
`DatasetStore.build` computes it with Polars while the request has already
returned, and charts keep reading the previous Parquet until it's done. A value
that won't read as its type **fails** the build — the error names the column, how
many values and one of them (a value `to_number()` can't read, arithmetic on text
not wrapped in it) — the version is dropped, and the previous one stays
in use with the error recorded for the page to show. A newer edit made before a
build starts simply replaces the version waiting for it.

**Renamed columns follow into dashboards.** When a build renames a column, every
dashboard using the dataset is rewritten (`dashboard.rename_column_refs`) — only
where a column can be named: the charts on that dataset (`x`, `y`, `column`,
`lat`, `lng`, the `columns` / `sort` lists, filters) and that dataset's calcs
(formulas, filters). Titles, comments and filter *values* are never touched; a
dashboard carrying an inline dataset of the same name isn't about the managed
one, so it's left alone.

**Where the record lives.** Everything about a dataset but its files — name,
description, delimiter, author, every version with its mapping and output
schema — is **one YAML document**, kept by a catalog: as
`datasets/<name>/dataset.yaml` beside its files in local mode (`ObjectCatalog`),
in a `datasets` table of the portal's database in portal mode (`SqlCatalog`).
Datasets from before versions (`<name>.parquet` + `<name>.yaml`) become version
1.0 the first time the store opens them, their old guessed number columns kept
numbers (`to_number(<column>)`), so dashboards read them as before. A dataset name can't contain `/`
or `\` or start with a dot: each lives in its own folder.

**Column names** are letters (any script), digits and `_`, and do not start
with a digit — the names a database takes without quotes (`calcs.column_name_error`).
There is no dot, so `city.region` always means a level of a dictionary
(below), and no space. The rule applies to a mapping's columns, to an upload's
header (the upload is refused, with the name to change), to a query's result,
to an inline dataset's header, and to a column calc's key.

## Dictionaries

A **dictionary** gives each item an `id`, a `name` and other columns — its
**levels** (`region`, `country`). A **fact** dataset keeps only the `id`.
Charts and filters show the `name`. If an item gets a new name, no fact
changes and nothing is built again. All of it is in `fireflyer/dictionaries.py`.

This is a **narrow, owner-approved exception** to "no joins": one key (`id`),
one dictionary per column, at most `row_limit` rows. General joins stay out of
scope.

**The dictionary.** A managed dataset is a dictionary when its mapping says
`type: dictionary` (`type: regular` is the default, left out). The icon
before the dataset's name shows the type: a table for a regular dataset, the
book for a dictionary. The datasets list shows it before each name too. In
edit mode, a click on the icon switches the type (`dataset-columns.js`
`paintType`); in the other modes it only shows the type being edited. While it
is a dictionary, a whole-number field in the dataset's entry, **Row limit**,
sets `row_limit:` (its arrows and the ↑ ↓ keys multiply or divide it by 10),
and the tag field does not offer `hidden` (a dictionary can't have service
columns). The
**New dataset** dialog has a regular | dictionary switch (`type` in its form): a new
dictionary (CSV or SQL) has every column as text and the default row limit,
and the checks below run before anything is kept, so a file that can't be a
dictionary is refused at once (`datasets._check_dictionary`). The build checks it (`dictionaries.check`), and a failure keeps the previous version:

* an `id` column and a `name` column;
* every column is text (no `to_number()` or other typed formula), or a list of
  text (`to_list()`) — the path of a tree (see **Tree columns**);
* each `id` is there and unique — the id is the item;
* each `name` is there; two items can have the same name (two offices
  "Mykolaiv", one under West and one under South);
* no `id` or `name` holds the separator of a key (`filters.KEY_SEP`, the
  private-use character U+E000) or of a tree path (U+001F);
* at most `row_limit:` rows — 100 000 when the mapping leaves it out;
* no `lookup()` and no service columns (`column_map.parse`);
* permissions are `full` or nothing: no role sees only some items.

An upload or a refresh
keeps the type, as it keeps `permissions:`. The type's icon is in a box the
size of a mode button (`portal._type_mark`).

**The fact.** A column of another dataset holds a dictionary's ids. Its formula
says which: `lookup(<column of ids>, <dictionary>)`, the column first — only as
a whole formula (`calcs.lookup_of`, a `calcs.Lookup`). The value is the column
as it is; nothing is joined when the fact is built. The order of 0.34 and
before, `lookup(<dictionary>, <column>)`, is refused with a message that gives
the new order (`calcs.lookup_order_error`: the column isn't one, the
dictionary is): in the mapping (`column_map.parse`) and in a column calc
(`CalcSet.attach`, the chart's error). Nothing migrates it. Write it in the fact's mapping (`Dataset.lookups`: column →
dictionary, a bare name in the fact's group), or as a column calc of a
dashboard — the way for inline data:

```yaml
calcs:
  orders:
    city: {formula: 'lookup(city_id, cities)'}
```

An inline dataset that a `lookup()` names is a dictionary, and it is checked
when it is read. The fact's column type is `dict` (`params.DICT_KIND`, an open
book icon). On the dataset page the icon links to the dictionary.

**Each render.** `Dashboard._dictionaries` finds the chart's dataset's lookups
(`dictionaries.lookups_of`: the mapping's, rebased to the dashboard's group,
then the calcs') and reads each dictionary through the dashboard's resolver
(`dictionaries.load_all`), so the reader's access applies. A managed
dictionary's build is read and checked once (`dictionaries._checked_build`):
each render still reads its details, checks access and the kind, and then
uses the frame of that build. If the dictionary is built again, renamed,
moved to another group or removed and made again, the key changes. A
resolver that gives rows to narrow, and an inline dictionary, are read each
time. A dictionary's keys are built by Polars (`dictionaries._KEY`, Series to
`replace_strict`), and a filter's values find only their own items
(`Dictionary.keys_of`): no render makes a Python map of every item.

A chart reads the items of a dictionary only when it uses the column
(`dashboard._dictionary_columns`): its params read it, or a filter names it or
one of its levels. The role's, the chart's, a click's and a calc's filters
count, and column calcs count through the columns they read. A filter on the
column needs the items too, because an id that the dictionary does not have is
Unknown. For every other column, the render checks access and the kind, and
reads only the dictionary's details: its levels, which the filter panel's +
lists. Then:

* the chart gets `chart._dicts` (column → `Dictionary`), and `scan_chart`
  reads each such column as the **keys** (`dictionaries.with_names`): the
  name, the separator `filters.KEY_SEP`, the id — `Mykolaiv<U+E000>8`
  (`dictionaries._KEY`). An id the dictionary doesn't have, or none, is null:
  the chart's **Unknown** (see Filters → Unknown). So a chart has **no code
  for dictionaries**: it groups and sorts the keys as any text — by name,
  then by id — so two items with one name are two groups. What a chart shows
  comes from `filters.label_of`, which shows the name only; `filters.id_of`
  gives the id for a tooltip (below). The separator is a private-use
  character and not a control character, because a click carries the key in
  JSON (`hx-vals`), and JSON refuses control characters;
* what the dashboard keeps holds **ids**, and it translates at the edge of the
  chart. Into the chart: its filters and the `filters` of its calcs, with each
  id as its key and a level as the keys of its items (`to_names`,
  `calcs_with_names`), and the chart's own tokens, to light what was clicked
  (`token_names`). Out of the chart: a click carries a key, and the
  `/dashboard` route keeps the id in it (`Dashboard.kept_token` →
  `token_ids`). A role's filters are applied first, on the ids (`scan.narrow`);
* **the id shows in a tooltip**: a muted `#7` after the name in the bar and
  pie tooltips, and a `title` on a pie or bar legend item, a table cell and a
  tree row. A table's search reads the name only, never the id;
* the filter panel shows names for ids (`dictionaries.values_text`).

A dictionary the reader can't read locks only the charts that read its
column: to show it, or to filter on it (`_dictionary_columns`; a raw table
reads every column). Another chart of the dataset draws, and that column is
left out of it (`load_all`). A click reads only which columns hold ids
(`kept_token`, `needed=set()`), so a locked dictionary does not stop it. A
missing dictionary, or a managed dataset that isn't one, is the chart's
error.

**Filters.** A saved filter keeps **ids** (the YAML, the URL state, click
tokens); Unknown is `null`. The value list shows names, sorted by name, then
Unknown (`config_edit._dictionary_choices`); each item has its id as a
tooltip (`params._id_title`), so two items with one name are two lines. A filter on a dashboard can choose
a **level** — every column of the dictionary but `id` — written
`city.region`; the column list folds the levels under their column behind a
+/− (`params.with_levels`, `_column_picker`). A role's filters (a dataset's
permissions) name ids only: no levels, no Unknown — a filter row with no
dashboard behind it offers neither. In a column calc's formula the column
gives the id (it is made before the names); in an aggregate calc's, the name.

**A level as a dimension.** A chart groups by a level as by any column: a
table's `columns: [product.group_name]`, a pie's `column:`, a bar's `x:` or
`y:`. `scan_chart` makes it a column of that name, the level of the row's item,
read from the ids before they become names (`dictionaries.with_levels`): an id
with no item, or an item with no value at the level, is null — **Unknown**.
What a chart reads (`params.columns_read`, the uses index) is its column, never
the level. A click on a level's value is a filter on the level
(`product.group_name = X`); Unknown keeps the rows of both kinds (`ids_where`
with null). A level a dictionary lacks, a "level" of a column with no
dictionary, and a tree column's level are errors in the chart, as is any
column a chart groups by or shows that its dataset lacks (`scan.ColumnError`)
— a table no longer leaves one out without a word. A calc's formula does not
read a level. In the chart form, the pie's and the bar's column fields
(`ColumnParam(levels=True)`, the filter's column picker, `filter-builder.js`
applies a pick) and the table's lists (`ListParam`, `list-builder.js`) fold
each column's levels under it (+/−); the search opens a fold it finds a match in.

**Tree columns.** A fact column can hold, for each row, a **list** of a
dictionary's ids, from the row's own unit to the root: `[5, 2, 1]` is Kyiv,
under North, under Company. The list comes from one of two places:

* the fact — `lookup(to_list(unit_ids, ;), units)`. A row keeps the tree as it
  was when it was written. The build fails when one list has an id twice
  (`column_map._check_tree`);
* the dictionary — `lookup(unit_id, units, path)`: the fact keeps the unit's id,
  and the list column `path` of the dictionary gives each item's list
  (`Dataset.paths`). A unit that moves takes its old rows with it. A
  dictionary can have more than one list column; `lookup()` names the one it
  uses. It is checked when a chart reads the `lookup()`, not when the
  dictionary is built (`Dictionary.check_path`): a column that is no list, a
  list that doesn't start with the item's own id, or an id twice in one list
  is the chart's error.

The `Dictionary` read for such a column has `tree` set (`load_all`, from the
fact's schema or the `path`), and the column's type is `tree`
(`params.TREE_KIND`). `with_names` reads it as the **list of names** (an id
with no item a null item; a `path` by one `replace_strict` to the joined names,
then a split — no join). Nobody sees the list itself:

* **A filter** asks what the list contains (`filters._contains`): `=` a list
  that holds one of the units, `≠` one that holds none. `null` (Unknown) is a
  list that is empty or has an item with no value. The value list is flat:
  the names of the units the data holds (`dictionaries.ids_in`), sorted, then
  Unknown. A tree column has no levels (`to_names` refuses one).
* **The first level** (`dictionaries.first_level`): with no `=` filter on the
  column, each row's root (the last item); with one, each picked unit that
  the row's list holds — a row under two picks is in both. The column's
  filters apply first, to the whole list. `scan_chart` gives a chart that
  groups by the column (a `column` param: `x`, `y`, `column`) this list, and
  `CalcSet.aggregate` groups a list column item by item (`explode`), an empty
  list under Unknown. Anywhere else — a chart that only filters on it, a
  calc's own filters — the column stays the whole list. So pie and bar
  have no code for trees. A pie whose rows can be in two slices shows no
  percentage (`pie._overlaps`).
* **The table** reads the whole list (`Table.TREE`) and draws the tree, with
  measures only (raw rows show each row's own unit). See
  `fireflyer/chart/table/spec.md` → Tree.
* **A click** on a unit filters on "the list contains it", kept as its id.
  The table stays as it was opened: what each tree table has open is page
  state, as a bar's grain is — a hidden `tree` input (`<cid>|<state>`,
  `dashboard.tree_for`) that every render posts back, written out of band by
  the cell a + / − redrew (`tree_state_html`) — and it is in the URL as `t`
  (see Filter state in the URL).

A formula can't use a tree column yet. For later: security on the tree (a user
sees one level under the unit they filter on), the user's own unit, levels on
a tree column, search in the tree.

**Guards and cascades** (`app._facts_using`: every dataset, of any group that
can read the dictionary's, whose `lookup()` names it):

* A dictionary that a fact uses can't be removed (409) or made regular (400).
* A mapping whose `lookup()` names no dictionary is not saved (400): the build
  joins nothing, so only the save can find it (`app._missing_dictionary`). The
  edit form's check shows the same error on the column. A dictionary of another
  group must be one that the viewer reads, else it is "no dictionary" too.
* A renamed dictionary: each fact's mapping names the new one (a new minor,
  built in the background), and each dashboard's `lookup()` too (`_rewrite_refs`).
* A renamed level (`region` → `area`): the filters on `city.region` become
  `city.area` in every dashboard on a fact that uses it. A renamed fact column
  takes its levels along (`city.region` → `town.region`).
* The trash on a dictionary's page counts the facts that use it.

**Versions.** A fact always shows names from the dictionary's latest version,
also when you compare or restore an older version of the fact.

**The assistant** sees a dictionary as `name (dictionary)`, a fact's column
as `dict(<dictionary>)` and a tree column as `tree(<dictionary>)`, and its
prompt has a Dictionaries section.

For later: a dictionary as a chart's dataset (a tree or a
table can show its levels), `city.name` in a formula, and a history of builds
with their errors.

## Calcs

A chart does not define its own aggregation. Instead the dashboard declares
**calcs** — named aggregations over a dataset — and a chart references one by
key. The `calcs:` block is **keyed by dataset name**; calc keys are unique
within a dataset. A chart's `calc:` resolves within its own `dataset:`, and a
calc may only reference other calcs in the same dataset (no cross-dataset
math). A chart with no `calc` defaults to a plain row count.

```yaml
calcs:
  orders:                                      # dataset name
    order_count: {agg: count}                  # count needs no formula
    revenue:
      name: Revenue                            # display label (falls back to the key)
      agg: sum
      formula: amount                          # row-level expr; a bare column is trivial
      format: 0.00$
      filters:                                 # same shape as chart filters
        - {column: status, op: in, values: [paid]}
    line_total: {agg: sum, formula: price * qty}   # pre-aggregate row expression
    avg_order_value:
      name: Avg order value
      formula: revenue / order_count           # no agg ⇒ combine calcs
      format: 0.00$
    order_day:
      formula: str2dt(day, YYYY-MM-DD)           # names a column ⇒ calculated column
```

A calc is one of three kinds. **Nothing in the YAML names the kind**: `agg`
means aggregate, and a bare `formula` is sorted into derived vs column by what
it references (see `_classify` below):

* **Aggregate** — `agg` (one of `count`, `sum`, `dcount`, `min`, `max`, `avg`)
  over a row-level `formula` (an expression over **columns**; a bare column name
  is the trivial case, `price * qty` the pre-aggregate case). `count` needs no
  formula. Optional `filters` (the chart filter model) pre-narrow the rows the
  calc sees — this is how conditional aggregation (e.g. count of won deals) is
  expressed.
* **Derived** — a `formula` over **other calc keys** (no `agg`). Computed per
  group after the aggregates, so `revenue / order_count` is a true per-group
  ratio. Its leaves must be aggregate calcs (no derived-of-derived), and it
  takes no `filters` of its own.
* **Column** — a row-level `formula` over **dataset columns** (no `agg`, no
  `filters`). Not a value but a **dimension**: `CalcSet.attach` materializes it
  onto the scan (in `scan()`, before filters), so its key works anywhere a
  column name does — a chart's `x`/`y`/`column`, a filter, another calc's
  formula, a table's columns. Column calcs are attached in **declaration
  order**, so a later one may build on an earlier one. Polars' projection
  pushdown prunes the ones a given chart doesn't read. Pointing a chart's
  `calc:` at a column calc is rejected at parse time — it's a dimension, not a
  value.

`_classify` sorts the no-`agg` calcs at `CalcSet` construction: a formula is
**derived** only when every name it references is another calc that itself
produces a value. A name that isn't a calc key must be a dataset column, a
`str2dt()` call is row-level by definition, and a reference to a column calc keeps
the formula row-level — any of those make it a **column**. One pass in
declaration order suffices, because column calcs attach in that order, so a
chain can only build on an earlier link. Two consequences worth knowing: a calc
key **shadows** a dataset column of the same name inside a no-`agg` formula, and
a **typo'd calc reference** is indistinguishable from a column name, so it
surfaces when the data is read rather than when the YAML is parsed.

The shadowing stops at a calc's **own** formula, where a self-reference can only
mean the underlying dataset column — a calc cannot reference itself. That is what
makes an **overlay** possible: a column calc keyed the same as a real column
relabels it in place.

```yaml
status:
  name: Order status
  description: Where the order got to
  formula: status          # the dataset column, not this calc
```

Nothing is renamed. `status` stays what `columns:`, a chart's `x`, a filter, a
crossfilter token and every other formula refer to; only what a **viewer** reads
changes. `CalcSet.column_label` / `describe_column` are that lookup, and take a
plain column name unchanged so callers needn't check first. An overlay can
transform as well as relabel (`amount: {formula: amount * 2}` reads the raw
column and materializes over it).

All three formula kinds allow `+ - * /`, parentheses and numeric literals — the
grammar is identical; only the leaf meaning differs (column vs calc) — plus the
functions below (and `to_bool()`, `to_list()`, see **Versions and column
mapping**). **`to_number(<expr>)`** reads text as a number: spaces trimmed, an
empty cell missing, anything else that isn't a number null (a dataset mapping,
which uses it to make a column numeric, checks first and fails the build naming
the column and a bad value). And:

**`str2dt(<column>, <pattern>[<zone>])`** parses a text (or integer) column
into an **instant** — a UTC `Datetime` — which is what lets a `YYYYMMDD` string
column be an axis. The
pattern is written the way people write dates — `YYYY`, `YY`, `MM` (month),
`DD`, `HH`, `mm` (minute), `ss`, `Z` (UTC offset) — and every other character is
a literal separator: `str2dt(order_date, YYYYMMDD)`,
`str2dt(created_at, YYYY-MM-DD HH:mm:ss)`, `str2dt(d, DD/MM/YYYY)`,
`str2dt(ts, YYYY-MM-DD HH:mm:ssZ)` for `2024-06-26 17:14:03+03:00` (and
`YYYY-MM-DDTHH:mm:ssZ` for the ISO form — `T` is just a literal). A date with
no time is 00:00: there is one type (see **Time**). Text with no offset is UTC,
unless the pattern names its zone in brackets after it, as RFC 9557 writes a
zone after a time: `str2dt(day, YYYY-MM-DD[Europe/Kyiv])` (an IANA name; with
`Z` in the pattern it is an error, as the text says its offset). The third
argument of 0.38.0's first form, `str2dt(day, YYYY-MM-DD, Europe/Kyiv)`, is an
error whose message gives the new form. A cell may hold a **relative value** —
`day-3d`, `now-2h` — which is resolved in that zone (else UTC) on every read:
inline data that stays recent. The cache of inline data does not change, as
the calc runs on each read. A dataset's mapping runs once, at its build, so
there a relative cell is refused (`column_map._relative_dates`).

Two tokens are deliberately forgiving, because the alternative is a pattern that
silently nulls every row over a detail nobody knows their export has: **`ss`**
accepts optional fractional seconds (`17:14:03` and `17:14:03.123456` both), and
**`Z`** accepts `+03:00`, `+0300` and a bare `Z` alike. An offset result is
**normalized to UTC**, so `17:14:03+03:00` buckets and labels as `14:14:03`. The
pattern is **not quoted** — the parser slices it out of the raw source, because
its `-`/`:`/`+`/spaces are not expression syntax. Values that don't match become
**null** rather than failing the render.

One YAML wrinkle: written **inline** (`{formula: str2dt(day, YYYYMMDD)}`) the
comma splits the flow mapping, so the formula arrives truncated. Quote it
(`{formula: 'str2dt(day, YYYYMMDD)'}`) or use block style. The parser's
"missing ')'" error says so. A bar chart whose `x` is
temporal is ordered chronologically instead of by size.

**`greater(<a>, <b>, …)`** and **`lesser(<a>, <b>, …)`** give the largest and
the smallest of two or more values, for each row (Polars' `max_horizontal` /
`min_horizontal`). A null is left out; all null gives null. The values are
dates, numbers or durations, of one kind. Text is an error, as Polars would
compare it as text (`"10" < "9"`): read it with `to_number()` or `str2dt()`
first (`_Parser._check_kinds`, when the schema is known — in a mapping and on
each read). They work in a dataset's mapping too: `lesser(closed_at,
deadline)`.

**An index** reads a period's start or end, for each row: `stay[0]` and
`stay[1]` (the Struct's fields, so a hidden part — `service: true` — is read
this way). Only a period, or `filter_value()`, takes one. `stay[2]`, or an
index on another column or call, is an error.

**`filter_value(<column>)`** reads the filters that narrow the rows, on that
column — the same value for every row (a literal, made on each read):

* **The filters:** the chart's own, the global and default filters, a
  crossfilter (a click on another chart), the role's (preview and the rows a
  reader may see, from the resolver), and an aggregate calc's own `filters`,
  for that calc only. `scan.scan_chart` gives the chart's calcs the set
  (`CalcSet.seen_with`); a filter on a period's part does not count for the
  period.
* **Merged into one** (`filters.merged`), as all of them narrow the rows.
  Ranges meet: the latest start, the earliest end. Value lists: `in` keeps the
  values each `in` names and no `ni` names; with no `in`, `ni` the values any
  `ni` names.
* **On a date or a period column** it is the range: a list of two instants in
  the column's zone, `filter_value(stay)[0]` its start and `[1]` its end — as
  the filter holds them (`12-12 23:59`, no minute added). With no range it is
  null, so `greater()` / `lesser()` leave it out.
* **On another column** it is the filter's values as text (a dictionary's key
  as its id): a list, or one item with an index (`filter_value(room)[0]`).
  With no filter, null.
* **`filter_operator(<column>)`** is the merged filter's op — `between`, `in`
  or `ni` — or null.
* Both are for a dashboard's calcs only: a dataset's mapping is built before
  any filter exists, so there they are an error (`in_mapping`).
* A column calc with one can be filtered: the value comes from the filters'
  definitions, not from the rows, so the order does not matter.

The part of each stay inside the filter's dates — with no filter on `stay`,
the whole stay; an open end counts to the filter's end (`null` is left out):

```yaml
stay_time:
  agg: sum
  formula: lesser(filter_value(stay)[1], stay[1]) - greater(filter_value(stay)[0], stay[0])
  format: 0.00<s>            # 10d 4h 57m
```

Shared metadata (all kinds): `name` (display label), `description`, and
`format`. A format token is `<text><number pattern>[<unit>]<text>`:

- **The number pattern** is the first run of `0 , .`. The digits after `.` are
  the decimals. A `,` before the `.` turns on thousands. Without a unit, the
  value is rounded to the decimals.
- **The text** before and after the pattern shows as written (`$0,0.00` →
  `$1,234.50`, `0.00 MB` → `1234.50 MB`). A token with no pattern shows as
  written in place of the value.
- **A unit** in `<…>` straight after the pattern is a **scale**. It names the
  unit of the value, and the number moves up to the biggest unit that fits. A
  space before `<` puts a space between the number and the unit. The value is
  **cut** to the decimals, never rounded, and trailing zeros are dropped.

| Unit | The value is in | Steps | Example |
|---|---|---|---|
| `<k>` | a count or amount | (none), `k`, `m`, `b`, `t` (1000 each) | `0.0<k> $`: 23400 → `23.4k $`, 1971 → `1.9k`, 999 → `999` |
| `<s>` | seconds | `s`, `m`, `h`, `d` | `0.0<s>`: 3725 → `1h 2m` |
| `<B>` | bytes | `B`, `KB`, `MB`, `GB`, `TB` (1024 each) | `0.0 <B>`: 1300000 → `1.2 MB` |
| `<m>` | metres | `m`, `km` | `0.0 <m>`: 12400 → `12.4 km` |
| `<ft>` | feet | `ft`, `mi` (5280) | `0.0 <ft>`: 12000 → `2.2 mi` |

For a **duration** (`<s>`) each decimal is one more **part** instead: `0<s>`
→ `1h`, `0.0<s>` → `1h 2m`, `0.00<s>` → `1h 2m 5s`. The parts are the biggest
unit that fits and the units under it. A zero part is dropped (3605 with
`0.0<s>` → `1h`), and the last part shown is cut (7199 with `0<s>` → `1h`).
`,` groups the first part (`0,0.0<s>` → `1,157d 9h`). A value in another unit
is a formula: `ms / 1000`, `days * 86400`, `km * 1000`. A **date difference**
(`closed_at - opened_at`) is a Polars `Duration`; as a value it is **seconds**
everywhere — an aggregate's formula, a column calc (`CalcSet.row_expr`, via
`calcs._in_seconds`) and a dataset's mapping (`column_map.apply`: whole
seconds as integers) — so every chart gets a number. A raw table shows a column
calc with a `format` in that format (`11h`).

An unknown unit (`<sec>`), or a unit with no pattern before it, is the calc's
error. There is **no auto-scaling** of percentages: `%` is plain text, so a
`0.25` ratio shown as `25%` multiplies in the formula (`* 100`) with format
`0.0%`. Inside a one-line calc (`{…, format: …}`), quote a token with a comma
(`'$0,0'`): YAML ends the value at the comma.

**The groups are those of the rows given** — after the dashboard's and the
chart's filters — for every calc. `CalcSet.aggregate_many` groups once and
computes each aggregate in that one `group_by`, each reading only the rows its
own `filters` keep (a flag column made before a list is exploded). So a group
with none of a calc's rows is still a group: its `count`, `dcount` and `sum`
are **0**, its `min`, `max` and `avg` null; a ratio over them is a number
(`0 / 1 = 0`). An **undefined** result — divide-by-zero — is null, not 0, and
a chart drops it. There is no join, so a null key is one group. The number
widget (the whole frame) and a table's rows agree. A calc's `filters`
intersect with the chart's own `filters` and any active crossfilter.

Charts consume a calc by key: number (the scalar KPI, inheriting the calc's
format — but keeping its own `title`), pie (slice size; the centre total is the
calc re-aggregated over the whole dataset), bar (segment size per `x,y`), heat
(a cell's colour per `y,x`), map (per-hex weight; `count`/`sum` only). Those
take **one** calc, under `calc:`.

The **table takes a list**, under `measures:` — one aggregated column per key,
grouped by its `columns:`. With no `measures` it stays row-by-row and `columns`
merely selects which to show; with `measures` and no `columns` it reduces to a
single grand-total row. All its measures go through one
`CalcSet.aggregate_many` call — the engine the other charts use (`aggregate`
is it with one key) — so per-calc `filters` and derived ratios behave
identically, and every measure has every group. A measure column is
headed by the calc's `name` and formatted with its `format` token. The key must
name a **value**; a column calc is rejected at parse time, exactly as it is for
`calc:`. The table's `sort:` is a list of keys, most significant first, each
optionally prefixed `-` (descending) or `+`/bare (ascending), naming either a
grouping column or a measure.

**The order of a table** (`Table._rows`, all on the lazy frame): its filters,
the grouping (with `measures`), the viewer's search, the sort — then the
first **1000 rows** (`MAX_ROWS`), then the page. A cap before the sort would
rank an arbitrary thousand groups, and one before a filter or the search would
hide the rows they find. The cost falls on a raw table that is sorted or
searched: it reads every filtered row of its columns, in one top-k pass (2
million rows: about 50 ms). With no sort and no search, the read stops once it
has its rows; a grouped table reads every row anyway.

Standalone (no dashboard), a chart's `calc` may instead be an inline definition
dict (`None` = count) — but `measures:` cannot, since a key is only resolvable
against a dashboard's `calcs:` block. See `fireflyer/calcs.py`.

This is an **owner-approved extension** to the count-only MVP aggregation — it
unlocks ratios, conditional aggregates and calculated columns, but stays a tiny
expression language, not SQL: no joins, no `case`/string ops, and `str2dt()`,
`to_number()`, `to_bool()`, `to_list()`, `greater()`, `lesser()`,
`filter_value()` and `filter_operator()` are the only functions, with the whole
formulas `lookup()` and `to_period()`.

## Charts section

A chart references a dataset by id, names a calc (where it aggregates), and
carries chart-specific parameters:

```yaml
charts:
  orders_table:
    type: table
    dataset: orders
    title: "Orders"
    search: true
    pagination: 5

  revenue_by_status:            # a grouped table
    type: table
    dataset: orders
    title: "Revenue by status"
    columns: [status]           # grouping keys, because `measures` is set
    measures: [order_count, revenue]
    sort: ['-revenue']          # `-` descending, `+`/bare ascending

  status_pie:
    type: pie
    dataset: orders
    title: "Revenue by Status"
    column: status
    calc: revenue
```

* `type` selects the chart implementation (e.g. `table`, `pie`).
* `dataset` is a dataset **name** (resolved to its stored Parquet at render time; see **Datasets**).
* `calc` (on aggregating charts) is a key into the `calcs:` block for this chart's dataset; omit it for a row count. See **Calcs**.
* Wherever a chart names a **column** (`x`, `y`, `column`, a filter's `column`), a **column calc** key works too — those are materialized onto the scan and are indistinguishable from real dataset columns downstream. See **Calcs**.
* A **temporal** `x` on a bar chart is bucketed to a time grain the chart picks itself (finest grain whose bucket count fits the readable bar cap) and ordered chronologically. There is no YAML setting for it; a viewer can override the pick with the chart's grain picker (a segmented control under the axis), and a long axis is **windowed** to a bounded number of bars with a scale to move the window. Both live in one `<cid>|<grain>|<offset>` token in the page's hidden inputs beside the crossfilter tokens — per viewer, never persisted — and both move by plain htmx post, so neither needs JavaScript. Unlike crossfilter, they affect only their own chart, so they re-render **that cell alone** via `/dashboard/cell` and write the page-level token back with an out-of-band swap. See `fireflyer/chart/bar/spec.md`.
* A **category** `x` (text, a dictionary, a level) is **paged** inside a dashboard: `pagination` bars a page (none: 30 across, 20 down; 0: every bar, and the axis scrolls), the biggest bars on the first page, a pager `‹ 2 / 7 ›` under the plot. The page is the same view token with no grain, `<cid>||<first bar>`. A bar's height is measured against the biggest bar of all pages, and the legend counts the page. A date axis ignores `pagination`: it keeps its window and its scale. **A filter change sends every chart back to its first page** (a date axis to its most recent window; `dashboard.first_pages`), as the pages then hold other bars — but the chart clicked keeps its own page, so the bar the viewer clicked stays in view.
* Remaining keys map directly to that chart's Python constructor arguments. A chart's YAML schema is its constructor — no extra translation layer.

* A **heat map** (`type: heat`, `fireflyer/chart/heat/spec.md`) is a grid of
  `y` (rows) by `x` (columns), each cell coloured by a calc's value: the theme's
  accent mixed into the card's colour by the cell's share of the ramp (0, or
  the smallest value below 0, to the largest), a legend bar under the grid with
  its two ends. It is HTML — a CSS grid — not SVG, so its names stay in view
  while it scrolls (`sticky`), each cell has its own tooltip card anchored to a
  real box, and a cell's text shows only when it fits (a container query).
  The text is the cell's share of the cells drawn, as a pie's slice (one
  decimal); the tooltip gives the value and the share. With a value below 0,
  or a tree column on an axis (a row in two cells), the cells do not add up:
  the text is the value, with no share (`chart/pie` `overlaps`, shared).
  The pairs come from one `CalcSet.aggregate(lf, [y, x], calc)`; a pair with no
  rows is an empty outline. One `sort:` list orders both axes (each takes the
  first key about it: its column by name, the calc by total; no key: rows by
  total, columns by name); `limit` (100) caps each axis, the biggest — or, for
  a date, the latest — kept, with a note of the rest. A date axis buckets with
  the bar's grain helpers (`chart/bar` `pick_grain`, `grain_options`,
  `label_expr`, shared), capped at `limit` buckets; a date on `x` has the grain
  picker, which posts the same `<cid>|<grain>` token. A click on a cell filters
  both dimensions in one token (the bar segment's shape), on a name its one.

## Chart params & editor modal

The YAML above is authoritative, but the browser editor can also edit a chart's
config through a form. Each chart hovered in the editor shows a **pencil button**
(only while the YAML pane is open); clicking it opens a **modal** whose fields are
the same config, rendered as widgets.

Beside the fields, the modal **previews** the chart as they would draw it: the
form Save (or Add) would post goes to `POST /chart/config/preview`, which makes
the YAML that would be saved (`config_edit.edited_chart` — the same
`apply_edit` / `add_chart`), and renders just that chart's cell, read as the
dashboard is (through the viewer's access), in a one-cell dashboard row so the
dashboard's look and theme apply. Nothing is saved or logged. The browser asks
again a moment after any change to the fields — typing, a pick, the filter
builder's rows, a new type or dataset — skipping a form identical to the last
one sent and dropping an answer a newer one overtook; the pane is as tall as
the chart is on the dashboard (320px for a new one). A form that wouldn't save
previews its reason; a chart that saves but can't draw shows its error in its
card, as on the dashboard.

The preview's chart is **live**: its filter button (description, dataset,
filters), tooltips and info icons work as on the dashboard. It sits **outside
the `<form>`** — a chart carries fields of its own (a table's search, the
filter panel's add), which mustn't post with Save — so the modal is the grid
and the form lends it its parts (`display: contents`). Its own controls — a
table's pages and search, a legend's pages, a bar's time grain — would ask
`/dashboard/cell`, which draws the dashboard's chart from the YAML as it is;
`editor.js` (`htmx:configRequest`) sends them to the preview route instead,
with the form as it is now and `part=cell`, for just the cell they swap. A
grain picked there is the preview's (no out-of-band page state) and kept while
the modal is open. What else it asks — a crossfilter, the filter panel's add —
is the dashboard's state, not a look's, and is dropped (the add is hidden).

The widgets are a small shared abstraction — the **only** one the project permits
against its otherwise anti-abstraction stance, because it's what makes the editor
usable and it's confined to editor support:

* **Param classes** (`fireflyer/params.py`) — `TextParam`, `DatasetParam`,
  `ColumnParam`, `ChoiceParam`, `IntParam`, `BoolParam`, `FilterListParam`,
  `ListParam` (an ordered list — a row per entry, dragged to reorder, ✕ to
  remove, + to add from a searchable menu, optionally an ascending /
  descending arrow; submitted as comma-separated text; `web/static/list-builder.js`).
  A `Param` renders an autoescaped input, parses the submitted value, and emits
  it back to YAML. New widget kinds are added here once and reused.
* **A chart declares `PARAMS`** — a `list[Param]`, one per constructor field, in
  display order. The chart's YAML schema is still its constructor; `PARAMS` is the
  *editor view* of that schema. A test keeps the two in lockstep. The modal also
  offers a **chart-type dropdown**: changing it re-renders the form for the new
  type (carrying over overlapping values), and saving rewrites the block as that
  type — so a chart can be re-typed from the modal, not just reconfigured.
* **Saving is a surgical edit** (`fireflyer/config_edit.py`): only the edited
  chart's YAML block is rewritten; every other chart, comment, and blank line is
  preserved byte-for-byte. Comments inside the edited block are kept too, on the
  line with the same key (`config_edit.keep_comments`); only a line that's gone
  takes its comment with it. The same holds for every editor change: the calcs
  manager, layout edits (a re-written row or header keeps its trailing comment),
  and the title card's `description:`. The whole document is re-validated with
  `Dashboard.from_yaml` before it's accepted.

### Charts read only the columns they declare

`PARAMS` is also how a chart says **which columns it reads**, and the only way it
gets any. Every `Param` class declares what its value reads (`reads`, one of
`params.READS`):

| `reads` | the value | reads |
|---|---|---|
| `none` | a title, a number, a choice, `sort` | nothing |
| `column` | a column name (`ColumnParam`) | that column |
| `columns` | a list of column names | those — **every column** when left empty and the chart has no calcs (a raw table) |
| `calc` / `calcs` | calc key(s) | each calc's formula and filter columns (a derived calc: its aggregates', in turn) |
| `filters` | a filter list | each filter's column |

The base `Param` leaves `reads` unset on purpose, and `ListParam` takes it as a
required argument, so a new widget can't read a column without saying so.
`params.columns_read(PARAMS, values, calcs)` turns a chart's values into the
column names it reads, and a chart reads its data **only** through
`scan.scan_chart(self)`, which hands it a frame of exactly those columns (column
calcs included, since they're columns once attached). A column a chart uses
without declaring isn't there: the render fails at once with "column not
found", instead of the chart quietly reading more than it says.

That's what lets anything ask what a chart reads and get the true answer:
`Dashboard.columns_used(yaml, dataset)` is the same declarations over every chart
on the dataset, with column calcs traced to the dataset columns behind them
(`CalcSet.dataset_columns`; an overlay counts as the column it relabels), and
`Dashboard.uses(yaml)` lists a dashboard's `(dataset, column)` pairs — what the
portal indexes (see **Portal mode → What each dashboard reads**). A new chart
gets all of it from its `PARAMS`; `tests/test_chart_columns.py` holds every chart
to it (each param declares `reads`; no chart reads Parquet but through
`scan_chart`; a chart is handed exactly its columns).

New layout items are added the same way: hovering the editor's left gutter
reveals **"+" buttons**. The per-row one adds a chart to that row (the add
modal). The insert-strip one opens a small **chart / header / separator / tab /
switch** menu — chart opens the add modal (a unique id is generated, the block
appended, and a placement spliced into the layout), while header and separator
are inserted directly (a header defaults to "New header"); tab and switch, see
**Tabs** and **Switches**. A new item goes in at the gap's depth — in a switch's
tab, as deep as the items there.

**Headers and separators also carry the hover toolbar** (a compact badge in their
top-right corner) with **move**, **edit**, and **delete** — the same buttons as a
chart, addressed by their layout-item index instead of a chart id
(`config_edit.move_layout_item` / `delete_layout_item`, routes
`/chart/config/move-item` and `/chart/config/delete-item`). The badge is **centred
on the top edge** of the item. **Edit** is header-only: it opens the same
inline-rename (double-clicking a header still triggers it), and mirrors move
mode's focus feel — the rest of the dashboard **dims**, its hover affordances are
suppressed, and the **same topbar cancel button** appears. Enter (or blur) saves;
Esc or the cancel button restores the original. A **separator has no edit button**
(nothing to edit), and its wrapper carries extra padding so the thin `<hr>` is an
easy hover target.
**Move** for a header or separator is restricted to **between-rows** placements —
it reuses the between-row strips (rule 4) as its only drop targets, with no
side/merge/unmerge zones, since a header or separator never lives inside a grid.
The two strips flanking the moved item are **hidden** during its move (they'd drop
it back where it already is).

Charts are **rearranged via a move mode**: a chart's move button lights it, dims
the rest, and disables every other interaction, then lights up every valid drop
spot as a blue box (the hovered one previews the placement). The drop zones follow
a fixed set of rules:

1. **Side zones** — every chart has a drop zone on its **left and right edge** (a
   before/after single-row insert).
2. **Common borders are one zone** — where two **non-merged** charts share an edge,
   the two candidate zones collapse into a single drop (no duplicate). Borders
   involving a merged chart are *not* collapsed (see 4).
3. **Merged charts** — a chart that spans rows offers its side zones at **full
   height, both sides**; dropping there makes the moved chart adopt the span. Its
   side always survives dedup and sits next to a neighbour's single-row zone.
4. **Between-rows** — every gap between rows is a drop zone (drop into a new row
   there, including around headers/separators).
5. **Merge-down** — the chart **being moved** gets a single extra zone: a long bar
   down its **centre** into the one row below, shown only if a chart-row sits
   directly below it. Dropping grows *that chart's own* span **down one row**
   (current rows + 1). Only the moved chart, only downward, only one per dashboard.
6. **Unmerge** — if the chart **being moved is itself merged**, it keeps a drop
   zone on **each row it spans** (its shared borders with neighbours, one per
   row). Dropping there puts it back **single-row in that row** — the span is
   removed. This overrides rule 7 for a merged moved chart.
7. **The moved chart otherwise has no side zones** — neither its own edges nor the
   borders it shares with neighbours (they'd be no-ops).
8. **No overlaps** — zones sit next to each other, never on top.

Rule 3's adopt inserts the chart into every row of the span (sized in the first,
bare in the rest). Rule 5's merge-down adds a bare occurrence in the row below, so
the chart inherits and spans one more row. A source row left empty by a move is
dropped.

A chart is removed via the toolbar's **delete** button, which shows a confirm
dialog and then strips the chart's block plus every layout placement (rows left
empty are dropped). A **header or separator** deletes the same way (confirm
dialog), removing just its one layout line.

The toolbar (move + edit + delete), "+" buttons, modal, and their JS are
**editor-only** and gated so they never appear in a deployed `to_html()` render —
same status as the rest of `web/`.

## Dashboard layout DSL

The `layout:` section is a **flat YAML list**. Each item is one of:

* **Row** — a YAML array. First element is the row height (`"@<units>"`), remaining elements are widget placements (`"<chart_id>:<width>"`, where width is a relative proportion).
* **Header** — a plain string. Rendered as a full-width section title; not part of the layout grid.
* **Separator** — the string `"-"`. A visual divider between sections; no layout semantics.
* **Switch** — a mapping of tab name → layout list: tabs inside the layout (see **Switches**). The one item that nests.

There are no other item kinds.

### Row syntax

```yaml
- ["@<height>", "<chart_id>", "<chart_id>:<width>", ...]
```

* `@<height>` — the row's height in layout units. The rendering engine maps these units to pixels, CSS grid rows, or whatever sizing system it uses.
* `<chart_id>` or `<chart_id>:<width>` — a chart id with an **optional** width. The id MUST exist in the `charts:` section. The width is a **relative proportion** and defaults to `1` when omitted, so `orders` == `orders:1`. `["@40", "a", "b", "c"]` splits the row into equal thirds; `a:1 b:4` is the same 20/80 split as `a:20 b:80`. Widths are rendered as CSS `fr` tracks, so the columns always fill the row exactly.

### Spans (bare-inherit merges)

A chart spans multiple rows by being **sized in one row and repeated bare** (no width) in the row(s) directly below:

```yaml
- ["@40", "orders:3", "status:2"]   # first row sets the sizes
- ["@30", "by_day", "status"]       # `status` bare -> inherits its column, spans down
```

* The **first row of a span group owns the column sizes.** A bare cell equal to the chart directly above inherits that column and extends the span; every **other** cell in a lower row fills the **leftover** width, splitting it among such cells by their own proportions.
* Because a lower row's cells can be finer than the first row's, the grid is the **union** of every row's column edges: a cell covers the fine columns its range spans. This yields both vertical (row) spans and horizontal (column) spans — e.g. `by_day` above stretches across the two columns `orders`/`status` split, while `status` spans both rows.

### Validation rules

* All heights and any **given** widths MUST be greater than zero. Width is optional (defaults to 1); there is **no** sum requirement.
* The first element of a row MUST be a height token (`"@..."`); the rest MUST be widget tokens (`"<id>"` or `"<id>:<width>"`).
* Every chart id referenced in the layout MUST be declared in `charts:`. A chart's `dataset` names a managed dataset, resolved (to Parquet) at render time.
* A chart id MAY appear more than once ONLY as one **contiguous bare-inherit span** — sized once, then bare in the immediately following row(s) with no header/separator between. Repeating an id **with** a width, across a header/separator, skipping a row, or twice in one row is invalid.

### Rendering model

* Rows render top-to-bottom in document order.
* A run of consecutive rows linked by a bare-inherit span renders as one CSS grid whose columns are the union of the rows' edges; unlinked rows render as independent grids.
* Headers and separators sit between rows and do not participate in any grid, and they break a span.
* Rendering is deterministic — the same YAML always produces the same HTML.

### Tabs

The `layout:` section may be either the **flat list** above or a **mapping of
tab name → layout list**. The mapping form splits the page into tabs; each value
is exactly the same layout-list DSL (rows, headers, separators, spans):

```yaml
layout:
  Overview:
    - ["@22", "total", "revenue"]
    - ["@40", "orders:3", "status:2"]
  All orders:
    - ["@50", "orders_long"]
```

* A flat list is the no-tabs form and renders exactly as before — tabs are purely
  additive and backward-compatible.
* A tab is a **section delimiter**: it owns every row from its key down to the
  next tab key. Row ordinals, header indices, and item indices are numbered
  **globally in document order across tabs**, so the same layout rules and the
  editor's line-addressing apply unchanged.
* Each tab must contain at least one layout item (no empty tabs). A chart still
  resolves to exactly **one** placement across the whole dashboard — a span may
  not cross a tab boundary, and a chart id may not repeat in two tabs.
* Only the **active tab** is rendered; switching re-fetches the dashboard so a
  tab's charts load lazily (htmx). Crossfilters are **global** — a click filters
  matching charts in every tab. The active tab rides in hidden state so a
  crossfilter click or an edit keeps the current tab, and in the URL after `#`
  by its name (see **Filter state in the URL**). The tab bar is sticky.
* A tab that holds a chart whose click filters the page is **coloured a
  little** while it is not open — the filter has a place to come from. The
  chart's own cell has a thin accent line at its top. The same is true of a
  switch's tabs, at every level.

Editor gestures (editor-only, gated by `editing`):

* **Add** — the between-rows **"+"** menu always offers a **Tab** item. On a flat
  dashboard the first pick enables tabs by wrapping the whole layout in one tab.
  Once tabbed, a pick splits the current tab at that gap — rows below become the
  new tab, rows above stay in the previous one. Either way the new tab opens a
  **forced rename**: give it a real name, or cancel (Esc / ✕ / blur / keeping the
  default) which **undoes the add**.
* **Rename** — inline, exactly like a header (focus mode, Enter/Esc).
* **Move** — two kinds of drop, once there are two or more tabs:
  * **Swap places** — the tab bar lights a slot before, between and after the
    tabs (none beside the moved tab: dropping there would change nothing).
    Dropping on one moves the tab **with all its rows** to that place — no row
    changes tabs, so this is how to reorder tabs, and it works for the **first
    tab** too. Blank lines between tabs stay between tabs; comments and
    formatting inside a tab move with it (`reorder_tab`).
  * **Move the boundary** — drop the tab into any between-rows slot (reuses the
    between-row strips, like a header/separator move); only the tab's key line
    moves, so the rows that then fall under it become its content. You can
    **switch tabs during the move** (the move stays live, like a cross-tab chart
    move) to reach a row in another tab. Not for the **first tab** — moving its
    boundary would orphan the rows above it, so its strips are hidden while it
    moves.
  A gap is addressed by layout-item index (`k`: above item k, in k's tab) or as
  `after:k` (below item k, still in k's tab) — the end of a tab and the top of
  the next are the same place in the item list but not in the file, where the
  next tab's key sits between them.
* **Delete** — a non-first tab merges its rows into the previous tab; deleting the
  **first** tab dissolves **all** tabs back to a flat list (the confirm lists the
  tabs being removed). The first tab's delete button carries a distinct
  "remove all tabs" icon to signal it flattens the whole dashboard.
* **Move a chart across tabs** — enter move mode on a chart, switch tabs (the move
  stays live), and drop it into the destination tab's zones. A move that empties a
  tab dissolves that tab.

Surgical support lives in `config_edit.py` (`add_first_tab`, `insert_tab`,
`set_tab_text`, `reorder_tab`, `move_tab`, `delete_tab`), each a line edit on the
mapping re-validated through `Dashboard.from_yaml`.

### Switches

A **switch** is tabs inside the layout: a mapping of tab name → layout list,
written as one item of a layout list. It is the tabs' syntax one level down,
at any depth:

```yaml
layout:
  - ["@20", "total"]
  - Revenue:                              # a switch: two tabs
      - ["@40", "revenue_bar:3", "revenue_table:2"]
    Orders:
      - ["@40", "orders_bar"]
      - Table:                            # a switch in a tab
          - ["@30", "orders_table"]
        Pie: []                           # an empty tab
  - ["@40", "status_pie"]
```

* A switch is **full width**, as a header is; it cannot sit beside a chart in
  a row. A tab holds rows, headers, separators and other switches. A tab may
  be **empty** (`Name: []`): the editor adds a tab that way.
* **One mapping, a key for each tab.** Two items `- A:` and `- B:` are two
  switches. A tab name is in its mapping once: a repeated key — of a switch or
  of the dashboard's tabs — fails, as YAML would keep only the last one
  (`dashboard._repeated_tab`, on the node tree of the one parse).
* As with tabs, a chart is in **one place** of the layout, and a span cannot
  cross into a tab. Rows, switches and items are numbered in **document
  order** through every tab, the hidden ones too (`_parse_layout`'s `count`,
  `_SkeletonWalk`), so the editor's numbers match the YAML's lines.
* **Every tab is in the page**, its charts too, and loads when the page
  opens — more queries at the start, and a click on a tab shows it at once.
  A **radio a tab** (`.fireflyer-switch-radio`, first in the switch) says which
  one shows; a tab is the `<label>` of its radio. The rules that show the
  checked tab's pane and mark the tab are made per page, one a tab up to the
  most tabs a switch has (`dashboard.switch_css`) — CSS, no script. The first
  tab is open at the start. A click on a tab also posts `/dashboard/switch`
  (the radio's `change`, `hx-swap="none"`): the page's open tabs come back
  out-of-band (`open_state_html`) and go into the URL after `#`, so a filter
  click and a link keep the tab.
* The tab bar is a smaller copy of the dashboard's, not sticky. When the tabs
  do not fit, they scroll sideways: the wheel, a touchpad, a thin scroll bar.
  In edit mode they wrap, so a tab's tools are not cut off.
* `to_html()` has no server: it holds every tab with the same radios, so its
  tabs work.

Editor gestures (editor-only, gated by `editing`), as the dashboard's tabs:

* **Add** — the between-rows **"+"** menu has **Switch**: the items below the
  gap, in that list, become its first tab (at the end of a list, the tab is
  empty), then a forced rename — cancel undoes the add (`insert_switch`). The
  **+** at the end of a switch's tab bar adds an empty tab, with the same
  forced rename (`add_switch_tab`).
* **Rename**, **move** (in its own bar only: the tab swaps places, rows and all)
  and **delete** — each tab's hover tools. A deleted tab's rows go to the tab
  before it (the first tab's to the tab after it); a switch with one tab left
  goes, and its rows take its place (`set_switch_tab_text`,
  `reorder_switch_tab`, `delete_switch_tab`).
* **A chart moves in and out** in move mode: a click on a switch's tab opens it
  and the move stays; an empty tab has its own "+" strip (gap `in:<item>:<tab>`).
  A tab that a move or a delete **emptied** goes, and a switch with one tab left
  goes too (`_settle_switches`); a tab that was empty before stays.
* Not yet: moving a tab's boundary between rows, as the dashboard's tabs do.

A switch is named by its **layout item** (its `- Name:` line among the
layout's `- ` lines), a tab by its place; each edit rebuilds the switch's
block from its tabs. A gap is `k` (above item k, at its depth), `after:k`
(below item k's whole block), `in:k:t` (into tab t of the switch at item k)
or `end`.

## Complete example

```yaml
name: Orders overview

charts:
  orders_table:
    type: table
    dataset: orders
    title: "Orders"

  status_pie:
    type: pie
    dataset: orders
    title: "Orders by Status"
    column: status

  total_orders:
    type: number
    dataset: orders
    title: "Total orders"

layout:
  - Overview
  - ["@40", "orders_table:60", "status_pie:40"]

  - "-"

  - Detail
  - ["@30", "total_orders:100"]
```

## Implementation guidance

* Parse the YAML once, then validate in three passes: `datasets` → `charts` (resolving dataset refs) → `layout` (resolving chart refs, checking given widths are positive and every repeated id forms one contiguous bare-inherit span). A later pass should never need to look back.
* Classify each layout item by shape: array → row, `"-"` → separator, other string → header, mapping → switch. Reject anything else with the offending index in the error.
* Build each chart by passing the YAML chart config straight into the chart's Python constructor. No registry; a small `type` → constructor lookup in the loader is enough.
* Emit one CSS-grid (or equivalent) block per row; widths become column tracks, height becomes the row track.
* Keep it boring — no plugin system for new item kinds, no templating inside YAML values, no calculated widths, no responsive breakpoints. If the MVP needs more, add it explicitly.

---

# Rendering

Charts generate HTML.

HTML should be simple and easy to inspect.

The exact HTML structure is an implementation detail.

Use PicoCSS-compatible markup whenever possible.

Avoid introducing frontend build tools.

Do not use:

* npm
* webpack
* vite
* tailwind
* bootstrap

SVG may be used for visual charts.

## Server-rendering, htmx-only

Charts are server-rendered. The browser sees HTML, SVG, CSS, and htmx attributes — nothing else. No Alpine, Stimulus, React, Vue, or hand-written JS in chart output. The only `<script>` tag a chart's host page should load is htmx itself.

A dashboard has no script of its own either: a switch's tabs are radios and CSS (see **Switches**), and tabs that do not fit scroll sideways.

Interactivity that needs no server roundtrip (hover, tooltips, row highlight) is built with CSS — `:hover`, `:has()`, attribute selectors, transitions. If a chart needs a piece of dynamic CSS (e.g. one rule per data row), the chart's template generates it inline before the markup. Browsers that support `:has()` are Chrome 105+, Firefox 121+, Safari 15.4+; we do not target older browsers.

Interactivity that needs to re-read data (search, pagination, change of facet) is built with htmx:

* The chart embeds a plain `<form>`, `<input>`, or `<a>` with `hx-get` / `hx-target` / `hx-swap` attributes pointing at its endpoint.
* The endpoint takes the chart's identifying parameters plus display state (e.g. `?q=foo&page=2`) as query params, constructs the chart, and returns an HTML fragment.
* The fragment replaces the chart's outer container in place. No iframe, no full-page navigation.
* **Inside a dashboard the control posts to `/dashboard/cell` instead**, which re-parses the YAML and re-renders that one cell. A standalone endpoint rebuilds a chart from URL params alone, and some of what a chart needs isn't in them — the `calcs:` block above all, so a table's `measures` (and its column calcs) simply vanish on the round trip. Re-rendering the cell also keeps the blast radius to one chart: the bar's grain and legend controls use the same route for that reason. The display state rides in `hx-vals` alongside the chart id (`table_page`, `table_q`, `set_grain`, `legend_page`) and is **ephemeral** — a full re-render resets it, which is the intended trade for not threading it through every request.
* **While a cell loads, the firefly loader shows** (`.fireflyer-loader`: the logo's three columns of fireflies, rising, each a head and a trail of two dots; gold on dark, amber on light, `--ff-firefly`). A cell's placeholder in the skeleton holds one. A drawn cell (`cell.html`) holds a hidden one, `.fireflyer-cell-busy`. htmx marks the element that sent a request with `htmx-request` until the answer comes. If that element is in the cell and its `hx-target` is the cell (`CELL_TARGET`: a table's page or search, a tree's + / −, a grain, a legend page) or the dashboard (`CROSSFILTER_TARGET`: a filter click), `:has()` fades the chart and shows the loader over it. Both wait 150 ms, so a quick answer shows nothing. A request that draws only a part of the filter panel (a value list, the date picker) has another target and changes nothing. There is no script. With reduced motion, the fireflies stand still. `tests/test_dashboard.py` holds the CSS to the two targets.
* **Full screen** (view mode only). A drawn cell (`cell.html`) has a button before its filter badge. A click posts `/dashboard/cell` with `set_full=<cid>`, and the cell comes back drawn over the whole window (`is-full`: `position: fixed`, no script); the same button (`set_full=-`) and Esc (`editor.js`) close it. The state is the page's: hidden inputs `full` (the chart) and `per` (the viewer's rows or bars a page there), written back out-of-band (`full_state_html`) and into the URL (`?full=orders&per=50`), so a page of the chart, a filter click (the dashboard is drawn again) and a link keep it. In full screen a table and a bar chart's category axis get a number field beside the pager (`set_per`): `per` replaces their `pagination` there, is never saved, and goes when full screen closes. `editor.css` shows the button in view mode only — on hover and focus, always on a touch screen and in full screen — with `visibility`, so a hidden one takes no click; another mode closes full screen. `Dashboard.to_html()` output (no server) has no button. Tested in `tests/test_full_screen.py`.

This is reserved for display state intrinsic to the chart (which page, which filter). Anything that changes the chart's *definition* is still a code edit handled by the web editor's execute button.

## Templates

HTML is produced by Jinja2 templates, not by Python f-strings.

* One `chart.html` template inside each chart's folder (e.g. `fireflyer/chart/table/chart.html`).
* Each chart module computes data (Polars work, slice geometry, etc.) and passes it to its template.
* Templates use autoescape so callers cannot inject HTML through CSV values or chart parameters.

Why Jinja2:

* The template reads as HTML, which is what we are producing.
* Autoescape removes scattered manual `html.escape(...)` calls.
* It is a single, well-known dependency. No custom mini-template language.

Anti-patterns to avoid:

* No template inheritance, no `base.html`, no macros, no custom filters until a second chart actually needs them.
* No template registry or loader abstraction. One Jinja `Environment` constructed at module import is enough.

## Styling

CSS is per-chart, not shared. Each chart owns a `chart.css` file alongside its `chart.py` inside the chart's folder (e.g. `chart/table/chart.css`, `chart/pie/chart.css`).

* Each chart's CSS file is read once at module import and injected into that chart's output inside a `<style>` tag.
* Each stylesheet is self-contained — it includes whatever card chrome, title, and chart-specific rules the chart needs. Rules are namespaced under a chart-specific class (e.g. `.fireflyer-table`, `.fireflyer-pie`) so duplicate base rules across charts collide harmlessly when several charts render on the same page.
* No shared base stylesheet, no CSS `@import`, no build step, no preprocessor, no asset pipeline. Edit the `.css` file directly.

The tradeoff is intentional: a small amount of duplicated CSS in exchange for each chart being self-contained and independently removable.

### Theming

Fireflyer ships a **light and a dark palette**. Colors are never hardcoded in rules — they resolve from `--ff-*` CSS custom properties (`--ff-ink`, `--ff-panel`, `--ff-border`, `--ff-accent`, `--ff-muted`, …).

* **Selection is automatic.** With no override, output follows the viewer's OS via `@media (prefers-color-scheme: dark)`.
* **Override with `data-ff-theme="light|dark"`.** The attribute may sit on the element itself or on any ancestor (the dashboard root, or `<html>` in the editor). The explicit-override selectors carry higher specificity than the media block, so a forced theme always beats the OS preference. `Dashboard.to_html(...)` and every chart's `to_html(...)` accept `theme="dark"|"light"`; omitted (or `"auto"`) emits no attribute.
* **The token blocks live per file.** Each `chart.css` and `dashboard.css` carries its own copy of the four token blocks — base (light), `@media` (auto-dark), and two `[data-ff-theme]` overrides (self + ancestor) — scoped to its root class (`.fireflyer-chart` / `.fireflyer-dashboard`). This duplicates the palette values across files, the same deliberate cost as the no-shared-stylesheet rule above. The two palettes must be kept in sync when a token changes.
* **Fixed (theme-independent) elements.** The categorical data palette (pie slices, bar segments, map hex fill) stays constant so a value keeps its color in either mode. The map's basemap is always a light OSM raster, so its hex overlay — accent fill, white separator strokes, dark count labels — is not themed.
* **`color-scheme`** is set on the dark blocks (and the editor `<html>`) so native controls — `<select>` dropdowns, the table's scrollbar — render dark too. It inherits, so a themed dashboard covers its nested charts.
* **Editor.** A topbar **Theme: Auto / Light / Dark** toggle sets `data-ff-theme` on `<html>` (persisted in `localStorage`), theming the editor chrome, the dashboard preview, and every chart at once.

---

# Web Editor

The editor exists only to improve the development experience.

It is not part of the Fireflyer core architecture.

The editor is a temporary development tool.

Purpose:

* write Python code
* execute code
* immediately see generated HTML

Layout:

```text
+-------------------+-------------------+
|                   |                   |
|    Python Code    |   Visualization   |
|                   |                   |
+-------------------+-------------------+
```

Execution is triggered by a button.

No notebook model.

No execution history.

No autosave requirements.

No realtime execution.

---

# Portal mode

Portal mode is an **opt-in** way to store many dashboards in a database and
browse them from a gallery, instead of hand-editing one YAML file. It is an
**owner-approved exception** to the "no persistence / no multiple dashboards"
anti-goal, and — like the editor and the AI assistant — it is **editor-only**,
scoped to `web/`. It is not part of the Fireflyer core. Its login, users and
**groups** (below) are scoped to it too; a cache of data or results stays out of scope.

## Enabling it

Off by default: `python -m fireflyer.web` serves the usual single-dashboard
editor at `/`. Portal mode is switched on by the `FIREFLYER_PORTAL` environment
variable; the `python -m fireflyer.portal` entrypoint sets it, reads runtime
config from `portal.yaml` (title, database url, tls; the environment overrides
the file), and binds `0.0.0.0` for containers. With it on, `/` becomes the gallery.

The entrypoint runs **one process with no reloader**, as a deployment needs.
`FIREFLYER_RELOAD=1` adds the reloader for development (Docker Compose sets
it). The portal **does not start** if `FIREFLYER_PASSWORD` or
`FIREFLYER_SECRET` is not set (`auth.check_portal_env`, at the entrypoint and
when the app loads): their defaults are public. A set value is a choice, even
`admin`. [Deploy the portal](docs/deployment.md) tells how to run it for a
team.

**The image.** The `Dockerfile` has two stages. `portal`, the default, is what
a deployment runs: `.[portal]` only, user `10001`, `python -m fireflyer.portal`.
`dev`, which Docker Compose builds, adds the test tools. Both install the
package editable, because the app reads its starter dashboard from `demo/`
beside the package.

### Health probes

Both are open without a session (`app._OPEN`), because a platform asks them
with no cookie, and a redirect to `/login` would look like an answer.

**No route blocks the event loop.** While the loop waits for one request, every
other request waits too, the probes also. So a route that reads the database,
S3 or a dataset, or hashes a password, is a plain `def`: FastAPI runs it in its
thread pool. A route that must read the form or the body itself gets it from a
dependency (`app._form`, `app._body`), because a plain `def` can't `await`. The
login check's query for each request (`_session_valid`) runs in the thread pool
too. Only five routes are `async def`, and each of them waits on something:
`/healthz` (nothing, so it answers when the pool is full), `/ready`, `/chat`,
and the two below. `tests/test_routes_block_no_loop.py` holds the list.

`POST /dashboard/cell` and the chart form's `POST /chart/config/preview` load,
validate and render on the render workers (`_RENDER_THREADS`,
`app._on_render_thread`), at most `_RENDER_WORKERS` (4) at once. A render waits
on S3 about as much as it computes, so a few renders overlap well. The limit
keeps the memory of the renders in flight bounded, whatever the number of cells
or viewers. On S3 with 2 CPUs, a dashboard of 12 charts took 416 ms with one
worker, 296 ms with two, and no less with more. Polars uses all cores inside a
render. A worker gets a copy of the request's context, with its time zone.

The filter panel's requests (`/filter/fields`, `/filter/edit`,
`/filter/values`) are plain routes, so they don't wait behind the cells. Each
reads the dataset once (`scan.one_render` on `config_edit`'s reads, the chart
forms too) and reads only the dictionary it shows: the field list reads the
dictionaries' details, and checks the viewer's access to each
(`load_all(may_read=, needed=)`). On S3, a date column's fields (the calendar)
took 38 ms, now 10 ms. With 12 cells and 4 calendars at once, `/healthz` took
226 ms, now 11 ms.

- **`/healthz`** answers `{"status": "ok"}` while the process answers. It asks
  nothing else, so a database outage never makes the platform restart the pod.
- **`/ready`** answers 200 when the backends answer within `_READY_SECONDS`
  (3), else 503 `{"status": "unavailable"}`, with no reason: an error can hold
  a host or a credential. It asks the portal's database through a **new**
  connection (`pg.check`: `select 1`, a 2-second connect timeout and statement
  timeout), not the stores' connections, so it never waits behind their work.
  It asks the dataset storage through `DatasetStore.check` →
  `storage.check(store)`: a local folder exists, or a `HeadBucket` on the
  store's own bucket through a second boto3 client with 1-second timeouts and
  one try. `check` is not part of the `ObjectStore` protocol: a store without
  it is taken as ready. The checks run on the probes' own two threads
  (`_PROBE_THREADS`). Each check has its own timeouts, so a check that the
  deadline leaves behind ends soon after, and slow backends cannot add threads.

### The database connection

Each portal store keeps one Postgres connection (`fireflyer/pg.py`,
`pg.connect`). If the connection breaks (a database restart or failover, or a
proxy that closes it), `pg.Connection` opens a new one before the next
statement.

A statement that breaks the connection has an unknown outcome. The statements
run in autocommit: the server can commit a change and then lose the
connection before its reply arrives. Thus only a read (a plain `select`) runs
once more on a new connection. A change is never sent again: `execute` raises
`pg.WriteUnknown`, and the app answers 503 with `{"ok": false, "error": …}`.
The message says that the change is possibly saved, and that the person must
check it before they do it again. The next statement opens a new connection.
An error of the database itself (bad SQL) is not tried again.

### HTTPS

The portal serves **HTTPS by default** — it has logins and passwords — in one of
three ways (`fireflyer.portal.tls_settings`, from `portal.yaml`'s `tls:` and
`FIREFLYER_TLS*`, the environment winning):

- **auto** (the default, for local development): with no certificate given, a
  self-signed one is made on first start for `tls.hosts` (localhost, 127.0.0.1,
  ::1 by default; `FIREFLYER_TLS_HOSTS`) and kept in `tls.dir`
  (`FIREFLYER_TLS_DIR`, `data/tls`; on the compose volume) — an EC P-256 key
  readable by its owner only, valid 397 days (browsers refuse longer), and
  remade a month before it ends or when the hosts change. The browser asks once;
  for no warning, make a locally trusted one with `mkcert` and give it as below.
- **your certificate** — `tls.cert` + `tls.key` (`FIREFLYER_TLS_CERT` / `_KEY`,
  PEM: the full chain and its key), a team's for its own domain; mounted into
  the container (`./certs:/certs:ro` in compose). Then, and only then, **HSTS**
  is sent (`Strict-Transport-Security: max-age=31536000`, `FIREFLYER_HSTS`) —
  never with the local one, where it would follow the browser to every other
  local app.
- **off** (`FIREFLYER_TLS=off`): plain HTTP, for behind a proxy that does TLS
  itself (Caddy, nginx, a load balancer). uvicorn trusts `X-Forwarded-Proto`
  from `FIREFLYER_FORWARDED_ALLOW_IPS` (127.0.0.1 by default; the proxy's
  address, or `*` on a private network), so the app still sees HTTPS.

Whichever way, **the session cookie is `Secure` whenever the request is HTTPS**
(served so, or forwarded so), besides `HttpOnly` and `SameSite=Lax`. Plain HTTP
to an HTTPS port is refused rather than redirected (one port, one protocol).
`FIREFLYER_LISTEN_PORT` sets the port (8000); a number in the older
`FIREFLYER_PORT` works too. Kubernetes sets `FIREFLYER_PORT=tcp://<ip>:<port>`
for a Service named `fireflyer`, so a `tcp://` value there is ignored, not read:
the Service's port can differ from the container's. A port that is not 1–65535
stops the start and names the variable. The single-dashboard editor
(`python -m fireflyer.web`) stays plain HTTP on 127.0.0.1 — no login there.

## It reuses the editor unchanged

The editor is already **stateless**: every edit route (`/execute`,
`/dashboard`, `/chart/config/*`) takes the current YAML text in from the browser
and returns new YAML — nothing is persisted server-side. Portal mode only wraps
this with a persistence and listing layer, so **no existing edit logic changes**.

New routes, all addressing a dashboard by its **group** and its **name** —
unique in its group, and the dashboard's key: `/d/<group>/<name>`. The name is
free text, so it's escaped for the URL (`groups.url_name`: `~`, `/` and `\` as
`~7E` `~2F` `~5C`, a leading dot as `~2E` — routing decodes `%2F` back into `/`
before it matches — then percent-encoded; `groups.from_url` reverses it).

* `GET /` — your own group's dashboards (a redirect to `/d/<group>`); `GET
  /d/{group}` — a group's **table** of dashboards (name, group, author, last
  updated, datasets) with per-row **Clone / Remove** actions (the name opens it)
  and a **+ New dashboard** button. New and Clone each prompt for a name in a
  small modal (native `<dialog>`); Clone also for the group it goes to.
* `POST /d/{group}/new` — create a **blank** dashboard with the given name (a
  valid but empty YAML: no datasets, charts, or layout) and open it.
* `POST /d/{group}/{name}/clone` — copy it under a new name, into a group the
  user may write (form field `group`), and open the copy.
* `GET /d/{group}/{name}` — the normal editor page, seeded with that dashboard's
  stored YAML and given a **Save** button (and a link back to its group) — or,
  for someone who may only read the group, view-only (see **Groups**).
* `POST /d/{group}/{name}/save` — validate and persist the edited YAML; returns
  `{ok, id, url}` — `id` is `<group>/<name>`; a changed `name:` renames the
  dashboard (history and all), and the editor moves to its new `url`
  (`moveTo`: the address, the save URL, the conversation kept in the browser). A
  name another dashboard of the group has is refused.
* `POST /d/{group}/{name}/delete` — remove it (and its version history).
* `GET /d/{group}/{name}/versions` — the dashboard's saved versions, newest
  first (`version`, `created_at`, `author`; no YAML); `…/versions/{n}` — one
  version with its YAML. They feed the editor's compare view (see **Version
  history**); like save and delete, only for whoever may change the group.

## Groups

Every dataset and dashboard lives in a **group**; names are unique only inside
one. Each user has a **personal** group, `_<name>` (the env login's is
`_admin`, whatever `FIREFLYER_USER` says), made with them — an SSO user's on
their first sign-in — and removed with them. An admin makes **shared** groups
(`sales`; no leading `_`). The groups are a `portal_groups` table beside the
roles and users (`RoleStore.groups`, `create_group`, `rename_group`,
`delete_group`; a personal one can't be renamed or removed on its own). Roles,
users and the Access tab stay **global**. URLs carry the group:
`/d/<group>/<name>`, `/datasets/<group>/<name>`; a request's group is its
URL's, or — for the editor's stateless routes — the open dashboard's
(`X-FF-Dashboard`).

**Who writes.** An admin writes every group; anyone else their own (`_can_write`
— a change elsewhere is a 403). Shared groups are an admin's for now:
membership comes later.

**Who reads what** — enforced, not a preview. A viewer reads all of their own
group and, of another's datasets, what a role of theirs is granted there (the
dataset's `permissions:`; one role per dataset, keyed by `(group, dataset)`). An
admin reads everything. Sharing is through roles: a dataset's owner grants it
to an existing role in its access mode; an admin makes the roles and hands them
out. It's applied in **one place**: in portal mode a dashboard is handed a
`_Reader` (`app.py`) as its `datasets` — it resolves a reference from the
dashboard's group, raises `scan.NoAccess` for one the viewer can't read, and
hands back a granted one's `(uri, options, rows)`: `scan.scan` applies `rows`
(the grant's filters, the same filter model as every other) **first**, on every
read — a chart, a filter's value list, a column's types — so nothing reads past
them; one on a column the data lacks reads nothing. The dashboard also gets
`as_role(viewer, grants)`, so a locked chart shows the lock
(`_no_access_html`) and the panel shows the grant's filters as `access` rows.
Every route that renders or reads goes through it (`_dashboard_for`, `_reader`):
`/execute`, `/dashboard`, `/dashboard/cell`, `/filter/*`, `/chart/config/*`,
`/chart/table`, `/chart/map`, `/calcs/form`, `/yaml/assist`, `/chat` — no route
checks access on its own.

* **Lists.** Every group is in the topbar's **group picker** — shared | personal
  behind a switch at its head, one list at a time (`group_picker`,
  `static/group-picker.js`), opening on the shared ones (on the personal ones
  only while there's no shared group; on the list pages only — an opened
  dashboard or dataset shows its group read-only, `group_label`) — a group with
  nothing shared with you greyed. A
  group's lists show **every** dashboard and dataset, with a **Group** column;
  one whose data isn't all shared with you is **inactive** — greyed, at the end
  — and still opens. A dashboard that reads only inline data, or nothing, is
  active for everyone.
* **View-only.** A dashboard you can't write opens to look at: view mode only,
  no Save, no view-as, and **its YAML is never sent** — the page holds none
  (`data-view-only`), `/execute` and the cells render the stored dashboard the
  header names (`_yaml_for`), and the skeleton's hidden `yaml_text` is empty.
  Its versions are a 404. Someone else's **dataset** shows its columns and
  types and the example values its grant lets through, with the distinct
  count of its role (made at build) — no service columns,
  versions, permissions or editing; none at all if it isn't shared.
* **View-as** (a role or a user) is an **admin's** preview; anyone else's
  `role` / `user` is dropped.
* **The assistant** is given the datasets the viewer may read: the group's own,
  then the others, `group:name`.
* **The chart form** names another group's dataset `group:name`; its dataset
  field gets a **group pick** beside the search, starting at the dashboard's
  group (`DatasetParam`, `ParamContext.group`).
* **Clone** into another group rewrites each bare managed reference to
  `<source group>:<name>` (`qualify_refs`), so the copy reads the same data;
  inline data comes along. Anyone who can open a dashboard can clone it into a
  group they write. There's no move.

**Renames and deletes cascade** (`app._cascade`, every group's dashboards, a new
version each): a dataset's rename and a build's column renames
(`rename_dataset_ref`, `rename_column_refs`, both spellings in its own group);
a shared group's rename rewrites every `old:` reference (`rename_group_ref`) and
moves its rows and files. Removing a shared group — on the admins' **Groups**
tab (`/groups`, `/groups/new`, `/groups/{name}/rename|delete`: name, counts,
personal ones locked) — removes what's in it, after a confirm that counts the
other groups' dashboards that will lock; removing a user does the same for
their group.

**Storage.** Dashboards: `(group_name, name)` (above). Datasets: the catalog
keyed by `(group_name, name)` (`SqlCatalog.scoped(group)`), the files under
`groups/<group>/datasets/<name>/` (`DatasetStore.group(name)`, over a
`storage.PrefixedStore`). **Moving in**: on start-up the portal moves
everything from before groups into `_admin` — the rows as their stores open,
the dataset files in `app._move_into_groups`, which also gives a dataset whose
name the rule refuses the nearest one it allows (`datasets.fit_name`), every
dashboard reading it following. Bare references stay as they are.

## Storage model

A dashboard is stored as an **opaque YAML text blob** — the same YAML the editor
already produces — never decomposed into normalized tables. Decomposing it would
break the surgical, comment-preserving block edits `config_edit.py` relies on.
On every write the backend validates the YAML with `Dashboard.from_yaml`; an
invalid dashboard is rejected and nothing is stored.

The dashboard's **name** is its key within its **group** — **unique** there,
like a dataset's, and free text (emoji, Cyrillic, spaces, `:`, even `/`: the URL
escapes what it must) — and is the source-of-truth top-level `name:` key (see **File shape**): the store
re-derives it from the YAML on every save, so renaming is just editing the
`name:` key in the editor, and New/Clone write the modal-provided name into the
YAML (a taken one is refused with 400; the defaults — "Untitled dashboard",
"<name> (copy)" — take the next free "… 2"). There is no separate id: the log,
a link and a person all say the same thing. **Author** is
separate metadata (not in the YAML) — the logged-in user, set once at
create/clone and left untouched by saves. Datasets are **not** in the YAML:
charts reference them by name and they live in the dataset store (see the
**Datasets** section), so a dashboard blob is self-contained layout only.

## Two stores, one schema

The store is `SqlStore` in `fireflyer/web/portal.py`: one small table
(`(group_name, name)` primary key, `author, yaml, created_at, updated_at`;
`dashboard_versions` and `dashboard_uses` keyed by `(group_name, dashboard)`) in
**Postgres** (`psycopg`). A `SqlStore` reads one group's dashboards —
`store.group(name)` gives another's over the same connection, and a new one
reads `_admin`'s; `every()`, `rename_group` and `drop_group` reach all of them.
**Portal mode runs on Postgres only**: `portal.database_url()` reads
`DATABASE_URL` (or `portal.yaml`'s `database_url`) and, without a
`postgresql://` one, stops the portal before it serves anything, saying what to
set. Its dashboards, roles and users, dataset catalog and activity log all live
there. sqlite stays for local mode's roles file and the test suite (in-memory).

Dashboards were once keyed by a UUID and could share a name, and later by name
alone: on open, the store rebuilds such tables keyed by group and name
(`_migrate_ids`, `_migrate_groups`) — everything into the admin's group,
`_admin` — a repeated name made unique ("Sales 2") in its row and YAML, versions
carried over, the uses index rebuilt on first read.

The Postgres driver is an optional `.[portal]` extra and is imported lazily, so
the core install and `pip install -e ".[test]"` never require a database. Store
logic and the gallery HTML are pure functions in `portal.py` (not `app.py`), so
they unit-test without the web stack — the tests use in-memory sqlite and never
touch a live database, the same rule the AI-assistant tests follow.

## What each dashboard reads

The overviews say what's tied to what: the dashboards list links each dashboard's
datasets, the datasets list each dataset's dashboards, and a dataset's page, per
column, the dashboards whose charts read it (its Dashboards column). The delete-guard asks
the same question. Rather than parse every dashboard on every page, the store
keeps an **index**: `Dashboard.uses(yaml)` — `(dataset, column)` pairs from what
the charts declare (**Charts read only the columns they declare**) — written on
create and save, dropped on delete. Per managed dataset there's a `(name, "")`
pair for the dataset itself, then one per column, or `(name, "*")` when a chart
reads every column (a raw table). Inline datasets aren't listed: they're part of
the dashboard, not something it depends on.

* **Portal**: a `dashboard_uses (group_name, dashboard, dataset_group, dataset,
  column_name)` table — a reference split into the dataset's group and name, so
  a dashboard reading another group's dataset is found from either side
  (`store.uses()`: what this group's dashboards read; `store.readers()`: every
  dashboard reading this group's datasets). Each indexed dashboard also has a
  `('', '', '')` row, so a dashboard that reads nothing is told apart from one
  not indexed yet; one from before the index is indexed the first time the index
  is read. Wherever a dependency is shown, another group's item carries a
  `group:` prefix.
* **Local paths mode**: `<FIREFLYER_DATA>/<path>/uses.json`. The dashboard files
  are yours and change outside the app (an edit, a `git pull`), so each entry
  keeps its file's modification time: a changed or new file is indexed again
  when the index is read, a deleted one drops out.

## Version history

Every save is kept as a **version**: an integer counting up from 1 per
dashboard, a **unix timestamp** (`created_at`, seconds — the browser shows it in
the viewer's local time), the **author** who saved it (empty in local mode,
which has no login — the UI then shows no name), and the full YAML. Versions are
whole YAML snapshots, never diffs: the blob stays opaque, and any two versions
compare directly.

* `create` records version 1; `save` records the next one — unless the YAML is
  unchanged from the latest version, so a no-op save adds nothing.
* A dashboard that predates history gets its stored YAML recorded as version 1
  (with its last-updated time and original author) on its next save, so the
  first change always has something to compare against.
* Deleting a dashboard deletes its history.
* Portal stores keep versions in a second table, `dashboard_versions
  (group_name, dashboard, version, yaml, author, created_at)`, keyed by
  `(group_name, dashboard, version)`. Local paths mode keeps them as JSON files — see
  **Local paths mode**.

**Compare.** The editor's **compare** mode (in the mode switch, right after
code) shows a split, side-by-side
diff of two YAMLs, as git tools show one (`web/static/diff-view.js`, built on
the vendored `@codemirror/merge`): changed lines and words highlighted,
unchanged stretches folded, a `+added −removed` count. Each side is picked from
**Now** (the editor's text, unsaved edits included) or any saved version —
`v{n} · {local time} · {author}`. It opens on the most useful pair: the latest
save against unsaved edits, or else the previous version against now. The
sides swap, and the left one can be **restored** into the editor as an ordinary
unsaved edit (undoable; nothing is saved until you save). The single-dashboard
editor, which has no store, compares *now* with the text the page opened with.
The two sides ride in the address bar as `?compare=v3..v5` (*now* with nothing
unsaved is named as the latest version), so a link or a reload opens the same
comparison; with unsaved edits — which no link could show — or no history, the
parameter is dropped, as it is on leaving compare.

**Unsaved work lives in the browser.** Unsaved edits are kept in
`localStorage` (keyed by the dashboard's `<group>/<name>`, or the page path when
there is none)
on every change, together with the saved text they were based on, and dropped
once saved. Reopening the dashboard after the window was closed restores them,
with a short note — which points to compare when the saved dashboard has
changed since (someone else saved, or a file changed on disk). This is the
browser's own state, per viewer and per device; the server stores only saves.

## Datasets tab

The gallery's overview pages lead with a **Dashboards | Datasets | Access**
switch (Access: see below). A
selected dataset is a **detail** page led by a **back button** — no switch, and
its group (or path) shown **read-only** where the list pages have the group
picker or path dropdown (`group_label`; back is the way to another); the
dashboard editor is the same, so the selected-item pages are consistent.
The Datasets tab manages datasets (see the
**Datasets** section above, and **Versions and column mapping**): upload a CSV
(name, description, delimiter) → version 1.0, built in the background; the list
shows each dataset's version, its description under the name, its **size** — the
bytes it keeps: every upload's original once, plus the built Parquet (the exact
count in the tooltip) — and, as its last column, links to the dashboards reading it (the dashboards list likewise
links each dashboard's datasets; one that isn't uploaded shows dashed). A
dataset's page leads with the **columns**, in five modes as the dashboard editor
has its own: **view**, **edit**, **code** (the mapping as YAML, in the same
CodeMirror editor), **compare** (two mapping revisions side by side, with
restore and step older/newer) and **permissions** (the roles that may read it;
see **Permissions**).

### The dataset page

View and edit mode are a **list** of the columns on the left and an
**inspector** of the one picked on the right.

* **The list** starts with the dataset's own entry (its rows and columns, and
  its state: a check when built, a spinner while it builds, a cross with the
  error), then the columns: each one's type icon, its name, its key under it
  when it has a name, its tags, and marks — hidden, no description, empty
  values, the count of dashboards that read it. A dictionary column has the
  book icon and a tree column the tree icon (`dataset_view.column_kinds`), and
  the type filter lists them as their own types.
* **Order.** A–Z by the name shown is the default; the filter menu's
  **Dataset order** shows the mapping's order. Only there, with nothing
  filtered, can edit mode drag a column to another place.
* **Find.** A search (`/`) finds a key or a name. The filter menu (one button)
  has the order, the tags — the column's own, `hidden` and the auto tags, each
  with its count — and the types; a pick shows as a chip under the search. The
  checks in the dataset's entry ("3 columns have no description") set the
  same filter.
* **The inspector** of a column: its name, a chip to copy its key, its type
  (a dictionary's links to the dictionary), its tags, its description, its
  formula (the functions coloured), its **values** and the dashboards that
  read it. Of the dataset: its rows, columns, size and version, its source
  (the upload, or a query's connection), the dashboards that read it and the
  checks.
* **Values** come from the **profile** the build makes of each column
  (`datasets._profile`, kept in the version's `columns[].profile`;
  `DatasetStore.profile`): the count of empty rows (an empty list counts),
  the range of a number or a date, and the 10 most frequent values with their
  counts — kept only when a value is there twice. The inspector shows the
  most frequent ones as bars, a share of the rows each, then the counts. A
  column with neither bars nor a range (or a version built before profiles)
  shows its first values as small labels instead; a click on one shows it
  whole, to select. The number of distinct values is the build's too: no value
  is not counted, a list column counts the distinct items of all its lists
  (`columns[].distinct`; `DatasetStore.distinct`). For each role with filters
  in `permissions:` the build counts the rows that role sees too, kept by its
  filters (`distinct_seen`), so a reader through a role gets their count with
  no read of the data. A reader who can't edit the dataset gets **no
  profile** (it is of all the rows): the first values their grant lets
  through and their count only.
* **A dictionary column shows names.** Its bars and its first values show the
  name of each id, and the id on hover (`#7`), as a chart does; an id the
  dictionary does not have is **Unknown** (`app._lookup_names` →
  `dataset_view.items(names=)`). The page reads only the items of the ids it
  shows (`Dictionary.keys_of`), through the viewer's access: a dictionary they
  can't read keeps its ids. A tree column keeps its ids.
* **The link.** `?column=<key>` opens the page on that column; picking
  another writes it. ↑ / ↓ go to the next column of the list, **E** opens
  edit mode.
* **View mode** is drawn by the server (`web/dataset_view.py`,
  `dataset_view.html`): every inspector is in the page, all but the picked one
  hidden, and `web/static/dataset-view.js` (`ColumnList`) does the picking,
  the search, the filter, the order and the keys — on the editable page and
  on a reader's page. With an unsaved edit, view mode is drawn again for the
  edited mapping (`POST /datasets/<group>/<name>/view`), with the values of
  the version in use.
* **Edit mode** (`dataset-columns.js`) is the same list, drawn from the
  columns being edited, beside a form: the **key** (a rename says what the
  column was and how many dashboards follow), the **name**, the
  **description** (with a count of its characters), the **tags** and the
  **formula**. **Read as** beside the formula wraps the column it reads in
  `to_number()`, `str2dt()`, `to_bool()` or `to_list()`. A moment after a
  change, the formula is **checked** on the upload's first 1000 rows
  (`POST /datasets/<group>/<name>/column/check`, `DatasetStore.preview`): a
  check with the type and a few values, or the error, which marks its column
  in the list and counts in a badge beside Save (a click goes to the first
  one). A `lookup()` of a dictionary that its group does not have is an error
  there, as the build can't see it. The list marks a changed, a new and a
  removed column; a removed one comes back with ↶ until Save. ⌥↓ / ⌥↑ go to
  the next / previous column with the cursor in the same field. The dataset's
  entry holds the settings: a dictionary's row limit, the uploads to keep
  (`history:`) and a query's connection and SQL. Its
**version chip** opens the history,
grouped by upload: a check marks the version in use, a version opens the
comparison, an upload's first version shows the uploaded file's size, the
version in use the built Parquet's (beside its check), and an upload not in
use can be deleted. **What is stored**: the original file of each upload that
the mapping's `history:` keeps, and the
built data of the version in use only — any other version is its upload plus
its mapping (the formulas that transform it), built again when restored. Sizes are recorded as files are written (each
version's `size`, the document's `data_size` for the Parquet); a document from
before them is measured from its files once, on load (`ObjectStore.size`, a
`stat` or an S3 `HEAD`, never a read). A dataset **can't be
removed** while a dashboard of **its own group** references it (the trash shows
the count and lists those dashboards); other groups' dashboards don't hold it —
the confirm lists them, and their charts on it lock. **Renaming cascades** —
every dashboard's references are rewritten, in every group, including ones the
renamer can't otherwise write, a new version each, authored by the renamer
(`rename_dataset_ref()`: a chart's `dataset:` and the `calcs:` key, bare and
qualified). Its address is `/datasets/<group>/<name>`, every sub-route under it.
The
`DatasetStore` (`datasets.py`) sits over an `ObjectStore` (`storage.py`): a
local folder for dev/tests, S3-compatible **Garage** at runtime
(`FIREFLYER_S3_ENDPOINT`, `boto3` in the `.[portal]` extra, imported lazily).
`app.state.datasets` resolves dataset names in the render routes; the store is
unit-tested with a local folder, never a live object store.

### Explore mode

While the AI assistant is on (`CHAT_ENABLED`), the dataset page has one more
mode, **explore** (a magnifying glass, last in the switch). Someone else's
dataset gets a **view | explore** switch. Explore is a chat about the dataset:
a question gets an answer in text, and a chart when a chart answers it.

* **The list stays** on the left, with each column's description on a line
  under its name. A click on a column puts it into the question as a chip.
  The list is the version in use, not an unsaved edit: the charts read it.
* **The first questions** come from the columns (`dataset_view.starters`): a
  number summed by a category (a text column of 2 to 30 values), the rows by
  a date's week, a category's share and the rows that a column leaves empty.
* **The thread is one dashboard.** Its YAML holds every chart of the thread,
  in a row each. A turn posts to `/chat` with `dataset` and the `columns`
  picked: the assistant gets `web/explore.md` on top of its system prompt
  (one new chart in a row of its own at the end, the dataset by its bare
  name, no claim about the rows), and the answer names the charts it added
  and the YAML of each (`chat.cards`: the chart's block and the calcs it
  names).
* **A card is a dashboard cell.** The page draws the thread with
  `/execute?editing=0` (no editor controls) and shows each row after the
  answer that made it: the dashboard is `display: contents`, so its rows are
  items of the thread, and each row's `order` puts it in place
  (`dataset-explore.js` `place`). Its filter button, tooltips and clicks
  work as on a dashboard: a click filters every card of the thread, and the
  page's URL keeps it as `f`. The **Chart | YAML** switch under an answer
  shows its YAML in place of its card.
* **The assistant reads the columns only** (their names, types and
  descriptions), never the rows; the charts read the rows as the viewer's
  access lets them. Every request says the group (`X-FF-Group`), so a bare
  dataset name is the page's dataset.
* **Kept** in the browser (`localStorage`, `ff-explore:<group>/<name>`) for
  seven days after its last message, as the editor's chat is. **＋** starts a
  new thread.
* **A dashboard of the thread**: the dashboard button asks for a name and
  posts the thread's YAML to `/d/<group>/new` (`yaml_text`, and `source`, the
  dataset's group). The dashboard goes to the dataset's group for one who
  writes it, else to the viewer's own group, with its references made
  `group:dataset` (`qualify_refs`). The editor opens on it.

## Access tab

The third list page lists **roles**: a name each (trimmed, unique, required),
its **description** (optional — the small line under the name, as a dashboard's
is, and the role's tooltip wherever it's offered: the view-as picker and a
dataset's permissions), when it last changed, and a **Datasets** column linking
the datasets whose published permissions name it (see **Permissions**). It's the
gallery's usual CRUD — **+** at the head of the table's actions column adds one
(every list page puts its + there; an empty list keeps its header, the + in it,
over a "No … yet" row), a pencil edits its name and
description, the trash removes it (with a confirm) — in the same native
`<dialog>` the dashboards list uses. Routes: `GET /access`, `POST /access/new`,
`POST /access/{name}/rename`, `POST /access/{name}/delete` (the name
URL-encoded); a bad name (empty, taken, holding `/` or `\` or starting with a
dot — it sits in the URL) is a 400, not a redirect.

Roles are kept **in a database** in every mode — a `roles` table keyed by
`name` (`description`, `created_at`, `updated_at`; no UUID — tables from when
roles and users had one are rebuilt by name on open, `RoleStore._migrate_ids`,
reading whichever columns an older table has), through `RoleStore`, which opens its own
connection as the dataset catalog does: the portal's Postgres in portal mode,
and otherwise a local sqlite file,
`<FIREFLYER_DATA>/fireflyer.db`, shared by every path — roles are about who
may see what, not about one folder of dashboards. So the Access tab is on every
list page, in every mode. Datasets name roles **by name**, so renaming a role
rewrites — and removing one drops it from — every dataset's permissions, in
every path: a new mapping version each.

In portal mode the roles table holds one **built-in** role, `admin` (created
when missing): it reads **every dataset in full**, so no dataset's permissions
name it — the permissions form neither lists nor writes it — and its Datasets
cell reads **All**. It can't be renamed or removed: a padlock stands where its
pencil and trash would be, and its row is in the accent colour, as the service
one. Local mode has no built-ins.

## Users tab

Portal mode only — it has a login, so there are people. The fourth list page
lists **users**: a name each (unique, required, and **lowercase latin letters
and digits, a letter first, a dot between two parts** —
`[a-z][a-z0-9]*(\.[a-z0-9]+)*`, so `ann.lee` — since their group, `_<name>`,
carries it; and so it **never changes**: the dialog's name is read-only once
made), an optional **first
name**, **surname** and **email** (shown as the small line under the name —
"Bob Smith · bob@example.com" — as a role's description is; an email needs an
`@`), and the **roles** they hold. **+** adds one, a pencil edits, the trash
removes (with a confirm), in one native `<dialog>` whose roles field is a
**multi-select dropdown with search** — the picked roles as chips, a checkbox
per role in the list under them (`portal.multi_select`, with
`static/multi-select.js`/`.css`: a shared control, for any other multi-pick).
Routes: `GET /users`, `POST /users/new`, `POST /users/{name}/edit`,
`POST /users/{name}/delete` — 404 outside portal mode; a bad name or email, or a
clash, is a 400.

Users live in the roles' database: a `users` table keyed by `name`
(`first_name`, `last_name`, `email`, the password hash, `source`,
`session_key`, `created_at`, `updated_at`) and `user_roles` (`user_name`,
`role_name`) — renaming a role rewrites its holdings, so a renamed role stays
held; a removed one is dropped. Making a user makes their group; **removing a
user removes their group** with every dashboard and dataset in it (the confirm
says so; charts elsewhere on those datasets lock). Users from before the name
rule stop the portal at start-up, listed — renaming someone changes how they
sign in, so that's for an admin to do.

**A user holds at most one role per dataset**, so what they see of a dataset is
one role's filters, never two to choose between. It's checked both ways, against
every path's datasets: saving a user whose roles would both read a dataset is
refused ("carol can't hold admin and viewer: both may read orders"), and so is a
dataset permission change — in the form or the mapping YAML — that would give a
user two roles there. The dialog disables a clashing role first (struck out, its
title saying which role it clashes with, on which dataset). The built-in `admin`
reads every dataset, so it clashes with any role that reads one.

The **login is the built-in admin user** (`FIREFLYER_USER`, default `admin`):
not a row, listed first, holding `admin`, its name reserved; it can't be edited
or removed — a padlock, the accent colour, as the admin role.

**Passwords.** An admin sets a user's password in the same dialog; a user with
one can sign in (a key beside their name in the list), one without can't.
- **Stored as a hash only** — salted **scrypt** (`hashlib`, OWASP's minimum:
  n=2¹⁷, r=8, p=1; a fresh 16-byte salt each time), kept as
  `scrypt$n$r$p$salt$hash` in `users.password_hash` so the cost can rise without
  breaking stored ones. Never the password, never logged, and the hash never
  leaves `RoleStore`: pages only learn `has_password`.
- **Checked in constant time** (`hmac.compare_digest`), and an unknown name or a
  user with no password is hashed against a stand-in, so a miss takes as long as
  a wrong password. Policy: 8–256 characters (the cap keeps refusing cheap),
  checked before anything is saved.
- **Sessions end with the password.** Each user has a random `session_key`,
  rotated when the password is set or removed; the session cookie carries it, and
  the login guard turns away a cookie whose key isn't the user's current one — so
  a new password, a removed one, or deleting the user signs them out everywhere.
- **The form never shows a password back**: the field is always empty
  (`type=password`, `autocomplete=new-password`), with a show/hide toggle; on an
  edit, empty keeps the current one and the trash in the field removes it.
- **Only admins manage users** — the env login, or a user holding `admin`. For
  anyone else the Users and Groups tabs are hidden and their routes, and the
  Access tab's role changes, answer 403. What a signed-in user reads is
  **enforced** — see **Groups → Who reads what**.

## Authentication

Portal mode is gated behind a login (`fireflyer/web/auth.py`). The default is a
single hardcoded user — **admin / admin**, overridable with `FIREFLYER_USER` /
`FIREFLYER_PASSWORD`. This is intentionally minimal; it is *not* hardened
production auth. It exists so the portal isn't wide open, and so richer schemes
have a clean place to plug in. Auth is on whenever portal mode is; local
single-dashboard mode has no login.

The design is built from **two independent seams**, and that separation is the
whole point — it's what makes advanced schemes easy:

1. **Who is allowed in** — the `Authenticator` protocol. Its one method,
   `verify(username, password) -> identity | None`, is the credential check.
   The default is `AnyOf(PasswordAuthenticator, <the portal's users>)`: the
   configured env user first, then the Users tab's people by their stored
   password hash (see **Users tab → Passwords**).
   Swap it for anything — an LDAP bind, a database user table, an API-key
   lookup — by implementing that single method and setting
   `app.state.authenticator`.
2. **How the identity is remembered** — a session in an HMAC-signed cookie
   (`set_session` / `current_user` / `clear_session`), signed with
   `FIREFLYER_SECRET`. It carries the identity and a stored user's session key
   (empty for the env login or an SSO identity). This is completely independent
   of *how* the identity was proven.

A single middleware guard redirects any unauthenticated request to `/login`;
`GET/POST /login`, `POST /logout` and, when single sign-on is on, `GET
/auth/oidc` and its callback are the auth routes. The topbar shows
the signed-in username and a **Log out** button, in both the gallery and the
editor.

### Users from other systems — SSO, LDAP, …

A user has a **source**: `local` (a password kept here) or the name of the
system that proves who they are — `sso`, `ldap`, `google`, whatever the
integration calls itself. **Every session starts in one function,
`app.sign_in(request, response, identity, source="local", **profile)`**: the login form
calls it, and so does any other system once it trusts who someone is. For an
outside source it **provisions** the user (`RoleStore.provision`) — made the
first time with that source, no roles and no password; their `first_name` /
`last_name` / `email` refreshed from `profile` on each sign-in — and hands back
their session key, so they're signed out like anyone else when an admin deletes
them (and come back with no roles if they sign in again). A name a local user,
the admin, or another provider holds is refused: one system can't sign in as
another's user — and so is a name the user-name rule refuses
(`sam@corp`), until a provider names people that way.

Their name and credentials belong to the provider, so the Users tab shows the
provider (an arrow-out-of-a-box beside the name, "Signs in through sso" on
hover), makes the name read-only and offers no password; **roles stay managed
here**, as for anyone. Two ways to plug one in:

1. **A credential check** (LDAP bind, another user table): an `Authenticator`
   with `source = "ldap"` and `verify(username, password) -> identity | None`,
   added to the `AnyOf` in `app.state.authenticator`. The login form does the
   rest — `auth.identify` reports which authenticator accepted, and `sign_in`
   provisions its users as `ldap`.
2. **A redirect flow** (OAuth, SAML, another OIDC provider): a route pair
   **under `/auth/`**, which the login guard leaves open because it runs before
   there's a session — `GET /auth/<provider>` redirects to the IdP, and
   `GET /auth/<provider>/callback` exchanges the code, verifies the token, then
   calls `sign_in(request, response, <identity>, "<provider>", first_name=…, email=…)`.
   Add a button for it to the login page. OpenID Connect is built in this way
   (below).

The guard, logout, `current_user`, the admin checks and every portal route stay
as they are: they only ask "is there a valid session, and whose?", never "how
did you log in?". Token refresh and group-to-role mapping (a provider's groups
could pick the user's roles in `provision`) are left for when they are needed.

### Single sign-on with OpenID Connect

`fireflyer/web/oidc.py`, for Keycloak or any other OpenID Connect provider. It
is on in portal mode when four settings are set, and off when none is
(`oidc.settings`; some but not all stop the portal).

| Setting | Value |
| --- | --- |
| `FIREFLYER_OIDC_ISSUER` | The issuer, for example `https://sso.example.com/realms/team`. Its `/.well-known/openid-configuration` gives the endpoints. |
| `FIREFLYER_OIDC_CLIENT_ID` | The client at the provider. |
| `FIREFLYER_OIDC_CLIENT_SECRET` | The client's secret: a confidential client. |
| `FIREFLYER_OIDC_REDIRECT_URI` | `https://<portal>/auth/oidc/callback`, as registered at the provider. |

The feature is a module of its own. `oidc.routes(sign_in, roles, log, title)`
makes its two routes, and gets what it needs from the app as arguments: the
one way into a session, the role store, the activity log and the page title.
`app.py` adds them with one `include_router` line and sets `app.state.oidc =
oidc.from_env()`; while that is `None`, the routes answer 404. The file does
not import the app, and its tests run it on a bare FastAPI app too.

The login page then shows **Single sign-on** under the form. The flow is the
authorization code flow with PKCE:

1. **`GET /auth/oidc`** (`Provider.start`) sends the browser to the provider's
   authorization endpoint with a random `state`, `nonce` and PKCE challenge
   (S256), and scope `openid profile email`. The three values and the time go
   in a cookie of their own, `ff_oidc` (path `/auth/oidc`, `HttpOnly`,
   `SameSite=Lax`, `Secure` over HTTPS, ten minutes), signed with
   `FIREFLYER_SECRET` and a purpose of its own, so a session cookie can never
   pass for it. The server keeps no state.
2. **`GET /auth/oidc/callback`** (`Provider.finish`) needs that cookie, fresh,
   and the same `state`. It exchanges the code at the token endpoint (the
   client's id and secret as HTTP Basic, the PKCE verifier) and checks the ID
   token with PyJWT: an asymmetric algorithm only (RS, PS or ES — never `none`
   or an HMAC), a key of the provider's JWKS (fetched again once for an unknown
   key id: a rotation), the issuer, the audience (and `azp` when there are
   more), `exp` and `iat` (60 seconds of clock skew), a `sub`, and the
   `nonce`. The user-info endpoint is never asked: nothing unchecked is taken
   as who someone is. The response removes the state cookie either way, and
   the provider takes a code only once, so a callback cannot be replayed.
3. **The user.** `oidc.identity` gives the **subject** — the issuer and `sub`,
   stable and unique — the name wanted (`preferred_username`, else the email's
   first part, else the given name) and the profile (given and family name,
   email). `RoleStore.user_by_subject` finds a user who signed in before; a
   new one gets `RoleStore.free_user_name`: what a user name may hold of the
   wanted name (lowercase latin letters and digits, a letter first, a dot
   between two parts, at most 32: `ann.lee` stays `ann.lee`), with a number
   after it when taken (`ann.lee2`), never the admin's. Then
   `sign_in(..., "oidc", subject=…, **profile)` provisions them with no roles.
   The `users.subject` column binds the name to the subject: `provision`
   refuses a name that holds another subject. A new username at the provider
   is the same user here, and the name never changes.

A failure answers the login page with "Single sign-on failed." (401). The
reason goes to the activity log (`login`, source `oidc`, its `error`), never a
token or a secret. Which people may sign in is set on the provider's client;
what they may read here, the roles an admin gives them. **Log out** ends the
session here, not at the provider: the next **Single sign-on** can come back
at once. The env admin login stays, for the first roles. Tested in
`tests/test_oidc.py` against a fake provider that signs real tokens, and by hand
against Keycloak 26.

## Connections

A dataset's data can come from a **database**, as well as from an uploaded
file. A **connection** is a database with a name: a SQLAlchemy URL
(`postgresql+psycopg://reader@db:5432/sales`, as SQLAlchemy reads it: the
driver is part of the URL, and Fireflyer changes nothing in it), a description and the
**name** of the environment variable that holds its password. A
dataset names its connection **by name only**, as a permission names a role.

**The connection store** (`fireflyer/connections.py`, `ConnectionStore`) keeps
the connections in the same database as roles and users: the portal's
Postgres, or `<FIREFLYER_DATA>/fireflyer.db` in local mode. The table is
`connections (name, description, url, password_env, zone, created_by,
created_at, updated_at)`. **`zone`** is the zone of the database's wall
clock: a query's dates and times with no zone are in it (an IANA name; empty
is UTC; a table from before gets the column, empty). Fireflyer keeps **no
password**:

- **The URL holds no password.** A URL with one (`user:pass@`, or
  `?password=`) is refused.
- **`password_env`** is the name of the variable that holds the password, or
  "" for none. When the connection opens, `ConnectionStore._open` reads the
  value and sets it in a SQLAlchemy `URL` object. The value never goes into a
  URL string, the table, the browser, the activity log or a dataset. A
  rotated password works after the next restart.
- **Allowed variables only** (`connections.allowed_passwords`): `PGPASSWORD`,
  the portal's own, and the names in `FIREFLYER_CONNECTION_PASSWORDS`
  (comma-separated). If an admin could name any variable, they could send
  `FIREFLYER_SECRET` to their own server as a password. The dialog gives a
  pick from the list. A key beside the name shows the variable, red with the
  reason when it gives no password (`password_problem`: not allowed, or not
  set). Opening such a connection fails with the same reason.
- **libpq's own password sources are closed.** For a connection with no
  password, libpq reads `PGPASSWORD` and `~/.pgpass` itself, so it could send
  the portal's password to another server. At start-up,
  `connections.take_libpq_password` removes `PGPASSWORD` from the process
  environment and keeps it in memory, and it sets `PGPASSFILE` to
  `/dev/null`. The portal's own stores get the password in their DSN
  (`?password=`). A password written in `DATABASE_URL` is the portal's
  password, and `PGPASSWORD` gives the same value. Other `PG*` variables stay:
  they hold no secret.
- **Migration.** A table from before (a `secret` column with encrypted
  passwords) loses the column on open. A connection to the portal's own
  database gets `PGPASSWORD`. The others get no variable.

An admin can use each allowed password, and can point a connection to any
host. Limit the outbound network of the portal to the known database servers.

At setup the portal adds one connection, `internal`, to its own database
(`DATABASE_URL` without its password, with the driver it has:
`postgresql+psycopg://`), with `password_env: PGPASSWORD`, for usage analytics
(below). For a read-only user, change its URL to that user and its variable to
one that holds that user's password.

**Fireflyer's own database.** A connection to the portal's own database has
one more table than the database: `dataset_versions` (`group_name, dataset,
version, current, status, author, created_at, rows, size, data_size, error`),
one row for each version of each dataset. Postgres cannot read the datasets'
YAML documents, so the app reads them, and puts the rows in front of the query
as a `with` block over a JSON literal. Nothing is written to the database.
"The own database" is the same kind, server, port and database name as
`DATABASE_URL`, for each user and driver; a host name and its address match
(`ConnectionStore.is_own`).

**Who.** Only an admin manages connections and writes a dataset's `source:`
(`app._may_connect`). Where there is no login (local mode), everyone can.

**The Connections tab** (`/connections`, `portal.render_connections`) lists
each connection: its name and description, its URL (no password), the
datasets that read from it, and its last change. The **+** and the pencil open
one dialog, with the fields or the same as YAML (`name`, `description`, `url`,
`password_env`, `zone`). The plug tests the connection (`select 1`): a check, or the
database's error. A rename changes the `source:` of each dataset that reads
from it (a new mapping version). A connection that a dataset reads from cannot
be removed (409, the datasets listed). Routes: `/connections/new`,
`/connections/{name}/edit|delete|test`.

**A dataset's source** is in its mapping, before `columns:`, so code mode
shows it, compare shows a change to it, and restore brings it back:

```yaml
source:
  connection: internal
  query: |-
    select actor, action from activity
columns:
  ...
```

- **Refresh** (↻ on the dataset page) runs the query and stores the result as
  the next **major**, `raw/<major>.parquet` (`DatasetStore.refresh`). The
  mapping goes forward as it does for an upload. A new column gets the formula
  for its type (below). The build runs in the background. The query runs in
  the request, so its error is the answer.
- **A new dataset from a query**: the **+** of the datasets list opens one
  dialog with a **CSV | SQL** switch (`portal._new_dataset_dialog`,
  `gallery.js` `dsKind`). The switch shows the fields of one kind, disables
  the other's, and sets where the form posts: `/datasets/{group}/new` or
  `/datasets/{group}/new-query` (`DatasetStore.create_query`). Only one who
  may connect gets the switch; anyone else gets the CSV fields only.
- **Edit mode shows the SQL.** Under the columns of a query dataset, edit mode
  shows its connection and its query (`dataset-columns.js` `sqlEditor`). A
  change writes the `source:` block of the mapping, as `column_map.dump`
  writes it; **Save** runs the new query. The page data gives the source and
  the connection names (`render_dataset_detail(sources=)`); without them (not
  an admin) the SQL is read-only. `/mapping/check` also returns the source, so
  the form follows an edit in code mode.
- **The SQL field is a code editor** (`web/static/sql-editor.js`, CodeMirror):
  plain text with line numbers, Tab and Shift-Tab indent, undo, the current
  line lit and brackets matched. It has no SQL grammar: the database checks
  the query. Edit mode makes one with `sqlEditor()`. In the new-dataset dialog
  it sits over the `<textarea data-sql-editor>`, which stays hidden as the
  field the form posts; an empty query stops the submit there.
- **A changed `source:`** in a saved mapping runs the new query: its result is
  the next major (`/datasets/{group}/{ds}/mapping`). The check route
  (`/mapping/check`) asks the database for the columns (`limit 0`).
- **An upload** to a query dataset removes `source:`. The next major is the
  file.
- **Types are found from the result.** The mapping reads every column as text
  (`column_map.as_text`). The first mapping of a query gives each column the
  formula that reads it back as its type (`column_map.typed_formula`): numbers
  `to_number()`, yes / no `to_bool()`, dates `str2dt(…, YYYY-MM-DD)`, times
  `str2dt(…, YYYY-MM-DD HH:mm:ss)` (with `Z` when the time has a zone), lists
  `to_list()`. A date, or a time with no zone, is in the connection's
  **`zone`** (below): `str2dt(day, YYYY-MM-DD[Europe/Kyiv])`. Change the
  formula to change the zone of a column that exists.
- **Errors come from the database.** Fireflyer does not check SQL. It shows the
  first line of the database's error, and the line of the query when the
  driver gives it (`(line 2)`). A failed refresh keeps the data and shows the
  error on the dataset page. The one check of Fireflyer's own: two result
  columns with the same name.
- **No commit.** Fireflyer knows no SQL dialect: SQLAlchemy runs the query and
  never commits it, so a change that the query makes is rolled back when the
  connection closes. To stop a query at the database, give the connection a
  read-only user. There are no limits on rows or time.

The history marks a major from a query with a database icon. A refresh is
manual only: there is no schedule.

### Usage analytics

The portal ships usage analytics in the admin's group `_admin`
(`web/usage/`: each dataset in `datasets/<name>.yaml`, its
`description:`, its `query:` and its `columns:` — each column's `name:` and
`description:`, kept in the dataset's mapping — and the dashboard in
`dashboard.yaml`): a connection `internal` to its own database, and five
datasets on it — `usage_activity`,
`usage_dashboards`, `usage_dataset_reads`, `usage_datasets`, `usage_users` —
and a **Fireflyer Usage** dashboard on them (tabs Activity and Content: active users,
actions by day, the most opened dashboards and the most active users, errors,
dashboards nobody opens, datasets nobody reads, storage by group). The portal
makes them **once**, at start-up, when `_admin` has none of the datasets
(`app._set_up_usage`). After that they are ordinary datasets: an admin can
change their SQL, and an upgrade does not change them. Refresh a dataset to
bring the dashboard up to date. The SQL gives usernames only: no email or
names, no IP address or browser, no password hash or session key.

## Activity log

Portal mode keeps a row per action in its database — the **security audit
trail**, and the data a usage dashboard will read later (no page shows it yet).
`portal.ActivityLog`, an `activity` table beside the others in the portal's
Postgres; local and paths modes log nothing (the class opens in-memory sqlite
for the tests):

| column | |
|---|---|
| `id` | ordering |
| `at` | UTC, ISO text |
| `actor` | the signed-in user; for a login, the name typed |
| `action` | a verb: `login`, `open`, `save`, `move`, `filter`, `refresh`, `test`, … |
| `object_type` | `dashboard` / `dataset` / `role` / `user` / `connection` / `gallery` / empty |
| `object_name` | its name (a dashboard's is its key) |
| `status_code` | the HTTP status that came back — a refusal (400, 401, 403, 409) or a crash (500) is logged too |
| `detail` | JSON: the action's own parameters; for a failed action, `error`: why |
| `ip`, `user_agent` | unmasked |
| `group_name` | the group the thing acted on is in — "" for what's global (roles, users, the login); a log from before groups gets the column, empty |

Indexed on `at`, `(actor, at)` and `(object_type, object_name, at)`. Rows older
than `FIREFLYER_ACTIVITY_DAYS` (default **365**; 0 keeps all) are dropped when
the log opens and then once a day.

**How it's written.** A route says what it did — `app._log(request, action,
object_type, object_name, **detail)` — and the `_activity` middleware writes it
once the response is made, so `status_code` is real. A route that returns
`{ok: false}` with 200 passes `status_code=400` (or 401 for a refused login, 502/503 for the
assistant). A route that never calls `_log` writes nothing. A failed action
records **why** in `detail.error`: the route gives it (`_log(..., error=)`), or
the middleware reads it from the answer — a JSON `error`, or a short plain-text
answer such as "Only an admin manages roles" (`_answer_text`; never an HTML
page). A crash records its exception's message. A row that can't be
written is lost, never the request. **`detail` never holds** a password (a user
row says `password: set` / `cleared`), the session, or a dashboard's whole
YAML — a save records its `version`, whose YAML is in the history; uploads
record the file name and size.

**What's logged.**

* **Auth** — `login` (`source`; 401 when refused), `logout`.
* **Pages** — `open` of a list (`gallery`: dashboards / datasets / access /
  users), a dashboard (its URL's parameters: `role`, `user`, `line`, `compare`…)
  and a dataset.
* **Dashboards** — `create`, `clone` (`source`), `save` (`version`,
  `renamed_from`), `delete`, `versions` / `version` (the compare view).
* **Viewing** — `refresh`: every render (`/execute`: opening, ↻, an edit
  applied, a role picked; `tab`, `filters`, `role`, `user`); `crossfilter`,
  `filter` (the added filters, **with their values**), `unfilter`, `grain`,
  `tab` (`/dashboard`); `page`, `search`, `grain` of one chart
  (`/dashboard/cell` — a render's own per-chart cell loads are its one
  `refresh`, not a row each).
* **Editing** — every editor gesture, with its form: `add_chart`,
  `edit_chart`, `delete_chart`, `move`, `merge`, `new_row`, `resize`,
  `insert`, `move_item`, `delete_item`, `header`, `tab_add`, `tab_insert`,
  `tab_rename`, `tab_move`, `tab_reorder`, `tab_delete`, `calc_save`,
  `calc_delete` (`app._edited` runs and logs them all); `chat` (the `prompt`,
  the `reply`, whether it `changed` the YAML).
* **Browser-only** — `discard`, `mode` (`mode`, `from`), `view_as` (`role` /
  `user`): `editor.js` posts these to `POST /activity` (a beacon; only these
  three are accepted).
* **Datasets** — `upload`, `replace`, `mapping`, `permissions`, `rename`,
  `delete` (409 when a dashboard still uses it), `delete_version`, `versions`,
  `version`, `restore`, and `build` — written when the background build ends,
  as whoever asked for it (500 when it failed).
* **Roles / users / groups** — `create`, `rename` / `edit` (by name,
  `renamed_from`), `delete`.

**Which dashboard.** The editor's routes take YAML, not an id, so `editor.js`
sends the open dashboard on every request it makes — fetch and htmx — as
`X-FF-Dashboard: <group>/<name>` (URL-encoded: a header is Latin-1); without it,
the posted YAML's `name:`. The same header tells those routes which group's
datasets a bare name means. A dataset page's own requests outside its address
(its filter rows) send `X-FF-Group`. The beacon, which can't send headers,
posts `dashboard: <group>/<name>`. Not logged: static files, `/yaml/assist`, and requests that only
build a form or a picker (`/chart/config/form`, `/filter/*`, `/calcs/form`, the
access form's pieces, a dataset's build-status poll).

## Local paths mode (no database)

Portal mode needs a database. **Local paths mode** (`fireflyer/web/paths.py`) is
the *non-portal* way to manage many dashboards + datasets — against your own
filesystem, with **no DB and no login**. It's for the intended local workflow:
you **develop a folder of dashboards on your machine**, then later push them to a
server with the command-line tool / API (both to come). That upload covers
**dashboards only** — datasets are managed on the server side (each environment
owns its own data), and a dashboard just references them by name, so the same
YAML works locally and remotely.

Turn it on with **`FIREFLYER_PATHS`** — a base directory inside the container.
**Each host folder you Docker-map under that base is a switchable "path"** — a
labelled **path dropdown** on the **right** of the topbar of the list pages (the
Dashboards | Datasets | Access switch is on the left of them; a selected
dataset or dashboard leads with just a back button and shows its path
read-only); there is no
filesystem browser and no in-app path management — you add / remove / repoint a
path by **editing the compose volume mappings and restarting** (deliberately the
only mechanism — it keeps the mapping explicit and host-controlled). Unset → `/`
stays the single-dashboard editor; set → `/` and `/datasets` become the same
gallery and editor as portal, minus auth. **A path takes the group's place in
the URL** — `/d/<path>/<name>`, `/datasets/<path>/<name>` — and the dropdown
links there; nothing else of groups applies: paths stay isolated (no `path:`
references), with no users and no access checks. The plain single-dashboard
editor's one group is `local` (`/datasets/local`).

* A path's **dashboards are `<path>/dashboards/*.yaml`** — files you own and
  commit — via `PathDashboardStore`, which mirrors the portal store surface
  (`list/get/create/save/delete` over `DashboardRow`) so **every route is
  store-agnostic**. A dashboard's **id is its filename stem** (slugged from the
  `name:` key, path-traversal guarded).
* A path's **datasets are an isolated blob store per path** at
  `<FIREFLYER_DATA>/<path>/` — Parquet you upload through the web, kept out of
  your dashboard files (they're not part of what you commit or later upload).
* A path's **version history** sits beside its datasets, at
  `<FIREFLYER_DATA>/<path>/history/<id>/<n>.json` (`{version, created_at,
  author, yaml}`) — never in the dashboards folder, which may be your git repo.
  A dashboard file that existed before history gets its on-disk text as
  version 1, timed by the file's modification time, on its next save.
* On first run a **`demo` path is seeded** so the gallery opens on a working
  example: the starter dashboard in `demo/dashboards/`, plus the `orders`
  dataset it references in the demo path's blob store. Seeding is best-effort and
  non-destructive — the dashboard is written only when the path is brand new, so
  it never clobbers your edits.

`app.py` stays mode-agnostic through `_dashboards_in(group)` /
`_datasets_in(group)` and their request-scoped `_dash_store(request)` /
`_dataset_store(request)`: portal → the group's view of the DB store / dataset
store; paths mode → the path's `PathDashboardStore` / per-path blob store.
`paths.py` logic is unit-tested without the web stack (`tests/test_paths.py`).

---

# Testing

Tests are snapshot-based.

Each test contains:

* input CSV
* chart definition
* expected HTML output

Suggested structure:

```text
tests/
├── data/
│   ├── orders.csv
│   └── users.csv
│
├── table/
│   └── snapshots/
│
└── pie/
    └── snapshots/
```

The goal of tests is to verify generated HTML.

---

# Dashboards as code (GitOps)

A dashboard is a plain YAML file — self-contained layout that references datasets
**by name** and carries no data. That makes dashboards **code you can version and
deploy like anything else**, and it's the whole point of local paths mode: you
author a path of dashboards locally (browser editor, AI assistant, or by hand),
keep it in **your own git repo**, and review changes as diffs and pull requests.

The intended deployment path (a command-line tool + API, both to come) lets
anyone build a **GitOps workflow** around that folder:

* **Author** locally in paths mode (`FIREFLYER_PATHS`) and commit the
  `dashboards/*.yaml` to your repo.
* **Validate in CI** — the same `Dashboard.from_yaml` check the editor runs on
  every save is a cheap "does it parse and lay out?" gate for a pull request.
* **Deploy on merge** — the tool pushes the folder's dashboards to a running
  Fireflyer instance (a portal, or any target environment). Each dashboard is
  keyed by its slug/name, so a deploy is an idempotent upsert.

**Datasets are intentionally out of this loop.** They live on the *target*
environment (each server owns its own data — the per-path blob store is the
authoring-side equivalent), and dashboards reference them by name, so the same
YAML deploys unchanged to any environment that already has those datasets. The
deploy tool therefore ships **dashboards only**; data isn't something you commit
or push through this path.

This is deliberately *your* pipeline, not Fireflyer's: the tool provides the
folder format and the upsert, and you wire whatever git host / CI you like around
it.

---

# Project Structure

Suggested MVP structure:

```text
fireflyer/
├── chart/
│   ├── __init__.py
│   ├── table/
│   │   ├── __init__.py
│   │   ├── chart.py
│   │   ├── chart.html
│   │   ├── chart.css
│   │   ├── icon.svg
│   │   └── spec.md
│   └── pie/
│       ├── __init__.py
│       ├── chart.py
│       ├── chart.html
│       ├── chart.css
│       ├── icon.svg
│       └── spec.md
│
├── web/
│   ├── app.py
│   ├── editor.html
│   └── static/
│       ├── editor.css
│       └── editor.js
│
└── tests/
```

Each chart lives in its own folder. The five files (`chart.py`, `chart.html`, `chart.css`, `icon.svg`, `spec.md`) co-locate inside it. No shared `templates/`, `styles/`, or `docs/` subdirectories — the chart folder is the modularity boundary.

`icon.svg` is required: a 16×16-viewBox glyph drawn in `stroke="currentColor"` (so it takes the colour of the text around it), exposed as the chart class's `ICON`. It names the chart type wherever one is shown — the filter panel's source column and the editor's chart-type picker.

The editor's own page is split the same way: markup in `web/editor.html`, styles and script as files in `web/static/`, served at `/static`. That is editor chrome only; chart and dashboard output keep inlining their CSS so a `to_html()` page stands alone.

Keep the structure simple.

Avoid creating:

* service layers
* repositories
* registries
* plugin frameworks
* dependency injection systems

until they are actually needed.

---

# Code Style

Code should be approachable to a reader who has never seen the project before. Every chart module should read top-to-bottom like a story: constants, helpers, then the chart class.

Rules:

* **Small functions.** If a method grows past one screen, lift a piece out into a clearly named helper in the same file. Helpers stay private (`_name`) and live next to the code that uses them — no `utils.py`, no cross-file plumbing.
* **Named locals over dense expressions.** A two-line list comprehension is fine. A four-line one is a helper or a regular `for` loop.
* **Comments explain *why*, not *what*.** Code with clear names already says what it does. Use comments for: geometry, magic numbers tied to another file (e.g. SVG coordinates matching a template's `viewBox`), edge cases, and anything a fresh reader would otherwise have to reverse-engineer.
* **No clever code.** If a one-liner makes the reader stop and think, expand it. Boring is a feature.
* **Delete dead code.** No commented-out blocks, no "kept for later" branches. Git remembers.

If a chart's `to_html` method cannot be skimmed in fifteen seconds, it is too complicated. Simplify before adding features.

---

# Final Rule

If a solution feels overly generic, configurable, extensible, or enterprise-oriented, it is probably not appropriate for the MVP.

Choose the simplest implementation that works.
