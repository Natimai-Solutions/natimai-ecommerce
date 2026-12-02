"""Server-side cleaning of the HTML written in the back-office.

Content pages, brand sheets, configurations, homepage rich text blocks (and
the blog posts to come) are written with the admin's rich text editor and
stored as HTML. The storefront still runs DOMPurify before showing them; this
module is the second line of defence, applied **at save time** with nh3
(ammonia), so what reaches the database is already harmless and limited to
what the editor produces:

* paragraphs, line breaks, headings ``h2``–``h4``, lists, bold / italic /
  underline, quotes, rules and simple tables;
* links (``href``, ``title``, ``rel``, ``target``) to ``http(s)``,
  ``mailto``, ``tel`` or a path of the site; a link opening a new tab
  always carries ``rel="noopener noreferrer"``;
* the two classes of the legal templates (``prose__meta``,
  ``prose__table``) and ``code``;
* images (``src``, ``srcset``, ``sizes``, ``width``, ``height``, ``alt``,
  ``loading``), as the media picker inserts them (``/media/<id>/…`` URLs and
  their ``srcset``).

Anything else goes: scripts and styles with their content, event handlers,
``style`` attributes, ``javascript:`` / ``data:`` URLs, iframes. Unknown
tags (a ``span`` or ``font`` pasted from Word) lose the tag, keep the text.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

import nh3

#: Tags kept as they are.
ALLOWED_TAGS: frozenset[str] = frozenset(
    {
        "p",
        "br",
        # The editor (contenteditable) makes a ``div`` of each new line in
        # some browsers: dropping the tag would glue the lines together.
        "div",
        "h2",
        "h3",
        "h4",
        "ul",
        "ol",
        "li",
        "strong",
        "b",
        "em",
        "i",
        "u",
        "code",
        "a",
        "img",
        "blockquote",
        "hr",
        "table",
        "thead",
        "tbody",
        "tr",
        "th",
        "td",
    }
)

#: Attributes kept per tag (none on the others).
ALLOWED_ATTRIBUTES: dict[str, set[str]] = {
    "a": {"href", "title", "rel", "target"},
    "img": {"src", "srcset", "sizes", "width", "height", "alt", "loading"},
}

#: The only classes kept: the ones of the legal templates a page starts from
#: (``app/templates/legal``), styled by the storefront.
ALLOWED_CLASSES: dict[str, set[str]] = {
    "p": {"prose__meta"},
    "div": {"prose__table"},
}

#: Tags removed together with their content.
REMOVED_WITH_CONTENT: frozenset[str] = frozenset(
    {"script", "style", "iframe", "object", "embed", "template", "noscript"}
)

#: Absolute URL schemes allowed in ``href`` / ``src`` (relative URLs pass).
URL_SCHEMES: frozenset[str] = frozenset({"http", "https", "mailto", "tel"})

_REL_TOKENS = frozenset(
    {"nofollow", "noopener", "noreferrer", "sponsored", "ugc", "external"}
)
_TARGETS = frozenset({"_blank", "_self"})
_SCHEME = re.compile(r"^([a-zA-Z][a-zA-Z0-9+.\-]*):")
_URL_IGNORED = re.compile(r"[\t\n\r]")
#: C0 controls and space: the URL parser strips them at both ends.
_C0_OR_SPACE = "".join(chr(code) for code in range(0x21))
_ANCHOR = re.compile(r"<a\b[^>]*>")
_ATTR = re.compile(r'\s([a-z\-]+)="([^"]*)"')


def _safe_url(value: str) -> bool:
    """An ``http(s)`` / ``mailto`` / ``tel`` URL or a path of the site; never
    a protocol-relative URL (``//elsewhere``) taking the visitor away.

    Browsers drop ASCII tabs and newlines from a URL, strip every leading and
    trailing C0 control or space, and read ``\\`` as ``/`` in an ``http(s)``
    URL, so ``/\\elsewhere``, ``\\/elsewhere`` or ``\\x01//elsewhere`` lead
    off-site too: the check runs on the URL as the browser will read it."""
    url = _URL_IGNORED.sub("", value).strip(_C0_OR_SPACE)
    url = url.replace("\\", "/").strip()
    if url.startswith("//"):
        return False
    match = _SCHEME.match(url)
    return match is None or match.group(1).lower() in URL_SCHEMES


def _safe_srcset(value: str) -> bool:
    """Every candidate of a ``srcset`` is a safe URL."""
    candidates = [part.strip() for part in value.split(",") if part.strip()]
    return all(_safe_url(candidate.split()[0]) for candidate in candidates)


def _filter_attribute(_tag: str, attribute: str, value: str) -> str | None:
    if attribute in ("href", "src"):
        return value if _safe_url(value) else None
    if attribute == "srcset":
        return value if _safe_srcset(value) else None
    if attribute == "target":
        return value if value in _TARGETS else None
    if attribute == "rel":
        tokens = [t for t in value.lower().split() if t in _REL_TOKENS]
        return " ".join(dict.fromkeys(tokens)) or None
    if attribute == "loading":
        return value if value in ("lazy", "eager") else None
    if attribute in ("width", "height"):
        return value if value.isdigit() else None
    return value


def _protect_new_tab(match: re.Match[str]) -> str:
    """``rel="noopener noreferrer"`` on a link opening a new tab."""
    tag = match.group(0)
    attrs = dict(_ATTR.findall(tag))
    if attrs.get("target") != "_blank":
        return tag
    tokens = list(
        dict.fromkeys([*attrs.get("rel", "").split(), "noopener", "noreferrer"])
    )
    rel = " ".join(tokens)
    if "rel" in attrs:
        return re.sub(r'\srel="[^"]*"', f' rel="{rel}"', tag, count=1)
    return tag[:-1] + f' rel="{rel}">'


def clean_html(value: str | None) -> str | None:
    """The cleaned fragment; ``None`` (or ``""``) stays as it is."""
    if not value:
        return value
    cleaned = nh3.clean(
        value,
        tags=set(ALLOWED_TAGS),
        clean_content_tags=set(REMOVED_WITH_CONTENT),
        attributes=ALLOWED_ATTRIBUTES,
        attribute_filter=_filter_attribute,
        link_rel=None,
        url_schemes=set(URL_SCHEMES),
        allowed_classes=ALLOWED_CLASSES,
        strip_comments=True,
    )
    return _ANCHOR.sub(_protect_new_tab, cleaned)


def clean_html_fields(
    values: Mapping[str, Any], fields: tuple[str, ...] | list[str]
) -> dict[str, Any]:
    """A copy of ``values`` with the HTML ``fields`` cleaned."""
    out = dict(values)
    for field in fields:
        if isinstance(out.get(field), str):
            out[field] = clean_html(out[field])
    return out


def clean_html_translations(
    translations: Mapping[str, Any] | None, fields: tuple[str, ...] | list[str]
) -> dict[str, Any]:
    """The translations (``{"en": {...}}``) with their HTML ``fields`` cleaned."""
    if not translations:
        return {}
    return {
        lang: clean_html_fields(entry, fields) if isinstance(entry, Mapping) else entry
        for lang, entry in translations.items()
    }


__all__ = [
    "ALLOWED_ATTRIBUTES",
    "ALLOWED_CLASSES",
    "ALLOWED_TAGS",
    "URL_SCHEMES",
    "clean_html",
    "clean_html_fields",
    "clean_html_translations",
]
