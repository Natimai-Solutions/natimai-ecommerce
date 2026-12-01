"""The server-side cleaning of the back-office HTML (lot 0 of the blog)."""

from __future__ import annotations

import re

import pytest

from app.core.html_clean import (
    clean_html,
    clean_html_fields,
    clean_html_translations,
)
from app.features.content.legal_templates import LEGAL_TEMPLATES, render_legal_template

MEDIA_IMAGE = (
    '<img src="https://shop.test/media/0f1e2d3c/1280.webp" '
    'srcset="https://shop.test/media/0f1e2d3c/320.webp 320w, '
    'https://shop.test/media/0f1e2d3c/640.webp 640w" '
    'sizes="(max-width: 767px) 100vw, 720px" width="1280" height="960" '
    'alt="Baie de serveurs" loading="lazy">'
)


def test_empty_values_stay() -> None:
    assert clean_html(None) is None
    assert clean_html("") == ""


def test_what_the_editor_writes_is_kept() -> None:
    html = (
        "<h2>Choisir</h2><h3>Un NAS</h3><h4>Détail</h4>"
        "<p><strong>a</strong> <b>b</b> <em>c</em> <i>d</i> <u>e</u><br></p>"
        "<ul><li>un</li></ul><ol><li>deux</li></ol>"
        "<blockquote>cité</blockquote><hr>"
        "<table><thead><tr><th>h</th></tr></thead>"
        "<tbody><tr><td>d</td></tr></tbody></table>"
        '<p><a href="/conseils" title="Conseils">lien</a></p>'
        f"<div>{MEDIA_IMAGE}</div>"
    )
    assert clean_html(html) == html


def test_media_images_survive_with_relative_urls() -> None:
    image = (
        '<img src="/media/abc/640.webp" srcset="/media/abc/320.webp 320w, '
        '/media/abc/640.webp 640w" width="640" height="480" alt="A &amp; B">'
    )
    assert clean_html(image) == image


@pytest.mark.parametrize(
    ("dirty", "clean"),
    [
        ("<p>a<script>alert(1)</script></p>", "<p>a</p>"),
        ("<style>p{}</style><p>a</p>", "<p>a</p>"),
        ('<p onclick="steal()">a</p>', "<p>a</p>"),
        ('<p style="color:red">a</p>', "<p>a</p>"),
        ('<a href="javascript:alert(1)">x</a>', "<a>x</a>"),
        ('<a href=" JaVaScRiPt:alert(1)">x</a>', "<a>x</a>"),
        ('<a href="//elsewhere.test/x">x</a>', "<a>x</a>"),
        ('<img src="x" onerror="steal()">', '<img src="x">'),
        ('<img src="data:image/png;base64,AAA">', "<img>"),
        ('<img src="/a.png" srcset="javascript:x 1x">', '<img src="/a.png">'),
        ('<iframe src="https://evil.test"></iframe><p>a</p>', "<p>a</p>"),
        ("<span>a</span><font>b</font><h1>c</h1>", "abc"),
        ("<p>a<!-- comment --></p>", "<p>a</p>"),
        ('<img width="100%" loading="soon" src="/a.png">', '<img src="/a.png">'),
    ],
)
def test_dangerous_markup_goes(dirty: str, clean: str) -> None:
    assert clean_html(dirty) == clean


@pytest.mark.parametrize(
    "url",
    ["/\\evil.test", "\\/evil.test", "/\\/evil.test", "\\\\evil.test", "/\t/evil.test"],
)
def test_backslash_paths_leading_off_site_go(url: str) -> None:
    # Browsers read ``\\`` as ``/`` (and drop tabs) in an http(s) URL, so
    # each of these is ``//evil.test``: a link or image to another site.
    assert clean_html(f'<a href="{url}">x</a>') == "<a>x</a>"
    assert clean_html(f'<img src="{url}">') == "<img>"
    if "\t" not in url:  # in a srcset, a tab ends the URL: "/" is harmless
        assert (
            clean_html(f'<img src="/a.png" srcset="{url} 1x">') == '<img src="/a.png">'
        )


@pytest.mark.parametrize("control", ["&#1;", "&#8;", "&#14;", "&#27;", "&#31;"])
def test_leading_control_characters_leading_off_site_go(control: str) -> None:
    # The URL parser strips every leading C0 control or space, so
    # ``\x01//evil.test`` is ``//evil.test`` for the browser.
    url = f"{control}//evil.test/x"
    assert clean_html(f'<a href="{url}">x</a>') == "<a>x</a>"
    assert clean_html(f'<img src="{url}">') == "<img>"
    assert clean_html(f'<img src="/a.png" srcset="{url} 1x">') == '<img src="/a.png">'


def test_safe_schemes() -> None:
    for href in (
        "https://a.test",
        "http://a.test",
        "mailto:a@b.test",
        "tel:+68940",
        "/x",
        "#top",
    ):
        assert clean_html(f'<a href="{href}">x</a>') == f'<a href="{href}">x</a>'


def test_new_tab_links_get_noopener() -> None:
    assert (
        clean_html('<a href="https://a.test" target="_blank">x</a>')
        == '<a href="https://a.test" target="_blank" rel="noopener noreferrer">x</a>'
    )
    assert (
        clean_html('<a href="https://a.test" target="_blank" rel="nofollow evil">x</a>')
        == '<a href="https://a.test" target="_blank" rel="nofollow noopener noreferrer">x</a>'
    )
    # A link in the same tab keeps its referrer.
    assert clean_html('<a href="/x">x</a>') == '<a href="/x">x</a>'
    assert clean_html('<a href="/x" target="top">x</a>') == '<a href="/x">x</a>'


def test_the_legal_templates_survive() -> None:
    """A page started from a legal template keeps its markup when saved."""
    for template in LEGAL_TEMPLATES:
        html = render_legal_template(template.slug, {})
        cleaned = clean_html(html) or ""
        tags = re.compile(r"<([a-z0-9]+)")
        assert tags.findall(cleaned) == tags.findall(html), template.slug
        assert 'class="prose__' in cleaned or "prose__" not in html


def test_fields_and_translations_helpers() -> None:
    values = {"title": "<b>t</b>", "body_html": "<p onclick='x'>a</p>", "n": 3}
    assert clean_html_fields(values, ("body_html", "n")) == {
        "title": "<b>t</b>",
        "body_html": "<p>a</p>",
        "n": 3,
    }
    assert clean_html_translations(None, ("body_html",)) == {}
    assert clean_html_translations(
        {"en": {"body_html": "<script>x</script><p>a</p>", "_refresh": True}},
        ("body_html",),
    ) == {"en": {"body_html": "<p>a</p>", "_refresh": True}}
