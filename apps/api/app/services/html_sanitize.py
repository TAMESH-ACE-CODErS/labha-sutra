"""Safe HTML sanitizer for email templates (nh3-based allowlist).

Allow list (per spec):
- Tags: table, thead, tbody, tr, td, th, div, p, span, a, img, strong, b, em, i, u, br, hr, ul, ol, li, h1-h4
- clean_content_tags (content removed): script, iframe, object, embed, form, style
- Attributes: a->href, img->src/alt, any->style
- URL schemes: https, http, mailto, tel, cid
- Style properties: color, background-color, padding*, margin*, border*, text-align, text-decoration, display, width, max-width, line-height, letter-spacing, vertical-align, border-radius, font*
"""
from __future__ import annotations

import re

import nh3

ALLOWED_TAGS = {
    "table", "thead", "tbody", "tr", "td", "th", "div", "p", "span",
    "a", "img", "strong", "b", "em", "i", "u", "br", "hr", "ul", "ol",
    "li", "h1", "h2", "h3", "h4",
}
CLEAN_CONTENT_TAGS = {"script", "iframe", "object", "embed", "form", "style"}
ALLOWED_ATTRIBUTES = {
    "a": {"href"},
    "img": {"src", "alt"},
    "*": {"style"},
}
URL_SCHEMES = {"https", "http", "mailto", "tel", "cid"}
FILTER_STYLE_PROPERTIES = {
    # color
    "color", "background-color",
    # padding
    "padding", "padding-top", "padding-right", "padding-bottom", "padding-left",
    # margin
    "margin", "margin-top", "margin-right", "margin-bottom", "margin-left",
    # border (all border properties)
    "border", "border-top", "border-right", "border-bottom", "border-left",
    "border-width", "border-style", "border-color",
    # text
    "text-align", "text-decoration",
    # box
    "display", "width", "max-width", "line-height", "letter-spacing",
    "vertical-align", "border-radius",
    # font
    "font-family", "font-size", "font-weight", "font-style", "font-variant",
}

_cleaner = nh3.Cleaner(
    tags=ALLOWED_TAGS,
    clean_content_tags=CLEAN_CONTENT_TAGS,
    attributes=ALLOWED_ATTRIBUTES,
    url_schemes=URL_SCHEMES,
    filter_style_properties=FILTER_STYLE_PROPERTIES,
)

# ---------------------------------------------------------------------------
# Additional helpers
# ---------------------------------------------------------------------------

_VAR_RE = re.compile(r"\[([A-Za-z][A-Za-z0-9_]*)\]")
_UNRESOLVED_RE = re.compile(r"\[([A-Za-z][A-Za-z0-9_]*)\]")


def sanitize_html(html: str) -> str:
    """Sanitize an HTML string using the allowlist. Empty string -> ''."""
    if not html or not html.strip():
        return ""
    return _cleaner.clean(html)


def extract_link_hrefs(html: str) -> list:
    """Extract href="..." values from sanitized HTML (for spam linter)."""
    out = []
    for m in re.finditer(r'href="([^"]*)"', html):
        out.append(m.group(1))
    return out


def extract_img_srcs(html: str) -> list:
    """Extract src="..." values from sanitized HTML (for spam linter)."""
    out = []
    for m in re.finditer(r'src="([^"]*)"', html):
        out.append(m.group(1))
    return out


def find_unresolved_placeholders(html: str) -> list:
    """Return list of [Token]-style placeholders remaining in html (unresolved)."""
    return sorted(set(_UNRESOLVED_RE.findall(html)))
