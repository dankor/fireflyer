
# Use cases

These use cases show how you'd actually work with Fireflyer, step by step — and
how little it takes to build a dashboard. Each one is a short explanation and a
video of it being done, from a blank page to a finished dashboard.

You can build the same dashboard three ways: click it together, write it as
YAML, or ask the AI. Pick whichever feels easiest and switch at any time —
they all edit the same file.

Every example uses one small sample dataset: a list of orders, each with its
status, amount and day — and whether it was a gift and its tags, so there's a
column of every type to filter.

## Contents

- [Dashboard](#dashboard)
  - [Create a dashboard with UI](#create-a-dashboard-with-ui)
  - [Create a dashboard with code](#create-a-dashboard-with-code)
  - [Create a dashboard with AI](#create-a-dashboard-with-ai)
  - [Edit a chart with UI](#edit-a-chart-with-ui)
  - [Arrange the layout with UI](#arrange-the-layout-with-ui)
  - [Arrange the layout with code](#arrange-the-layout-with-code)
  - [Arrange the layout with AI](#arrange-the-layout-with-ai)
  - [Switch between charts](#switch-between-charts)
  - [Show two dimensions in a heat map](#show-two-dimensions-in-a-heat-map)
  - [Look at a chart in full screen](#look-at-a-chart-in-full-screen)
  - [Compare versions](#compare-versions)
- [Filters](#filters)
  - [Filter with a built-in filter](#filter-with-a-built-in-filter)
  - [Filter with a cross-filter](#filter-with-a-cross-filter)
  - [Filter with a global filter](#filter-with-a-global-filter)
  - [Open with default filters](#open-with-default-filters)
  - [Filter with a role](#filter-with-a-role)
  - [Filter text](#filter-text)
  - [Filter numbers](#filter-numbers)
  - [Filter dates](#filter-dates)
  - [Filter yes / no](#filter-yes--no)
  - [Filter a list](#filter-a-list)
  - [Filter on a period](#filter-on-a-period)
  - [Count the time inside the dates](#count-the-time-inside-the-dates)
  - [Filter on a dictionary level](#filter-on-a-dictionary-level)
  - [Filter a tree](#filter-a-tree)
- [Datasets](#datasets)
  - [Upload a dataset](#upload-a-dataset)
  - [Read a dataset from a database](#read-a-dataset-from-a-database)
  - [Edit columns with UI](#edit-columns-with-ui)
  - [Edit columns with code](#edit-columns-with-code)
  - [Find a column](#find-a-column)
  - [Explore a dataset](#explore-a-dataset)
  - [Name and describe a column](#name-and-describe-a-column)
  - [Compare dataset versions](#compare-dataset-versions)
  - [Set dataset permissions](#set-dataset-permissions)
  - [Make a dictionary](#make-a-dictionary)
  - [Show names from a dictionary](#show-names-from-a-dictionary)
  - [Group a chart by a dictionary level](#group-a-chart-by-a-dictionary-level)
  - [Show a tree of units](#show-a-tree-of-units)
  - [Show two items with one name](#show-two-items-with-one-name)
- [Access](#access)
  - [Add users and their roles](#add-users-and-their-roles)
  - [Sign in with single sign-on](#sign-in-with-single-sign-on)
  - [Share across groups](#share-across-groups)
  - [See how Fireflyer is used](#see-how-fireflyer-is-used)
- [End-to-end](#end-to-end)
  - [Prototype a dashboard with AI and sample data](#prototype-a-dashboard-with-ai-and-sample-data)
  - [Let the AI discover your dataset and build the dashboard](#let-the-ai-discover-your-dataset-and-build-the-dashboard)

## Dashboard

### Create a dashboard with UI

A dashboard is one YAML file: its charts, the calcs they count with, and the
layout. Build it by clicking in the editor, by writing the YAML, or by asking
the assistant — all three edit the same file, so you can switch at any time.

Make a new dashboard, then click the big **+** to add its first chart: pick the
dataset as you type, add a calc that counts the orders, put a pie beside the
table, and save.

![Creating a dashboard from the UI](../media/create-ui.webp)

### Create a dashboard with code

Open **code** mode and write the dashboard as YAML — keys, datasets, columns
and calcs complete as you type — then refresh the preview and save.

```yaml
name: Orders from YAML
description: Orders at a glance
calcs:
  orders:
    n: {agg: count, name: Orders, description: Number of orders}
charts:
  total: {type: number, dataset: orders, calc: n, title: Orders, description: All orders}
  byStatus: {type: pie, dataset: orders, calc: n, column: status, title: By status, description: Orders per status}
  rows: {type: table, dataset: orders, title: Rows, description: Every order}
layout:
  - ["@24", "total", "byStatus"]
  - ["@40", "rows"]
```

![Creating a dashboard from code](../media/create-code.webp)

### Create a dashboard with AI

Open **chat** mode and describe the dashboard you want. The assistant knows
your datasets' columns (never their data), writes the whole YAML, checks it,
and the preview updates at once; keep asking to refine it, then save.

![Creating a dashboard by asking the AI assistant](../media/create-ai.webp)

### Edit a chart with UI

A chart's settings are a form: its type, dataset, title, the columns and calc it
draws, its filters. In **edit** mode, the pencil on a chart opens it, with the
chart beside the form as it would look — at its size on the dashboard, redrawn
as you change anything. A table's columns, measures and sort are lists: drag
a row to reorder it, ✕ to drop it, + to add one, and flip a sort key's arrow
for descending. The preview is the real chart: open its filter
button to read the description, page and search a table, switch a bar's time
grain. Nothing changes on the dashboard until you save, and Cancel leaves it
as it was. Adding a chart works the same way.

![Editing a chart beside its live preview](../media/edit-chart.webp)

### Arrange the layout with UI

Rows have a height, charts a width in their row, and the page can split into
tabs — change any of it by dragging, by editing the `layout:` YAML, or by
asking.

In **edit** mode, pull a row's bottom edge to make it taller and a column's
edge to make it wider; a chart's move button lights blue zones to drop it in.
The **+** between rows adds tabs, and the tab bar reorders them.

![Resizing rows and columns, moving a chart and adding tabs](../media/layout-ui.webp)

### Arrange the layout with code

Jump to `layout:` with its chip in **code** mode and write it: each row is
`["@height", "chart:width", …]`, and a mapping of names to rows makes tabs.

```yaml
layout:
  Summary:
    - ["@35", "byStatus:3", "total:2"]
  Details:
    - ["@44", "rows"]
```

![Rewriting the layout as YAML](../media/layout-code.webp)

### Arrange the layout with AI

Say how it should look in **chat** mode — which charts go together, which is
wider, what goes in which tab — and the assistant rewrites the layout.

![Asking the assistant to rearrange the layout](../media/layout-ai.webp)

### Switch between charts

A **switch** shows one of a few charts in one place: two views of one value,
or related values. It is tabs inside the layout. Only the open tab shows, and
the open tabs stay in the link after `#`. The charts of every tab load with
the page, so a tab opens at once. If the tabs do not fit, scroll them sideways.

In **edit** mode, pick **Switch** in the **+** menu between rows. The rows
below the **+** become its first tab. The **+** at the end of its tabs adds a
tab, and the tools under a tab rename, move or delete it. To move a chart into
a tab, click the chart's move button, click the tab, and then click a blue
zone in it.

In **code** mode, write the tabs as a mapping item of the layout list:

```yaml
layout:
  - ["@20", "total"]
  - Channels:
      - ["@42", "top_channels:55", "channel_pie:45"]
    Statuses:
      - ["@36", "by_status:60", "totals:40"]
```

A tab can hold rows, headers and other switches. If a click in a chart that
you cannot see filters the page, its tab is coloured. The chart has a thin
line at its top.

![Switching tabs, a filtered tab, and a chart moved into a new tab](../media/switch.webp)

### Show two dimensions in a heat map

A **heat map** is a grid: the values of one column down, the values of
another across, and each cell coloured by a calc's value for that pair. The
darker the cell, the bigger the value; the bar under the grid gives the two
ends. A pair with no rows is an empty outline.

```yaml
channel_week:
  type: heat
  dataset: orders
  title: Revenue by channel over time
  y: channel            # the rows
  x: order_day          # the columns: a date, so in time order
  calc: revenue
  sort: [-revenue]      # optional: each axis by its total, the biggest first
  limit: 100            # the most rows, and the most columns
```

A cell shows its share of the cells in the grid, as a pie's slice does. Hover
a cell to read its value and its share. The share shows in the cell only when
the cell is wide enough. If a value is below 0, the cell shows the value. A date buckets to a grain that fits; pick another with the
**A Y Q M W D** buttons under the grid. Click a cell to filter the page on
both its row and its column, or click a row's or a column's name to filter on
that one. When the grid is bigger than the chart, it scrolls, and the names
stay in view.

![A heat map: a cell's value and share, the weeks, then a channel picked](../media/heat.webp)

### Look at a chart in full screen

In view mode, move the pointer over a chart. Click the full-screen button
before its filter badge. The chart then covers the window, and it stays
there when you filter or go to another page of it. The link keeps it, so you
can send a chart in full screen to a person. To close it, click the button
again or press Esc.

In full screen, a table and a bar chart have a number field beside the
pager. Type how many rows or bars a page shows, and press Enter. The number
is yours only: the dashboard does not save it, and it goes when you close
full screen.

A bar chart of many categories (cities, products) shows them one page at a
time, the biggest first. Use **‹ ›** under the bars to go to the next page.
A page measures its bars against the biggest bar of all pages, so the pages
compare. A filter takes the charts back to their first page, but the chart
you clicked keeps its page.

```yaml
by_city:
  type: bar
  dataset: orders
  title: Orders by city
  x: city
  pagination: 20        # bars a page; left out: 30 (20 down); 0: every bar
```

A date axis has no pages: it keeps its scale.

![A chart in full screen, 2 bars a page, the next pages, then a table of 20 rows](../media/full-screen.webp)

### Compare versions

Every save is a version. Edit a chart, save, and open **diff** mode to see the
change line by line — and restore an older version if you need it back.

![Editing a chart and comparing versions](../media/compare-versions.webp)

## Filters

Filters come from four places — built into a chart, a click on another chart,
one you type, a role you're viewing as — and all of them apply at once: a row
has to pass every one. Only clicked values on the same column widen each
other (this slice *or* that one). Nothing a viewer picks is saved: it's yours,
in the page address, so a reload or a link you send opens the same view, and
Back leaves the dashboard rather than stepping through your clicks.

To **type** one, open any chart's badge (the count in its corner) and fill its
bottom row — a column, an operator, values — then **+**; it applies to every
chart with that column. The badge lists every filter on the chart, each led
by where it comes from; a click on a typed one edits it in place, ✕ removes it.
What the row offers follows the column's type, shown by its icon — one section
each below.

### Filter with a built-in filter

A built-in filter is part of the chart itself: add it under
**Filters** in the chart's edit form (or `filters:` in its YAML), and the
chart always shows only those rows — here, every status but cancelled.

![A chart with a built-in filter](../media/filter-builtin.webp)

### Filter with a cross-filter

Click a slice or a bar to filter every other chart on the dashboard; click it
again to clear. The click rides in the page URL, so a link keeps it.

What a click filters on:

| Click | Filters on |
|---|---|
| a pie slice, or its legend row | that value |
| a bar | its value — on a date axis, its whole span (a month, a week…) |
| a stacked bar's segment | both: the bar's value and the series |
| a bar chart's legend row | that series |
| a table row | the row's values — a grouped table's group, a raw table's one record (a list column left out) |
| another value on the same column — a second slice, a bar, in any chart | either of them; a second date span instead narrows to where both hold, so pick one at a time |

A number chart and a map aren't clickable.

![Filtering a dashboard by clicking a chart](../media/filter-cross.webp)

### Filter with a global filter

Open any chart's badge and type a filter in its bottom row — a column, an
operator and values, or a range — and it applies to the whole dashboard.
Edit or remove it from the same row.

![Adding a global filter from a chart's panel](../media/filter-global.webp)

### Open with default filters

A dashboard can open with filters already set: its **defaults**. A link with
no filters opens with them, on every chart with the column. In a chart's
panel a default has a pin. Change or remove it as any global filter. The two
icons at the right of the panel's line remove all filters, or go back to the
defaults.

To set them, go to edit mode: there the global filters *are* the defaults.
Add, change or remove one in a panel, then click **Save**. They are written to
the top-level `filters:` of the YAML:

```yaml
filters:
  - {column: status, op: ni, values: [cancelled]}
  - {column: order_day, op: between, values: [month-1m, now]}   # from the 1st of last month
```

A relative range moves with the clock. The panel shows it as written, with
the days it is now beside it.

![Default filters: removed, back again, and one changed in edit mode](../media/filter-default.webp)

### Filter with a role

Previewing the dashboard as a role (the view-as picker in view mode) adds that
role's filters from each dataset's permissions to every chart; they lead the
badge's list and can't be removed. Pick the role again to see everything. In
portal mode, switch the picker to users to preview what a user sees through
their roles; its search narrows either list.

![Viewing a dashboard as a role](../media/filter-role.webp)

### Filter text

`=` keeps rows with any of the values you tick, `≠` the rest — a search box
narrows a long list of values. Here the orders from two channels, then every
other one: the counts and charts follow each time.

![Filtering text: two channels, then all but them](../media/filter-text.webp)

### Filter numbers

`=` and `≠` take values you tick, as on text; `↔` takes a range — type *from*
and *to*, or drag the slider over the column's values. Both ends are included:
`100–300` keeps an order of exactly 300.

![Filtering numbers: amounts from 100 to 300](../media/filter-number.webp)

### Filter dates

`↔` opens a range on the data's latest month. To change a date filter that
is set, click its row: the range opens.

- Click a **quick option**, such as **Last 7 days**. The range then moves with
  the clock: tomorrow it is tomorrow's last 7 days, also in a link.
- Or click a day on the **left** calendar for the start, and on the **right**
  one for the end. Each calendar has its own arrows, month and year.
- Or type the start and the end: a date (`2026-06-01`), or a relative value
  such as `day-13d` (13 days ago), `month` (the 1st) or `now-24h`.

Both ends are in, to the minute: a start day begins at 00:00 and an end day
stops at 23:59. The days are those of the zone beside the fields. **Auto** is
your zone; if you pick another, the filter and its link keep it. Apply the
range with **+**. A date takes a range only: to filter one day, pick it as
the start and the end.

Every date shows in your time zone. To show every viewer the same days, give
the dashboard a business zone in code mode:

```yaml
zone: Europe/Kyiv
```

A link with `z=America/New_York` in it shows that zone instead.

![Filtering dates: the default range changed to the last 7 days, then to two weeks picked on the calendars](../media/filter-date.webp)

### Filter yes / no

A yes / no column lists its two values: tick the one to keep (`=`) or to leave
out (`≠`). Here only the orders sent as a gift.

![Filtering yes / no: only gifts](../media/filter-yes-no.webp)

### Filter a list

A column read with `to_list()` holds several items per row — an order's tags,
say. `=` keeps a row whose list **contains** any of the items you tick; `≠` one
that contains **none** of them, an empty list included. An item matches whole:
`promo` never matches `promotion`. Here the promo orders, then every other —
the one with no tags too.

![Filtering a list: orders tagged promo, then the rest](../media/filter-list.webp)

### Filter on a period

A period has a start and an end: a hotel stay, a contract, a sprint. Make it
in the dataset's mapping from two columns that hold a date and a time:

```yaml
  check_in: {formula: 'str2dt(check_in, YYYY-MM-DD HH:mm)', service: true}
  check_out: {formula: 'str2dt(check_out, YYYY-MM-DD HH:mm)', service: true}
  stay: {formula: 'to_period(check_in, check_out)', name: Stay}
```

`service: true` hides the two columns, so people see only the period. A row
that ends before it starts stops the build.

Filter a period as you filter dates, with `↔`. The filter keeps every row
whose period **overlaps** the range, not only the rows that start in it. Both
ends are in. A period with no end is still open, and one with no start began
before any date. Here the stays from the 10th to the 12th: a guest who
arrived on the 5th and left on the 10th is there.

A raw table shows a period as `2026-12-08 14:00 – 2026-12-13 11:00`. A bar, a
pie or a heat map can't group by a period.

![Filtering a period: the stays that overlap three days](../media/period.webp)

### Count the time inside the dates

A filter on a period keeps every stay that overlaps the dates. To count only
the time inside the dates, write a calc in code mode:

```yaml
calcs:
  stays:
    stay_time:
      name: Time stayed
      agg: sum
      formula: lesser(filter_value(stay)[1], stay[1]) - greater(filter_value(stay)[0], stay[0])
      format: 0.0<s>
```

- `stay[0]` and `stay[1]` are the start and the end of each stay.
- `filter_value(stay)` is the range of the filters on `stay`: `[0]` is its
  start, `[1]` its end. Every filter that narrows the chart counts: its own,
  the dashboard's, a click on another chart and a role's. If two ranges are
  set, the calc uses the dates that are in both.
- `greater()` and `lesser()` give the later and the earlier date. They ignore
  an empty value, so with no filter on `stay` the calc counts each whole stay,
  and a stay with no end counts to the end of the filter.
- A date minus a date is a number of seconds. The format `0.0<s>` shows it as
  `10d 4h`.

The same formula with no `agg` is a column calc: a table shows the time of
each stay inside the dates. On a column that is not a date, `filter_value()`
gives the values of the filter as text, and `filter_operator()` gives its
operator (`in`, `ni` or `between`).

Here the dashboard opens on the 10th to the 12th. When the dates change to the
14th to the 18th, every chart follows.

![Counting the time inside the dates: the dates changed, every chart follows](../media/filter-value.webp)

### Filter on a dictionary level

A column with a dictionary has a **+** in the list of columns. Click it to see
the levels of the dictionary, then pick one, for example `channel.kind`. The
values are those of the level. The filter keeps the orders whose channel has
one of them.

![Filtering on a dictionary level: only the online channels](../media/filter-level.webp)

### Filter a tree

A tree column (see [Show a tree of units](#show-a-tree-of-units)) shows the
units that are in the data, by name. `=` keeps the rows of a unit and of every
unit under it, for example South with Odesa and Mykolaiv. The table then starts
at South, and the bar shows South. `≠` keeps every row that is not under it.

![Filtering a tree: South and the units under it, then every unit but South](../media/filter-tree.webp)

## Datasets

### Upload a dataset

Upload a CSV under **Datasets** with a name and a description. Its page opens
on the dataset: its rows, columns, size and version, and checks such as
"2 columns have empty values". The columns are in a list on the left. Click a
column to see its values: the most frequent ones as bars, the range of a number
or a date, and how many values and empty rows it has.

![Uploading a dataset](../media/dataset-upload.webp)

### Read a dataset from a database

A dataset can get its data from a SQL query. First, add the database on the
**Connections** tab: a name, a URL and the variable that holds the password.
The URL has no password in it. Fireflyer reads the variable from its
environment each time it opens the connection, and keeps the password nowhere.
The list shows the variables that the portal allows. You can also write the
same fields as YAML. The plug button tests the connection: it shows a check,
or a cross and the error of the database. You can change or remove each
connection.

To let a connection use a password, set the password in a variable of the
portal, for example `WAREHOUSE_PASSWORD`. Then add its name to
`FIREFLYER_CONNECTION_PASSWORDS` (names with commas between them).
`PGPASSWORD` is the portal's own password and is always on the list.

Then, on **Datasets**, click **+** and select **SQL**. Give the dataset a
name, select the connection and write the query. Fireflyer runs the query and
finds the type of each column, for example a number or yes / no. The query is
in the dataset's YAML, under `source:`. To change it, use **edit** mode: the
connection and the query are in the dataset's entry, at the top of the list. To get new data, click
**Refresh** (↻).
Each refresh is the next version. If the query is wrong, you see the error
from the database and the line of the query.

Only an admin can add connections and write queries.

![Adding a connection, then a dataset from a query on it](../media/dataset-query.webp)

### Edit columns with UI

Every column is a formula over the file you uploaded, so you can fix it without
touching the file. In **edit** mode, click a column and change its formula. To
read a column as another type, click **Read as** beside the formula. It writes
`to_number()`, `str2dt()`, `to_bool()` or `to_list()` for you. `to_list()`
reads `["a", "b"]`, `{a,b}` or `a, b`; filter a list on what it contains.

A moment after a change, the form checks the formula on the first 1000 rows.
It shows the type and a few values, or the error. A badge beside **Save**
counts the columns with an error. To hide a column from dashboards, give it the
tag `hidden`. The list marks the columns that you changed, added or removed.
Saving builds the next version (1.1 → 1.2).

![Editing a dataset's columns in the form](../media/dataset-edit.webp)

### Edit columns with code

The same columns as YAML in **code** mode: each one a name and a formula. Add
a line and you have a new computed column.

```yaml
  amount_cents:
    formula: to_number(amount) * 100
```

![Adding a computed column as YAML](../media/dataset-code.webp)

### Find a column

The list shows the columns A–Z by their names. To find one, type a part of
its key or name in the search (`/`). The filter button gives:

- **Dataset order**: the order of the columns in the dataset. Only in this
  order can you drag a column to another place in **edit** mode.
- **Tags**: the tags of the columns, and the tags that Fireflyer gives:
  no description, not used, empty values.
- **Types**: number, text, date / time, dictionary and the other types.

Each pick shows as a chip under the search. The link keeps the column that
you picked (`?column=amount`). ↑ and ↓ go to the next column, and **E** opens
edit mode.

To give a column a tag, type it in the **Tags** field in **edit** mode and
press Enter. The field offers the tags of the group's other datasets. ⌥↓ goes
to the next column with the cursor in the same field, so you can tag a few
columns quickly. A tag changes no data, so saving needs no build.

```yaml
  unit_price:
    formula: to_number(unit_price)
    tags: [money]
```

![Finding the numbers, then tagging two of them money](../media/column-tags.webp)

### Explore a dataset

Ask a question about a dataset, and get the answer as a chart. Explore mode
is on while the AI assistant is on.

1. Open the dataset and click **explore** (the magnifying glass) in the mode
   switch.
2. Click a column in the list to put it into your question, or click one of
   the first questions. They come from the columns.
3. Type your question and press Enter.

The assistant answers in text. When a chart answers the question, the chart
shows under the answer. It is a dashboard card: its filter button, tooltips
and clicks work as on a dashboard. A click on a bar filters every chart of the
thread. **Chart | YAML** under an answer shows the chart's YAML.

The assistant reads the names, types and descriptions of the columns, never
the rows. Each column's description shows under its name in the list, so you
can see what to ask about.

The browser keeps the thread for seven days. **＋** starts a new thread. The
dashboard button makes a dashboard of the thread, under the name that you
give.

![Asking about orders: revenue by channel, then orders by week, and a click on a week filters both](../media/explore.webp)

### Name and describe a column

A column key such as `net_amount` is for code. Give the column a name that
people read, and a description that says what it means. In **edit** mode,
type them in the **Name** and the **Description** fields. The list then shows
the name, with the key under it.
Saving makes the next version at once: a name needs no build.

```yaml
  channel:
    formula: channel
    name: Sales channel
    description: Where the customer placed the order.
```

Charts show the name in place of the key: a table's header, the bar, pie and
heat tooltips, and the filters. The description shows on hover. The column
pickers show the key, then the name, and a search finds either. The assistant
reads the descriptions too, so it can choose the correct column.

![Naming a column, then its name and description on a table's header](../media/column-names.webp)

### Compare dataset versions

Every saved change is a version. **compare** shows two side by side; the
arrows step back and forth through them, and restore brings an old one back.
The version chip lists them by upload, each upload with its file's size; the
datasets list shows what each dataset keeps in all.

A dataset keeps only the upload in use. When a new upload or refresh is in
use, the older uploads and their versions are deleted. To keep more, open
**edit** mode, click the dataset's entry at the top of the list, and type a
number in **Uploads to keep**. For
example, 2 keeps two uploads before the one in use. The number is in the
dataset's YAML as `history:`, so a change is the next version.

![Comparing versions of a dataset](../media/dataset-compare.webp)

### Set dataset permissions

In **permissions**, list the roles that may read the dataset: all of it
(**Full**), or only the rows their filters let through. **Rows** shows how
many each role will see.

![Giving a role filtered access to a dataset](../media/dataset-permissions.webp)

### Make a dictionary

A dictionary gives each item an `id`, a `name` and other columns, its levels.
For example, a dictionary of the sales channels gives each channel its name
and its `kind`, online or offline. The orders then keep only the ids, and
charts show the names. A new name in the dictionary changes no other dataset.

On **Datasets**, click **+** and set **Type** to the dictionary (the book).
The file must have an `id` and a `name` column. Every column stays text, and
each `id` must be there once. Two items can have the same name. If the file breaks a rule, Fireflyer refuses it
and tells you why. To make an older dataset a dictionary, click the icon before
its name in **edit** mode. A dictionary has at most 100 000 rows. To change
this, use the **Row limit** field in the dataset's entry in **edit** mode: its
arrows multiply or divide it by 10.

![Making a dictionary of the sales channels](../media/dictionary-create.webp)

### Show names from a dictionary

Open the dataset that has the ids, for example `orders`. In **edit** mode, set
the formula of its column to `lookup(channel, channels)` and click **Save**.
The check under the formula says "dictionary". After the build, the column has
the book icon, and its type chip is a link to the dictionary. Pie, bar
and table charts on `channel` now show the names. The ids that the dictionary
doesn't have show as one item, **Unknown**. A filter on `channel` lists the
names and keeps the ids. On the page of the dataset, the values of the
column show the names too. Move the pointer on a name to see its id.

For inline data, write the lookup as a calc of the dashboard:
`channel: {formula: 'lookup(channel, channels)'}`.

![Showing the names of the channels in place of their ids](../media/dictionary-lookup.webp)

### Group a chart by a dictionary level

A chart can group by a level too: a table's columns, a pie's column, a bar's
`x` or `y`. In the chart form, click the **+** beside a column with a
dictionary, then pick a level, for example `product.group_name`. Or write it
in code mode:

```yaml
columns: [product.group_name]
measures: [orders]
```

Each row counts under its product's group. A product that is not in the
dictionary, or that has no group, counts under **Unknown**. A click on a group
filters the other charts on it.

![Grouping by a dictionary level: the pie by the kind of channel, then the online channels](../media/group-level.webp)

### Show a tree of units

A company has units in a tree: Company, then North, South and West, then the
offices under each. Each sale keeps a list of unit ids, from its own unit to
the root: `5;2;1` is Kyiv, under North, under Company. Set the formula of its
column to `lookup(to_list(unit_ids, ;), units)`. The column is now a **tree
column**. Nobody sees the list itself.

If the dictionary keeps the list for each unit, keep only the unit's id in the
sale, and name the list column of the dictionary:
`lookup(unit_id, units, path)`. Then a unit that moves takes its old sales with
it. With the list in the sale, old sales keep the tree as it was.

A table with the tree column starts with **All**, and the root under it. Click
**+** to see the units one level down. Each row adds up all the rows under
it. The sales of a unit itself, for example of the North office, show as
"(North)" under North, so the units under North add up to North. To
see one unit and the units under it, filter on the tree column: the table then
starts at that unit. A click on a unit filters the other charts to it and to all the
units under it, and the tree stays open. The page address keeps what is open,
so a link opens the same tree. A bar or a pie shows one item for each unit that a filter
picks, or the root when no filter picks one. The values of a filter are the
units that are in the data.

![Opening the tree of units, then filtering the bar to Kyiv and West](../media/tree.webp)

### Show two items with one name

The id is the item, not the name. For example, West and South each have an
office "Mykolaiv". The charts show two items "Mykolaiv", each with its own
numbers. To see which is which, put the pointer on the item: the tooltip shows
its id, for example `#8`. A filter on the column lists both, each with its id as its
tooltip, and keeps only the one you pick.

![Two offices "Mykolaiv" in the tree, each with its own id](../media/same-name.webp)

## Access

### Add users and their roles

In portal mode, **Users** lists the people: a user name, optionally a first
name, surname and email, a password to sign in with, and the roles they hold —
picked from a searchable dropdown. A user holds at most one role per dataset, so a role that would read
a dataset another of theirs reads is struck out. The admin user (your login)
and the `admin` role, which reads everything, are built in and locked.

![Adding a user and their roles, then viewing the dashboard as them](../media/users-roles.webp)

### Sign in with single sign-on

If the portal is connected to a sign-in provider, such as Keycloak, the login
page shows **Single sign-on**. Click it and sign in at the provider. Then you
come back to the portal, signed in.

The first time, the portal adds you as a user, with a group of your own and
no roles. Your user name comes from your username at the provider, for
for example `ann.lee`. An admin gives you roles on **Users**, as for
other users. You keep the same user if your username at the provider changes.
To connect a provider, see [Deploy the portal](deployment.md#single-sign-on).

![Signing in through Keycloak, then landing in your own group](../media/sso.webp)

### Share across groups

Everyone works in a group of their own, and an admin can add shared ones; the
group picker in the top right switches between them. Another group's dashboards
and datasets are listed too, greyed where nothing is shared with you. When its
owner grants a dataset to one of your roles, you see that data — only the rows
the grant lets through — and can open their dashboard to look at it. Clone it
into your own group to make it yours: the copy keeps reading their data, now
named `_alice:orders`.

![Opening another group's shared dashboard and cloning it into your own](../media/groups.webp)

### See how Fireflyer is used

The portal has a **Fireflyer Usage** dashboard in the `_admin` group. It reads
Fireflyer's own database through the `internal` connection. The
**Activity** tab shows the active users, the actions by day, the most opened
dashboards and the errors, each with its message. The **Content** tab shows the dashboards that
nobody opens, the datasets that no dashboard reads, and the storage of each
group.

The data is in the five `usage_*` datasets. To update the dashboard, refresh
them. You can change their SQL as for all datasets. The data shows usernames
only, and no other personal data.

![The Fireflyer Usage dashboard: activity, then content](../media/usage.webp)

## End-to-end

### Prototype a dashboard with AI and sample data

Have an idea but no data yet? Describe the dashboard you want and ask the AI to
make up realistic sample data for it. It writes a small dataset into the
dashboard itself and builds the charts on top, so you can try the idea in a
minute and swap in real data later.

![Prototyping a dashboard on made-up data with the AI](../media/e2e-prototype.webp)

### Let the AI discover your dataset and build the dashboard

Upload your CSV, start a new dashboard and ask the AI to analyze the dataset
and build a dashboard for it. It sees your columns (never your data), picks the
totals, trends and breakdowns worth showing, and lays them out — ready to save,
or to refine by asking again.

![Uploading a CSV and having the AI build the dashboard](../media/e2e-upload-and-build.webp)
