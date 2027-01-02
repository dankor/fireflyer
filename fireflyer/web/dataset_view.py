"""A dataset's page in view mode: the list of its columns on the left, the
inspector of the one picked on the right — the dataset itself first.

Everything a column has is in the page: an inspector for each one, the one in
`?column=` shown, so a click (dataset-columns.js) or, with no script, the
link, only changes which one shows. The list's items carry what its filter
menu reads: the type, the tags, the auto tags and the place in the dataset.
Edit mode is dataset-columns.js's own; this view is drawn again by the server
for an unsaved mapping (`POST …/view`)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

import jinja2
from markupsafe import Markup

from fireflyer import column_map
from fireflyer.filters import UNKNOWN
from fireflyer.params import COLUMN_TYPES, DICT_KIND, TREE_KIND, column_type, type_icon_svg

_TEMPLATE = jinja2.Template((Path(__file__).parent / "dataset_view.html").read_text(), autoescape=True)

# 16 px icons, `currentColor`, for the list and the inspector — dataset-columns.js
# draws edit mode with the same ones (`ICONS` rides in the page's data).
ICONS = {
    "search": '<circle cx="7" cy="7" r="4.5"/><path d="M10.5 10.5 14 14"/>',
    "filter": '<path d="M2 3h12l-4.5 5.5V13l-3-1.5v-3z"/>',
    "dashboards": '<rect x="2" y="2.5" width="5" height="5" rx="1"/><rect x="9" y="2.5" width="5" height="3" rx="1"/>'
                  '<rect x="9" y="7.5" width="5" height="6" rx="1"/><rect x="2" y="9.5" width="5" height="4" rx="1"/>',
    "nodesc": '<path d="M3 4.5h10M3 8h6M3 11.5h4"/><path d="M11.5 10.5l3 3M14.5 10.5l-3 3"/>',
    "empty": '<path d="M8 2.5 14.5 13.5h-13z"/><path d="M8 6.5v3.5M8 12h.01"/>',
    "hidden": '<path d="M2 2l12 12M6.5 6.6A2 2 0 0 0 9.4 9.5M4.2 4.4C2.6 5.6 1.5 8 1.5 8s2.5 4.5 6.5 4.5'
              'c1.3 0 2.4-.4 3.3-1M12.6 10.8c1.2-1.2 1.9-2.8 1.9-2.8S12 3.5 8 3.5c-.5 0-1 .1-1.4.2"/>',
    "formula": '<path d="M5.5 4.5 2 8l3.5 3.5M10.5 4.5 14 8l-3.5 3.5"/>',
    "values": '<path d="M2.5 4h6M2.5 8h11M2.5 12h8"/>',
    "file": '<path d="M4 1.5h5L12.5 5v9.5H4z"/><path d="M9 1.5V5h3.5"/>',
    "database": '<ellipse cx="8" cy="4" rx="5" ry="2"/><path d="M3 4v8c0 1.1 2.2 2 5 2s5-.9 5-2V4M3 8c0 1.1 2.2 2 5 2s5-.9 5-2"/>',
    "check": '<path d="M3 8.5 6.5 12 13 4.5"/>',
    "checks": '<circle cx="8" cy="8" r="5.5"/><path d="M8 7.5v3.5M8 5h.01"/>',
    "prev": '<path d="M10 3.5 5.5 8l4.5 4.5"/>',
    "next": '<path d="M6 3.5 10.5 8 6 12.5"/>',
    "edit": '<path d="M10.5 2.5l3 3-8 8h-3v-3z"/>',
    "copy": '<rect x="5" y="5" width="8.5" height="8.5" rx="1.5"/><path d="M3 10.5V3.5A1 1 0 0 1 4 2.5h6.5"/>',
    "chev": '<path d="M6 3.5 10.5 8 6 12.5"/>',
    "az": '<path d="M1.8 12 4 4.5 6.2 12M2.5 9.8h3M9 4.5h4.5L9 12h4.5"/>',
    "order": '<path d="M2.5 3v3M2 12.5h1.5L2 10.5h1.5M6.5 4.5h7M6.5 8h7M6.5 11.5h7"/>',
    "x": '<path d="M4 4l8 8M12 4l-8 8"/>',
    "plus": '<path d="M8 3v10M3 8h10"/>',
    "undo": '<path d="M5 3.5 2 6.5l3 3M2.5 6.5h7a3.5 3.5 0 0 1 0 7H7"/>',
    "changed": '<path d="M10.5 2.5l3 3-8 8h-3v-3z"/>',
    "error": '<path d="M8 2.5 14.5 13.5h-13z"/><path d="M8 6.5v3.5M8 12h.01"/>',
    "drag": '<path d="M6 4h.01M10 4h.01M6 8h.01M10 8h.01M6 12h.01M10 12h.01"/>',
    "trash": '<path d="M2.5 4.5h11M6 4.5v-2h4v2M4 4.5l.7 9h6.6l.7-9"/>',
    "table": '<rect x="2" y="3" width="12" height="10" rx="1.5"/><path d="M2 6.5h12M2 9.8h12M6 6.5v6.5"/>',
    "rows": '<path d="M2.5 4h11M2.5 8h11M2.5 12h11"/>',
    "columns": '<path d="M4 2.5v11M8 2.5v11M12 2.5v11"/>',
    "size": '<path d="M3 2.5h8l2.5 2.5v8.5h-11z"/><path d="M5 2.5v3.5h5V2.5M5 13.5v-4h6v4"/>',
    "version": '<circle cx="8" cy="8" r="5.5"/><path d="M8 5v3.2l2 1.3"/>',
}

# The tags Fireflyer gives a column from what it sees — never written, never
# edited: (icon, the tag's text, how to clear it).
AUTO_TAGS = {
    "nodesc": ("nodesc", "no description", "Set by Fireflyer: write a description to clear it"),
    "notused": ("dashboards", "not used", "Set by Fireflyer: no dashboard reads the column"),
    "empty": ("empty", "empty values", "Set by Fireflyer: some rows have no value"),
}
HIDDEN_TITLE = "Hidden: built and kept, but no chart reads it"
# A formula's functions, coloured where it is shown.
_FUNCTION = re.compile(r"\b(to_number|str2dt|to_bool|to_list|lookup|to_period)(?=\()")
# Bars for at most this many values; the rest are counted under them.
_BARS = 10


def icon(name: str, size: int = 16) -> Markup:
    return Markup(f'<svg class="ds-ic" width="{size}" height="{size}" viewBox="0 0 16 16" aria-hidden="true">'
                  f'{ICONS[name]}</svg>')


def kind_of(kinds: dict[str, tuple[str, str]], name: str) -> tuple[str, str]:
    """A column's type: (its `COLUMN_TYPES` key, the word for it). A column of a
    dictionary's ids is a dictionary's, a list of them a tree's — not text."""
    return kinds.get(name, ("other", "other"))


@dataclass
class Item:
    """A column, as the list and its inspector show it."""
    key: str
    shown: str
    kind: str
    kind_word: str
    kind_icon: Markup
    order: int
    formula: Markup
    label: str = ""
    description: str = ""
    tags: tuple[str, ...] = ()
    hidden: bool = False
    auto: list[str] = field(default_factory=list)
    used: list[tuple[str, str]] = field(default_factory=list)
    values: dict = field(default_factory=dict)
    dictionary: tuple[str, str] | None = None     # (href, name) of the dictionary its ids are of


def items(rules: list[column_map.Rule], kinds: dict[str, tuple[str, str]], used_in: dict[str, list[tuple[str, str]]],
          profile: dict[str, dict], examples: dict[str, list[str]], distinct: dict[str, int], rows: int,
          service: bool = True, dictionaries: dict[str, tuple[str, str]] | None = None,
          names: dict[str, dict[str, str]] | None = None) -> list[Item]:
    """The columns of `rules`, A–Z by the name shown, each with its place in
    the dataset (`order`). `service`: whether hidden columns are listed.
    `dictionaries`: column -> (href, name) of the dictionary it holds ids of;
    `names`: column -> id -> name, what its values show in place of the ids."""
    out = []
    for i, r in enumerate(rules):
        if r.service and not service:
            continue
        kind, word = kind_of(kinds, r.name)
        found = profile.get(r.name, {})
        auto = [a for a, on in (("nodesc", not r.description), ("notused", not used_in.get(r.name)),
                                ("empty", found.get("empty", 0) > 0)) if on]
        out.append(Item(
            key=r.name, shown=r.label or r.name, kind=kind, kind_word=word, kind_icon=_kind_icon(kind),
            order=i, formula=formula_html(r.formula), label=r.label, description=r.description,
            tags=r.tags, hidden=r.service, auto=auto, used=used_in.get(r.name, []),
            values=_values(found, examples.get(r.name, []), distinct.get(r.name), rows, (names or {}).get(r.name)),
            dictionary=(dictionaries or {}).get(r.name),
        ))
    return sorted(out, key=lambda it: (it.shown.lower(), it.key))


def column_kinds(columns, lookups: dict, paths: dict) -> dict[str, tuple[str, str]]:
    """Column name -> (type, word), from the built data's dtypes: a column a
    `lookup()` names holds a dictionary's ids — a tree's, with a path."""
    out = {}
    for c in columns:
        kind = column_type(c.dtype)
        out[c.name] = (kind, COLUMN_TYPES[kind][1] if kind != "other" else str(c.dtype))
    for name in lookups:
        kind = TREE_KIND if name in paths or out.get(name, ("",))[0] == "list" else DICT_KIND
        out[name] = (kind, COLUMN_TYPES[kind][1])
    return out


def formula_html(formula: str) -> Markup:
    """A formula with its functions picked out — escaped first, so no part of
    it can be markup."""
    escaped = str(Markup.escape(formula))
    return Markup(_FUNCTION.sub(r'<span class="ds-fn">\1</span>', escaped))


def _kind_icon(kind: str) -> Markup:
    return Markup(type_icon_svg(kind if kind in COLUMN_TYPES else "other"))


def _values(profile: dict, examples: list[str], distinct: int | None, rows: int,
            names: dict[str, str] | None = None) -> dict:
    """What the inspector shows of a column's values: bars for its most
    frequent ones (a share of the rows each), a number's or a date's range,
    and the counts — or, with neither (built before profiles, or no value
    there twice), its first values. With `names` (a dictionary column's, id
    -> name) a value shows its name, and its id on hover (`#7`), as a chart
    does; an id with no item is Unknown."""
    top = profile.get("top") or []
    most = max((n for _, n in top), default=0)
    bars = [{**_shown(v, names), "count": n, "width": round(n / most * 100) if most else 0,
             "share": f"{n / rows:.0%}" if rows else ""} for v, n in top[:_BARS]]
    more = (distinct - len(bars)) if distinct is not None and bars else 0
    return {
        "bars": bars, "more": max(more, 0),
        "min": profile.get("min"), "max": profile.get("max"),
        # No value there twice and no range (text of unique values): its first values.
        "examples": [_shown(e, names) for e in examples] if not bars and profile.get("min") is None else [],
        "distinct": distinct, "empty": profile.get("empty"), "rows": rows,
    }


def _shown(value, names: dict[str, str] | None) -> dict:
    """A value as the inspector shows it: `value` the text, `title` its
    hover. A dictionary column's id shows its item's name."""
    if names is None or value is None:
        return {"value": value, "title": value}
    return {"value": names.get(str(value), UNKNOWN), "title": f"#{value}"}


def checks(found: list[Item]) -> list[dict]:
    """What the dataset's entry lists to look at, each a filter of the list."""
    out = []
    for auto, text in (("nodesc", "{n} columns have no description"), ("empty", "{n} columns have empty values"),
                       ("notused", "{n} columns are not used by a dashboard")):
        n = sum(1 for it in found if auto in it.auto)
        if n:
            out.append({"auto": auto, "icon": AUTO_TAGS[auto][0],
                        "text": text.format(n=n) if n > 1 else text.format(n=n).replace("columns have", "column has")
                        .replace("columns are", "column is")})
    return out


def render(found: list[Item], *, dataset: dict, selected: str = "", base: str = "", editable: bool = True) -> str:
    """The list and the inspectors. `dataset`: what its own entry shows —
    name, description, facts, source, dashboards. `selected`: the column whose
    inspector shows ("" — the dataset's)."""
    if selected and selected not in {it.key for it in found}:
        selected = ""
    return _TEMPLATE.render(
        items=found, dataset=dataset, selected=selected, base=base, icon=icon, editable=editable,
        auto_tags=AUTO_TAGS, hidden_title=HIDDEN_TITLE, checks=checks(found), icons_json=Markup(icons_json()),
        starters=starters(found),
    )


# A category to group by: a text column with this many distinct values, at most.
_CATEGORY_MOST = 30
# A number that is a place or a key, not an amount: no sum of it to offer.
_NOT_AMOUNT = re.compile(r"(^|_)(id|lat|lng|lon|latitude|longitude)$", re.I)


def starters(found: list[Item]) -> list[str]:
    """Explore mode's first questions, from the columns: a number summed by a
    category, the rows by a date's week, a category's share, the rows a
    column leaves empty. A category is a text column of 2 to 30 values."""
    def first(test):
        return next((it for it in found if test(it)), None)
    category = first(lambda it: it.kind in ("text", DICT_KIND)
                     and 2 <= (it.values.get("distinct") or 0) <= _CATEGORY_MOST)
    number = first(lambda it: it.kind == "number" and not _NOT_AMOUNT.search(it.key))
    date = first(lambda it: it.kind == "date")
    empty = first(lambda it: "empty" in it.auto)
    return [text for text in (
        number and category and f"Sum of {number.shown} by {category.shown}",
        date and f"Rows by week of {date.shown}",
        category and f"Share of rows by {category.shown}",
        empty and f"Rows with no {empty.shown}",
    ) if text]


def icons_json() -> str:
    """What dataset-view.js draws with: the icons, the auto tags, each type's
    icon and word. `</` escaped, so no value ends the <script> it sits in."""
    return json.dumps({
        "icons": ICONS, "autoTags": AUTO_TAGS,
        "kindIcons": {k: type_icon_svg(k) for k in COLUMN_TYPES},
        "kindWords": {k: word for k, (_, word) in COLUMN_TYPES.items()},
    }).replace("</", "<\\/")
