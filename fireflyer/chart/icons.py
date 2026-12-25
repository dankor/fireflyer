"""The two small glyphs a chart's tooltip leads its lines with: the column
(what the hovered item is) and the calc (what its value is). 12px on the
16px grid, in `currentColor`; inline SVG, safe to put in a template as is."""

from markupsafe import Markup


def _glyph(paths: str) -> Markup:
    return Markup(
        '<svg class="fireflyer-tip-icon" viewBox="0 0 16 16" width="12" height="12" aria-hidden="true"'
        ' fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"'
        f' stroke-linejoin="round">{paths}</svg>'
    )


# A table with its middle column drawn: a dataset's column.
# A path, not a <rect>: tests and readers count a bar chart's bars by `<rect`.
COLUMN = _glyph('<path d="M4 2.5h8A1.5 1.5 0 0 1 13.5 4v8a1.5 1.5 0 0 1-1.5 1.5H4A1.5 1.5 0 0 1 2.5 12V4A1.5 1.5 0 0 1 4 2.5z'
                'M6.5 2.5v11M9.5 2.5v11"/>')
# Σ: a calc's value.
CALC = _glyph('<path d="M12 3.5H4.5L9 8l-4.5 4.5H12"/>')
