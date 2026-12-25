"""The small glyphs a chart's tooltip leads its lines with: the chart's own
type icon before the hovered item, and the calc's before its value. 12px on
the 16px grid, in `currentColor`; inline SVG, safe to put in a template as is."""

from markupsafe import Markup


def _glyph(paths: str) -> Markup:
    return Markup(
        '<svg class="fireflyer-tip-icon" viewBox="0 0 16 16" width="12" height="12" aria-hidden="true"'
        ' fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"'
        f' stroke-linejoin="round">{paths}</svg>'
    )


def tip(icon_svg: str) -> Markup:
    """A chart's `icon.svg` (16px) as a tooltip glyph: 12px, with its class."""
    svg = icon_svg.replace('width="16" height="16"', 'width="12" height="12"', 1)
    return Markup(svg.replace("<svg ", '<svg class="fireflyer-tip-icon" ', 1))


# Σ: a calc's value.
CALC = _glyph('<path d="M12 3.5H4.5L9 8l-4.5 4.5H12"/>')
