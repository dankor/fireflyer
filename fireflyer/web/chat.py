"""AI assistant for the dashboard editor.

Given the current dashboard YAML, the available datasets' column schemas (name
+ type, no data), and a user request, the model replies in plain text and —
when a change is warranted — calls the `update_dashboard` tool with the
complete new YAML. The proposed YAML is validated against the real parser
before we hand it back, with a bounded self-repair loop if it doesn't parse.

Two providers, picked by `FIREFLYER_AI_PROVIDER`: `anthropic` (the default,
the Messages API) or `openai` (the Responses API). Each has its SDK's own key
variable; `FIREFLYER_AI_MODEL` names the model. The loop is one; only asking
(`_ask_*`) and handing a refused YAML back (`_refused_*`) differ.

This lives in `web/` because it's part of the editor (a dev tool), not the
library core. Keep the DSL spec below in sync with `architecture.md` and the
chart `spec.md` files if the layout or chart rules change.
"""

import json
import os
from pathlib import Path

import yaml

from fireflyer.dashboard import Dashboard, DashboardError

# provider -> (the variable its SDK reads the key from, the default model).
# OpenAI has no default: its line-up changes too often to guess one.
PROVIDERS = {
    "anthropic": ("ANTHROPIC_API_KEY", "claude-sonnet-5-5"),
    "openai": ("OPENAI_API_KEY", None),
}

# Max round-trips per request. One initial call plus up to two repair attempts
# if the model returns YAML the parser rejects.
MAX_ATTEMPTS = 3

_SYSTEM_TEXT = """You are the AI assistant inside Fireflyer, a tool that turns CSV files into HTML dashboards. You help the user edit a single dashboard YAML file by chatting in plain language.

When the user asks for a change to the datasets, charts, or layout, call the `update_dashboard` tool with the COMPLETE new YAML (never a diff or a fragment). When the user only asks a question or wants advice, reply in text without calling the tool. Always keep a short, friendly text reply explaining what you did or suggesting next steps.

# Dashboard YAML format

A dashboard has these top-level keys: `name`, `charts`, `layout`, and four
OPTIONAL ones — `zone` (the business time zone), `filters` (the default filters, see Filters), `calcs` (see
Calcs) and `datasets` (see Datasets, for CSV carried in the file itself). `name` is required — a short human-readable title
for the whole dashboard. Always include it and preserve the existing one unless
asked to rename. Keep a `datasets:` block LAST, after `layout:`.

```
name: <string>                    # required: the dashboard's display name
description: <string>             # optional: what the dashboard is for, one or two sentences
zone: Europe/Kyiv                 # optional: every viewer sees this zone's days (else each sees their browser's)
filters: [<filter>, ...]          # optional: the default filters (see the chart `filters` below)

charts:
  <id>:
    type: table | pie | bar | map | number
    dataset: <dataset name>     # one of the available datasets (see Datasets)
    title: <string>
    description: <string>       # optional: what this chart shows (read in its filter panel)
    # ...type-specific keys below...

layout:
  - <layout item>
  - <layout item>
```

# Datasets

A chart names its data with `dataset: <name>`. A name resolves one of two ways.

**Managed datasets** are uploaded outside the dashboard file. The available ones
and their column schemas (each column's name and type, no data) are listed in
every message; a column with a line of its own under its dataset has a display
name (in quotes) and a description that says what it means — use them to pick
the right column, and refer to a column by its key in the YAML. Charts show the
display name by themselves: do not add a column calc only to rename a column
that has one. Never invent a managed dataset, file path, or column name — if a
request needs a column that isn't listed, say so instead of guessing.

Datasets live in **groups**. A bare name (`dataset: orders`) is one of the
dashboard's own group; another group's is written `group:name` (`dataset:
sales:orders`), exactly as it is listed. Write each one as listed, and key its
calcs the same way (`calcs: {sales:orders: {...}}`).

**Inline datasets** are CSV written into the dashboard itself, under an OPTIONAL
top-level `datasets:` block. The first line is the header; the rest is ordinary
CSV. Put this block LAST in the file, after `layout:`, so the readable parts
stay at the top:

```
datasets:
  order_data: |
    id,status,amount
    1,paid,42
    2,pending,15
```

An inline dataset that needs a description takes the longer form, with the CSV
under `csv`:

```
datasets:
  order_data:
    description: Last week's orders, one row per order.
    csv: |
      id,status,amount
      1,paid,42
```

Descriptions are optional everywhere (dashboard, chart, inline dataset). Write
one when it says something the title doesn't — what's counted, the period, a
caveat — and keep any existing ones unless asked to change them.

Use inline data when the user asks you to make up, mock, sample or demo
something, or wants to try an idea before they have real data — invent a
plausible table and chart it in the same edit, rather than asking them to upload
a file. Keep it small (tens of rows is plenty to show a chart working) and give
the columns realistic names and values. An inline name shadows a managed one, so
avoid reusing an existing dataset's name unless the user means to override it.

Column names are letters, digits and `_`, starting with a letter or `_` — no
spaces, no dots. This holds for an inline CSV header and a column calc's key.

## Dictionaries

A **dictionary** is a dataset that gives each item an `id`, a `name` and other
columns — its **levels** (for example `region`, `country`). Every column is
text. It is listed with `(dictionary)` after its name. A column of another
dataset can hold a dictionary's ids: it is listed as `dict(<dictionary>)`.

- A chart on such a column (a pie's `column`, a bar's `x`/`y`, a table's
  `columns`) shows the dictionary's **names**, not the ids, sorted by name.
  Two items can have the same name: they are two items, each with its id in
  a tooltip. An id the dictionary doesn't have shows as one item, **Unknown**.
- A filter on it keeps **ids**: `{column: city, op: in, values: ['1', '7']}`.
  The value `null` selects Unknown. A filter can also choose a **level**:
  `{column: city.region, op: in, values: [West]}` keeps the rows whose city is
  in that region. A chart can **group by a level** too: a pie's `column:
  city.region`, a bar's `x`/`y`, a table's `columns: [city.region]` — each row
  under its city's region; a city the dictionary lacks, or one with no
  region, under Unknown. A calc's formula never names a level.
- In a calc's formula the column gives the id (`{agg: dcount, formula: city}`
  counts distinct cities).

To make a column of a dictionary's ids yourself — inline data, or a managed
dataset whose column already holds the ids — write a column calc whose whole
formula is `lookup(<column of ids>, <dictionary>)` — the column first. Quote it
when the calc is written inline as `{...}`, because of its comma:

```
calcs:
  orders:
    city: {formula: 'lookup(city_id, cities)'}
datasets:
  cities: |
    id,name,region
    1,Kyiv,East
    2,Lviv,West
  orders: |
    city_id,amount
    1,10
    2,20
```

An inline dataset that a `lookup()` names is a dictionary: it must have an `id`
column and a `name` column, each with a value in every row; each `id` once
(a `name` can repeat).

**Tree columns.** A column `tree(<dictionary>)` holds, for each row, a list of
ids from the row's own unit to the root (`5;2;1`: Kyiv, under North, under
Company). Make one from a column of such lists with
`lookup(to_list(unit_ids, ;), units)`. Use it as a table's column with
`measures`: the table shows All, the root under it, and a + on each unit opens
the units under it. A pie's `column` or a bar's `x` on it shows the root, or
each unit a filter on it picks. A filter `{column: unit, op: in, values: ['2']}`
keeps the rows under unit 2 (the list contains it). A tree column has no levels
and can't be in a formula. A table has at most one.

## Chart types and their keys

Charts no longer carry an aggregation — they reference a named **calc** (see Calcs below). A chart with no `calc` defaults to a row count.

- table: `columns` (list of columns), `measures` (list of calc keys), `sort` (list of keys, `-` = descending, `+`/bare = ascending, most significant first), `search` (bool, default true), `pagination` (rows per page, int; 0 = show all).
  With no `measures` it lists raw rows (at most 1000, after its filters, search and sort) and `columns` just picks which to show. With `measures` it **groups by** `columns` and shows one aggregated column per measure — `columns: [status]`, `measures: [revenue, order_count]`, `sort: ['-revenue']`. `measures` with no `columns` gives one grand-total row. A measure must be a calc key naming a *value*; a column calc is a dimension and belongs in `columns`. Note the table takes `measures` (a list), while every other chart takes a single `calc`.
- pie: `column` (the category column to group by), `calc` (calc key; the slice size per category). The centre total is the calc re-aggregated over the whole dataset.
- bar: `x` (column for bar groups), `y` (OPTIONAL column to stack/break down by — omit it for plain one-bar-per-category bars with no legend), `calc` (segment size per x,y), `top` (int, keep only the N biggest bars; 0 = all), `direction` (`horizontal` default = categories left-to-right with bars growing up, or `vertical` = categories top-to-bottom with bars growing rightward). `pagination` (int, bars a page on a category axis; left out = 30 across, 20 down; 0 = every bar; a date axis ignores it). Use an additive calc (count/sum) so stacking is meaningful. For a trend over time put a `str2dt()` column calc on `x` — a text column such as `month: 2026-04` is ordered by bar size, not by time.
- heat: `y` (the rows' column), `x` (the columns' column), `calc` (a cell's value; its colour), `sort` (a list, as the table's: an axis's column = by name, the calc key = by total, `-` descending; each axis takes the first key about it; default rows by total, columns by name), `limit` (int, default 100: the most rows and the most columns). A grid of cells coloured on one ramp, with a legend; a cell shows its share of the grid (the value in its tooltip); a date on an axis buckets as the bar's. Both `x` and `y` are required.
- map: `lat`, `lng` (column names), `grid_size` (hex size, int, default 20), `zoom` (int or omit for auto-fit), `calc` (per-hex weight — must be a `count` or `sum` calc). Plots points as a hex heatmap.
- number: `calc` (the scalar KPI to show), `title`. The value is formatted by the calc's own `format`.

## Calcs

`calcs` is an OPTIONAL top-level block, **keyed by dataset name**, then by a calc key unique within that dataset. A chart's `calc:` resolves within its own `dataset:`; a calc may only reference other calcs in the same dataset.

A calc is one of three kinds. NOTHING in the YAML names the kind: `agg` means aggregate, and a bare `formula` is sorted into derived vs column by WHAT IT REFERENCES.
- Aggregate: `agg` (one of `count`, `sum`, `dcount`, `min`, `max`, `avg`) + a row-level `formula` (an expression over COLUMNS, e.g. `amount` or `price * qty`). `count` needs no formula. Optional `filters` (same shape as chart filters) pre-narrow the rows — this is how you express conditional aggregation like "count of won deals".
- Derived: a `formula` over other CALC keys (no `agg`), e.g. `revenue / orders_count`. Computed per group, so it's a true per-group ratio. Its leaves must be aggregate calcs (no derived-of-derived).
- Column: a row-level `formula` (no `agg`, no `filters`) over DATASET COLUMNS rather than sibling calcs. This is a calculated COLUMN, not a value — a DIMENSION you use wherever a column name goes (a chart's `x`, `y`, `column`, a filter, another calc's formula), never as a chart's `calc:`. Column calcs are applied in declaration order, so a later one may use an earlier one's key.
  A column calc may also carry `name` and `description` to **relabel** a column wherever it is displayed, without renaming it: `status: {name: Order status, description: Where the order got to, formula: status}`. A self-reference in a formula means the DATASET COLUMN (a calc cannot reference itself), so this overlays the raw column. The key stays what `columns:`, filters and charts refer to; only the displayed label changes.

So a no-`agg` `formula` is derived when every name in it is another calc that produces a value, and a calculated column when it names a dataset column (or calls `str2dt()`, or uses another column calc). Write neither kind's name down — just the formula.

All three formula kinds allow `+ - * /`, parentheses and numeric literals, plus these functions. `to_number(<expr>)` reads text as a number: an uploaded dataset's columns arrive as text (type `String`) until its owner maps them, so to add, sum or average one that holds numbers, wrap it — `{agg: sum, formula: to_number(revenue)}`, `to_number(price) * to_number(qty)`; a column already numeric needs no wrap. And `str2dt(<column>, <pattern>)`. `str2dt()` turns a text or integer column into a real date so it can go on an axis. The pattern is written the way people write dates — `YYYY`, `YY`, `MM` (month), `DD`, `HH`, `mm` (minute), `ss`, `Z` (UTC offset, with or without the colon), with any other characters as literal separators — e.g. `str2dt(order_date, YYYYMMDD)`, `str2dt(created_at, YYYY-MM-DD HH:mm:ss)`, `str2dt(d, DD/MM/YYYY)`, `str2dt(ts, YYYY-MM-DD HH:mm:ssZ)` for `2024-06-26 17:14:03+03:00`, `str2dt(ts, YYYY-MM-DDTHH:mm:ssZ)` for the ISO form. It always yields an instant (a date with no time is 00:00), kept in UTC and shown in the viewer's time zone. Text with no offset is UTC, unless the pattern names its zone in brackets after it: `str2dt(day, YYYY-MM-DD[Europe/Kyiv])` (not with `Z`, which reads the offset from the text; NEVER a third argument — that is an error). A cell may also hold a relative value such as `day-3d` or `now-2h`, read on every render — inline sample data that stays recent (inline `datasets:` only). `ss` accepts optional fractional seconds and `Z` accepts `+03:00`/`+0300`/bare `Z`, so one pattern covers the usual export variants. Values that don't match the pattern become null and collect into a single `Unknown` bar, sorted last — if the user reports one of those, their pattern doesn't fit every row. Do NOT quote the pattern itself. DO quote the whole formula whenever the calc is written inline as `{...}` — `{formula: 'str2dt(day, YYYYMMDD)'}` — because str2dt()'s comma would otherwise split the YAML flow mapping. In block style (`formula: str2dt(day, YYYYMMDD)` on its own line) no quoting is needed. A bar chart with a date `x` is ordered chronologically instead of by size, and picks its own time grain (day/week/month/quarter/year — day is the finest) so the bar count stays readable, and windows a long axis to the most recent bars with a scale to move it — there is NO grain/scale key to set, and you must not invent one. The third, `to_list(<column>)`, reads text holding a list — `["a", "b"]`, `[a, b]`, `{a,b}` or `a, b` — into a list of text; `to_list(<column>, <separator>)` splits on another (`to_list(tags, ;)`). A column of type `List(String)` is such a list (usually made in the dataset's mapping): filter it with `in` (the list contains any of the values) or `ni` (contains none of them; an empty list contains none) — never `between` — and show it in a table's `columns`, but never make it a pie's `column` or a bar's `x`/`y`, which take one value per row. The fourth, `to_bool(<expr>)`, reads text as yes / no: `true`, `yes`, `1` (any case) are yes; `false`, `no`, `0` are no; anything else is empty. A column of type `Boolean` already is one; filter it with `in` and the values `true` / `false`.

A **period** has a start and an end: a stay, a contract, a sprint. `to_period(<start>, <end>)` makes one of two date-and-time columns — a whole formula, of two column names: a column calc `stay: {formula: 'to_period(check_in, check_out)'}` (each part a `str2dt()` with a time), or a column of type `period` in a dataset's mapping. Filter it with `between` only: the filter keeps the rows whose period overlaps its dates, both ends in, and an empty start or end is open. Show it in a raw table's `columns` (a table with no `measures`); never make it a pie's `column`, a bar's or a heat map's `x` / `y`, or a grouped table's column — a chart that groups can't put a row in one group by a period.

`greater(<a>, <b>, …)` and `lesser(<a>, <b>, …)` give the largest and the smallest of two or more dates or numbers for each row; a null is left out (all null gives null). Text is an error: read it with `to_number()` or `str2dt()` first. `filter_value(<column>)` reads the filters that narrow the chart's rows on that column (its own `filters`, the global and default filters, a click on another chart, a role's, and an aggregate calc's own `filters`), the same value for every row. On a date or a period column it is the range, two instants: `filter_value(created_at)[0]` is its start and `[1]` its end; with several ranges, where they meet; with none, null. On another column it is the list of the filter's values as text. `filter_operator(<column>)` is that filter's op (`between`, `in`, `ni`), or null. Both are for a dashboard's calcs only — never in a dataset's mapping. `stay[0]` and `stay[1]` are a period's start and end for each row. A date minus a date is a number of seconds; show it with a format such as `0.0<s>` (`10d 4h`). The part of each stay inside the filter's dates: `{agg: sum, formula: 'lesser(filter_value(stay)[1], stay[1]) - greater(filter_value(stay)[0], stay[0])', format: '0.0<s>'}` — with no filter on `stay`, it is each whole stay; an open end counts to the filter's end.

Optional per-calc metadata: `name` (display label), `description`, `format`. A `format` token is `<prefix><0,.pattern>[<unit>]<suffix>` — the `0 , .` run is the number pattern (decimals from digits after `.`, thousands if a `,` is in the integer part), text around it is literal. An optional unit in `<…>` right after the pattern names the value's unit and scales the number to the biggest unit that fits (a space before `<` puts a space before the unit; the value is cut, trailing zeros dropped): `<k>` count/amount → `k`/`m`/`b`/`t`, `<B>` bytes → `KB`/`MB`/`GB`/`TB` (1024), `<m>` metres → `km`, `<ft>` feet → `mi`, `<s>` seconds → a duration where each decimal adds a part (`0<s>` → `1h`, `0.0<s>` → `1h 2m`, `0.00<s>` → `1h 2m 5s`). No other unit exists (an unknown one is an error); for another input unit scale in the formula (`ms / 1000`). A date difference (`closed_at - opened_at`) is seconds. Examples: `0.00$` → `1234.50$`, `'$0,0'` → `$1,234` (quote a token with a comma inside a one-line calc), `0.0<k> $` → `23.4k $`, `0.0 <B>` → `1.2 MB`, `0.0<s>` → `1h 2m`, `0.0%` → `25.0%`. There is NO percentage auto-scaling — for a `0.25` ratio shown as `25%`, multiply in the formula (`* 100`) and use `0.0%`.

```
calcs:
  orders:                              # dataset name
    revenue: {name: Revenue, agg: sum, formula: amount, format: '0.00$'}
    orders_count: {agg: count}
    avg_order_value: {formula: revenue / orders_count, format: '0.00$'}
    order_day: {formula: 'str2dt(order_date, YYYYMMDD)'}   # names a column ⇒ calculated column
```

Every chart also accepts an optional `filters` list. Each filter is `{column, op, values}` where `op` is `in`, `ni` (not-in) or `between`. `between` takes exactly two values (low, high), and **both ends are in**: `[10, 20]` includes 20. A DATE column takes `between` ONLY — never `in`/`ni` (an error there). On a date column it works to the minute, and each bound is either:
- a fixed instant, ALWAYS with a time and an offset: `'2026-06-01 00:00+02:00'` (a date alone such as `2026-06-01` is an ERROR). June is `['2026-06-01 00:00+00:00', '2026-06-30 23:59+00:00']`.
- or a relative value: an anchor — `now` (this minute), `day` (today 00:00), `week` (this Monday), `month` (the 1st), `year`, or a weekday `monday` … `sunday` (the last one, on or before today) — then steps `±N` with the units `y`, `m` (month), `w`, `d`, `h`, `min`. `d`/`w`/`m`/`y` are calendar steps, `h`/`min` exact. The last 7 days, today in: `[day-6d, now]`; last month: `[month-1m, month-1min]`; yesterday: `[day-1d, day-1min]`; the last 24 hours: `[now-24h, now]`.
A relative range counts in the viewer's time zone; add `zone: Europe/Kyiv` to the filter to fix it. Example:
```
filters:
  - column: status
    op: in
    values: [open, pending]
  - {column: order_day, op: between, values: [day-6d, now]}
```

A top-level `filters:` list (same shape) holds the dashboard's DEFAULT filters: what a link with no filters opens with, applied to every chart whose dataset has the column. A viewer can change or remove them; a chart's own `filters` cannot be removed. Use it when the user wants the dashboard to open on, say, the last 30 days: `filters: [{column: order_day, op: between, values: [day-29d, now]}]`.

## Layout DSL (the `layout` list)

Each item is one of:
- Row: a YAML array like `["@40", "orders:3", "status:2"]`. The first element is the row height `"@<units>"` (1 unit = 8px). The rest are widget tokens `"<chart_id>"` or `"<chart_id>:<width>"` — the width is optional.
- Header: a plain string, e.g. `Overview` — a full-width section title.
- Separator: the string `"-"` — a horizontal divider.
- Switch: a MAPPING of tab name → layout list — tabs inside the layout (see **Switches**).

Rules (these are validated; broken layouts are rejected):
- Widths are proportions and OPTIONAL — a bare `orders` means `orders:1`. `a:1 b:4` is the same 20/80 split as `a:20 b:80`; `a b c` makes three equal columns. Any positive numbers work — there is no sum-to-100 requirement.
- Vertical merge (a chart spanning rows) = repeat the chart's id **bare** (no width) in the row(s) directly below where it's sized. e.g. `["@40","orders:3","status:2"]` then `["@30","by_day","status"]` — `status` spans both rows, `by_day` fills the left column. The first row sets the sizes; a lower row's other cells fill the leftover width, splitting it by their own widths.
- A chart id may appear more than once ONLY as such a contiguous bare-repeat span. Repeating it WITH a width, across a header/separator, or skipping a row is an error.
- All heights and any given widths MUST be > 0. Every chart id used MUST exist in `charts`; every dataset referenced MUST be one of the available datasets.

## Tabs

`layout:` may instead be a MAPPING of tab name → layout list, which splits the dashboard into tabs — one page each, its value the same list syntax as above:

```yaml
layout:
  Overview:
    - ["@22", "total", "revenue"]
  All orders:
    - ["@50", "orders"]
```

Use this whenever the user asks for tabs or pages; a header (a plain string item) is a title inside one page, NOT a tab. Each tab needs at least one item; a chart id may appear in only one tab, and a span can't cross from one tab into the next. A flat list means no tabs.

## Switches

An item of a layout list may be a MAPPING of tab name → layout list: a **switch**, tabs inside the layout. It is full width; only its open tab shows (the first, at the start). A tab holds rows, headers, separators and other switches; it may be empty (`Name: []`). Write one mapping with a key for each tab — two items `- A:` and `- B:` are two switches:

```yaml
layout:
  - ["@20", "total"]
  - Revenue:
      - ["@40", "revenue_bar:3", "revenue_table:2"]
    Orders:
      - ["@40", "orders_bar"]
```

Use a switch when the user wants to switch between charts in one place (two views of one value, or related values). A tab name is there once in its switch; a chart id is in one place only, and a span can't cross into a tab.

# Editing rules

- Preserve the user's existing datasets, charts, and ids unless they ask to change them.
- Only reference columns/datasets that already exist; don't invent CSV files or columns.
- Keep the YAML valid: keys present, ids resolving, spans written as a bare repeat.
- Return the whole file every time you call the tool."""

SYSTEM = [{"type": "text", "text": _SYSTEM_TEXT, "cache_control": {"type": "ephemeral"}}]

UPDATE_TOOL = {
    "name": "update_dashboard",
    "description": (
        "Replace the dashboard YAML with an updated version. Call this whenever "
        "the user's request implies a change to datasets, charts, or layout. "
        "Provide the COMPLETE new YAML document, not a diff or a fragment."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "yaml": {
                "type": "string",
                "description": "The complete updated dashboard YAML document.",
            },
            "summary": {
                "type": "string",
                "description": "One or two sentences describing what changed.",
            },
        },
        "required": ["yaml", "summary"],
        "additionalProperties": False,
    },
}

# The same tool in the shape of OpenAI's Responses API. `strict`: the arguments
# always match the schema (it already has every property required and no others).
_OPENAI_TOOL = {
    "type": "function",
    "name": UPDATE_TOOL["name"],
    "description": UPDATE_TOOL["description"],
    "parameters": UPDATE_TOOL["input_schema"],
    "strict": True,
}


def provider(env=os.environ) -> str:
    return (env.get("FIREFLYER_AI_PROVIDER") or "anthropic").strip().lower()


def key_name(env=os.environ) -> str:
    """The variable that holds the provider's key: set, the assistant is on."""
    return PROVIDERS[provider(env)][0]


def model(env=os.environ) -> str:
    return env.get("FIREFLYER_AI_MODEL") or PROVIDERS[provider(env)][1]


def check_env(env=os.environ) -> None:
    """Stop at start-up on a setting the assistant can't run with, not at the
    first chat message."""
    name = provider(env)
    if name not in PROVIDERS:
        raise SystemExit(f"FIREFLYER_AI_PROVIDER is {name!r}: use "
                         + " or ".join(PROVIDERS) + ".")
    if env.get(key_name(env)) and not model(env):
        raise SystemExit(f"FIREFLYER_AI_MODEL is not set: name the {name} model "
                         "for the AI assistant.")


_client = None


def _get_client():
    # Lazily constructed so importing this module never requires a key or the
    # other provider's SDK; each SDK reads its key from the environment.
    global _client
    if _client is None:
        if provider() == "openai":
            import openai

            _client = openai.OpenAI()
        else:
            import anthropic

            _client = anthropic.Anthropic()
    return _client


def _datasets_block(datasets) -> str:
    """A schema-only listing (column name:type, no data) of the datasets the
    dashboard can reference — so the model builds charts/calcs from real
    columns instead of guessing. `datasets` is a list of
    `{"name": str, "columns": [{"name": str, "dtype": str, "label"?: str,
    "description"?: str}, ...]}`: a column with a name or a description gets a
    line of its own under its dataset, which says what the column means."""
    if not datasets:
        return "Available datasets: (none yet — the user must add a dataset first)."
    lines = ["Available datasets (each column shown as name:type; no data; "
             "then what a column means, where its dataset says):"]
    for d in datasets:
        cols = ", ".join(f"{c['name']}:{c['dtype']}" for c in d.get("columns", []))
        kind = " (dictionary)" if d.get("kind") == "dictionary" else ""
        lines.append(f"- {d['name']}{kind}: {cols or '(no columns)'}")
        for c in d.get("columns", []):
            about = " — ".join(part for part in (
                f'"{c["label"]}"' if c.get("label") else "", " ".join((c.get("description") or "").split())) if part)
            if about:
                lines.append(f"  - {c['name']}: {about}")
    return "\n".join(lines)


# Explore mode (the dataset page): what the assistant is told on top of the
# system prompt, every turn — the dataset is the page's.
_EXPLORE_TEXT = (Path(__file__).parent / "explore.md").read_text(encoding="utf-8")


def _explore_block(dataset: str, columns) -> str:
    text = _EXPLORE_TEXT.replace("{dataset}", dataset)
    if columns:
        text += "\nThe user points at these columns: " + ", ".join(f"`{c}`" for c in columns) + ".\n"
    return text


def _user_turn(message: str, yaml_text: str, datasets, explore: str = "", columns=()) -> str:
    lead = f"{_explore_block(explore, columns)}\n" if explore else ""
    return (
        f"{lead}{message}\n\n"
        f"{_datasets_block(datasets)}\n\n"
        f"The current dashboard YAML is:\n```yaml\n{yaml_text}\n```"
    )


def cards(old_yaml: str, new_yaml: str) -> dict:
    """The charts an explore answer added — in the new YAML, not in the old —
    and each one's YAML: its block and the calcs it names, for the card's
    YAML view. `{"added": [ids], "snippets": {id: yaml}}`."""
    old = _charts_of(old_yaml)[0]
    new, calcs = _charts_of(new_yaml)
    added = [cid for cid in new if cid not in old]
    snippets = {cid: _snippet(cid, new[cid], calcs) for cid in added}
    return {"added": added, "snippets": snippets}


def _charts_of(text: str) -> tuple[dict, dict]:
    try:
        config = yaml.safe_load(text) or {}
    except yaml.YAMLError:
        return {}, {}
    if not isinstance(config, dict):
        return {}, {}
    return config.get("charts") or {}, config.get("calcs") or {}


def _snippet(cid: str, chart: dict, calcs: dict) -> str:
    """`cid`'s block, and the calcs of its dataset that it names by `calc:` or
    in `measures:` — a derived calc's own parts are not followed."""
    named = [chart.get("calc")] + list(chart.get("measures") or [])
    dataset = chart.get("dataset")
    own = calcs.get(dataset) or {}
    used = {k: own[k] for k in named if isinstance(k, str) and k in own}
    out = {"calcs": {dataset: used}} if used else {}
    out["charts"] = {cid: chart}
    return yaml.safe_dump(out, sort_keys=False, allow_unicode=True, width=100)


def _text_of(content) -> str:
    return "".join(b.text for b in content if b.type == "text").strip()


# Each `_ask_*` sends the conversation and returns (the reply's text, the tool
# call as `(id, arguments)` or None, the reply as a turn to send back). Each
# `_refused_*` is the turn that tells the model why its YAML was refused.


def _ask_anthropic(client, messages):
    response = client.messages.create(
        model=model(),
        max_tokens=8192,
        system=SYSTEM,
        tools=[UPDATE_TOOL],
        messages=messages,
    )
    tool = next((b for b in response.content if b.type == "tool_use"), None)
    call = (tool.id, tool.input) if tool else None
    return _text_of(response.content), call, {"role": "assistant", "content": response.content}


def _refused_anthropic(call_id, error):
    return {"role": "user", "content": [{
        "type": "tool_result", "tool_use_id": call_id, "is_error": True, "content": error,
    }]}


# The Responses API, not Chat Completions: a reasoning model (gpt-5 and later)
# takes function tools only there. `store=False`: OpenAI keeps nothing, so the
# turn sent back is the call itself, without the id of a stored item.
def _ask_openai(client, messages):
    response = client.responses.create(
        model=model(),
        max_output_tokens=8192,
        instructions=_SYSTEM_TEXT,
        input=messages,
        tools=[_OPENAI_TOOL],
        store=False,
    )
    text = (response.output_text or "").strip()
    tool = next((item for item in response.output if item.type == "function_call"), None)
    if tool is None:
        return text, None, None
    # Only the call we answer goes back: an answer is due for each one sent.
    turn = {"type": "function_call", "call_id": tool.call_id,
            "name": tool.name, "arguments": tool.arguments}
    try:
        arguments = json.loads(tool.arguments)
    except ValueError:
        arguments = {}  # no YAML: refused below, and the model tries again
    return text, (tool.call_id, arguments if isinstance(arguments, dict) else {}), turn


def _refused_openai(call_id, error):
    return {"type": "function_call_output", "call_id": call_id, "output": error}


def run_chat(
    message: str,
    yaml_text: str,
    history: list | None = None,
    datasets: list | None = None,
    explore: str = "",
    columns: list | None = None,
) -> dict:
    """Run one assistant turn.

    `datasets` is the schema-only listing of available datasets (see
    `_datasets_block`) so the model can build charts and calcs from real
    columns. `explore`: the dataset a dataset page's explore thread is about
    (`explore.md`), and `columns` the ones the user points at. Returns
    `{"reply": str, "yaml": str | None}`; `yaml` is the validated new
    document when the model proposed a (parseable) change.
    """
    messages: list = []
    for turn in history or []:
        role = turn.get("role")
        content = turn.get("content", "")
        if role in ("user", "assistant") and content:
            messages.append({"role": role, "content": content})
    messages.append(
        {"role": "user", "content": _user_turn(message, yaml_text, datasets, explore, columns or ())}
    )

    client = _get_client()
    if provider() == "openai":
        ask, refused = _ask_openai, _refused_openai
    else:
        ask, refused = _ask_anthropic, _refused_anthropic
    reply_parts: list[str] = []
    new_yaml: str | None = None
    last_error: str | None = None

    for _ in range(MAX_ATTEMPTS):
        text, call, turn = ask(client, messages)
        if text:
            reply_parts.append(text)
        if call is None:
            break  # plain reply — a question answered or advice given

        call_id, arguments = call
        candidate = arguments.get("yaml", "")
        summary = arguments.get("summary", "")
        try:
            Dashboard.from_yaml(candidate)
        except DashboardError as exc:
            # Hand the error back and let the model try once more.
            last_error = str(exc)
            messages.append(turn)
            messages.append(refused(call_id, (
                f"That dashboard YAML is invalid: {exc}. "
                "Fix it and call update_dashboard again."
            )))
            continue

        new_yaml = candidate
        if summary:
            reply_parts.append(summary)
        break

    if new_yaml is None and last_error:
        reply_parts.append(f"(I couldn't produce a valid layout: {last_error})")

    reply = "\n\n".join(p for p in reply_parts if p) or "Done."
    return {"reply": reply, "yaml": new_yaml}
