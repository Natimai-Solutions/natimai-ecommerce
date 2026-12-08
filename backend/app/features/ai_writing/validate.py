"""The checker: compares a draft with its fact sheet, without AI.

Run on every generated field and again on the final text a human accepts.
A **blocking** issue keeps the field from being accepted as is (it must be
edited, then it is checked again): a price or a currency, contact details or
a link, a compatibility no fact or link supports, a length over the column.
A **warning** is shown and does not block: a number or a reference absent
from the facts, a watched claim (« le meilleur », « silencieux »…) without a
fact, an unknown fact id, a text too close to the Icecat source, a value of
one variant only in a shared text, an unexpected language, HTML removed.

The checker proves agreement with the data, not with reality: an Ingram or
Icecat error goes through. Hence the human review.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any

from app.core.html_clean import clean_html
from app.features.ai_writing.facts import (
    FactIndex,
    FactSheet,
    neutralise,
    norm_number,
    norm_reference,
    numbers_with_units,
    references,
)
from app.features.ai_writing.registry import FieldSpec
from app.features.ai_writing.schemas import (
    BLOG_FIELD_SPECS,
    BLOG_PRODUCT_LABEL_MAX,
    FEATURE_MAX_LENGTH,
    FEATURES_MAX,
    FEATURES_MIN,
    FIELD_LIMITS,
    TRANSLATED_FEATURE_MAX_LENGTH,
    TRANSLATION_LIMITS,
)

_BLOG_SPECS: dict[str, FieldSpec] = {f.name: f for f in BLOG_FIELD_SPECS}

# --- blocking ---------------------------------------------------------------

_PRICE = [
    re.compile(r"\bXPF\b", re.IGNORECASE),
    re.compile(r"\bF\s?CFP\b|\bCFP\b", re.IGNORECASE),
    re.compile(r"[€$£¥]"),
    re.compile(r"\b(?:EUR|USD)\b"),
    # « 12 000 F », « 12.000 F », « 990 F » (not « Wi-Fi », not « °F »)
    re.compile(r"(?<![°\w])\d{1,3}(?:[   .]\d{3})*\s?F\b(?![-\w])"),
    re.compile(r"\b(?:prix|tarifs?|price[sd]?|pricing|co[uû]te?s?)\b", re.IGNORECASE),
    re.compile(r"\bà\s+partir\s+de\s+\d", re.IGNORECASE),
]
_CONTACT = [
    re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"),
    re.compile(r"\bhttps?://|\bwww\.", re.IGNORECASE),
    re.compile(
        r"\b[\w-]{2,}\.(?:com|fr|pf|net|org|io|shop|eu|info|biz)\b(?!-)",
        re.IGNORECASE,
    ),
    re.compile(r"\+\d{2,3}[\s.]?\d{2}"),
    re.compile(r"(?<![\w.,])(?:\d{2}[ .]){3,4}\d{2}(?![\w.,])"),
    re.compile(r"<a\b", re.IGNORECASE),
]
_COMPAT = re.compile(
    r"\b(?:compatibles?\s+avec|fonctionne\s+avec|compatible\s+with|works\s+with)"
    r"\s+([^.;:\n]{2,80})",
    re.IGNORECASE,
)
_STOP = {
    "les",
    "des",
    "tous",
    "toutes",
    "la",
    "le",
    "et",
    "ou",
    "de",
    "du",
    "un",
    "une",
    "the",
    "and",
    "with",
    "vos",
    "votre",
    "nos",
    "notre",
    "sur",
    "pour",
    "plupart",
    "nombreux",
    "nombreuses",
    "appareils",
    "modèles",
    "systèmes",
}

# --- warnings ---------------------------------------------------------------

#: Claims that need a fact (lower case; matched on word boundaries).
WATCHED_CLAIMS: tuple[str, ...] = (
    "le plus",
    "la plus",
    "les plus",
    "meilleur",
    "meilleure",
    "idéal pour",
    "idéale pour",
    "parfait pour",
    "parfaite pour",
    "silencieux",
    "silencieuse",
    "garantie",
    "garanti",
    "en stock",
    "disponible",
    "livraison",
    "livré",
    "promotion",
    "leader",
    "révolutionnaire",
    "incomparable",
    "inégalé",
    "ultra-rapide",
    "n°1",
    "numéro un",
    "best",
)
KNOWN_BRANDS: tuple[str, ...] = (
    "hp",
    "hpe",
    "dell",
    "lenovo",
    "asus",
    "acer",
    "apple",
    "samsung",
    "microsoft",
    "logitech",
    "cisco",
    "ubiquiti",
    "tp-link",
    "netgear",
    "intel",
    "amd",
    "nvidia",
    "epson",
    "canon",
    "brother",
    "kingston",
    "seagate",
    "western digital",
    "sony",
    "lg",
    "philips",
    "benq",
    "msi",
    "synology",
    "qnap",
    "apc",
    "eaton",
    "zebra",
    "jabra",
    "poly",
    "fortinet",
    "xerox",
    "lexmark",
    "toshiba",
    "huawei",
    "xiaomi",
    "d-link",
    "aruba",
    "crucial",
    "sandisk",
    "corsair",
    "razer",
    "steelseries",
    "viewsonic",
)
_EN_WORDS = re.compile(
    r"\b(the|and|with|for|your|this|that|is|are|of|to|in|on|from)\b", re.IGNORECASE
)
_FR_WORDS = re.compile(
    r"\b(le|la|les|et|avec|pour|votre|vous|ce|cette|est|sont|de|des|du|un|une|dans)\b",
    re.IGNORECASE,
)
_UNIT_ONLY = re.compile(
    r"^\d+(?:[.,]\d+)?(?:go|gb|to|tb|mo|mb|ghz|mhz|hz|w|wh|mah|v|mm|cm|kg|g|"
    r"ms|dpi|ppm|k|p|mp|nits|rpm|gbps|mbps|bit|bits)$",
    re.IGNORECASE,
)
_ALLOWED_TAGS = re.compile(
    r"<(?!/?(?:p|h2|h3|ul|ol|li|strong|em|br)\b)[a-z][^>]*>", re.IGNORECASE
)

#: A placeholder the model leaves for a person (« [à compléter : garantie] »):
#: it must be filled in or removed before the text is published.
_PLACEHOLDER = re.compile(r"\[\s*à\s+compléter[^\]]*\]?", re.IGNORECASE)
#: Warranty and after-sales claims: on a brand (or a « Notre sélection »
#: line) only a fact typed by a person (an ``H`` line) may support them —
#: the catalogue knows nothing of the brand's service.
_SERVICE_CLAIM = re.compile(
    r"\bgaranti(?:e|es|s)?\b|\bSAV\b|service\s+apr[èe]s[-\s]vente|"
    r"\br[ée]parations?\b|\bassistance\b|support\s+technique|"
    r"pi[èe]ces\s+d[ée]tach[ée]es|\bsur\s+site\b|\bretour\s+atelier\b|"
    r"\bpr[êe]t\s+de\s+mat[ée]riel\b|revendeur\s+agr[ée][ée]|"
    r"\bpartenaire\s+(?:officiel|agr[ée][ée]|certifi[ée])|\bwarranty\b",
    re.IGNORECASE,
)
SERVICE_CLAIM_KINDS = frozenset({"brand", "brand_highlight"})

#: Overlap of 5-word shingles with an Icecat text beyond which the text is
#: duplicate content.
SOURCE_OVERLAP_MAX = 0.5


@dataclass(frozen=True)
class Issue:
    field: str
    code: str
    blocking: bool
    detail: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _plain(value: str) -> str:
    return neutralise(value)


def _shingles(text: str, n: int = 5) -> set[tuple[str, ...]]:
    words = re.findall(r"\w+", text.lower())
    return {tuple(words[i : i + n]) for i in range(max(0, len(words) - n + 1))}


def source_overlap(text: str, sources: list[str]) -> float:
    """Share of the 5-word shingles of ``text`` found in one source text."""
    mine = _shingles(text)
    if not mine:
        return 0.0
    return max(
        (len(mine & _shingles(source)) / len(mine) for source in sources), default=0.0
    )


def _in_facts(phrase: str, sheet: FactSheet) -> bool:
    return phrase.lower() in sheet.index.text


def _compat_supported(target: str, sheet: FactSheet) -> bool:
    words = [
        w
        for w in re.findall(r"[\w+-]+", target.lower())
        if len(w) >= 2 and w not in _STOP
    ]
    if not words:
        return True
    haystack = sheet.index.text + " " + " ".join(sheet.linked).lower()
    return all(word in haystack for word in words)


def _service_supported(sheet: FactSheet) -> bool:
    """A person typed a warranty or after-sales fact for this request, in
    the H lines or in the shop's instructions (C1)."""
    return any(_SERVICE_CLAIM.search(f.value) for f in (*sheet.human, *sheet.shop))


def _check_text(
    field: str,
    raw: str,
    sheet: FactSheet,
    *,
    lang: str,
    service_claims: bool | None = None,
) -> list[Issue]:
    issues: list[Issue] = []
    text = _plain(raw)
    claims = (
        sheet.kind in SERVICE_CLAIM_KINDS if service_claims is None else service_claims
    )

    placeholder = _PLACEHOLDER.search(text)
    if placeholder:
        issues.append(Issue(field, "placeholder", True, placeholder.group(0)[:80]))
    if claims and not _service_supported(sheet):
        service = _SERVICE_CLAIM.search(_PLACEHOLDER.sub(" ", text))
        if service:
            issues.append(
                Issue(field, "service_claim_without_fact", False, service.group(0))
            )

    for pattern in _PRICE:
        match = pattern.search(text)
        if match:
            issues.append(Issue(field, "price", True, match.group(0)))
            break
    for pattern in _CONTACT:
        match = pattern.search(raw if pattern.pattern.startswith("<a") else text)
        if match:
            issues.append(Issue(field, "contact", True, match.group(0)))
            break
    for match in _COMPAT.finditer(text):
        target = match.group(1).strip()
        if not _compat_supported(target, sheet):
            issues.append(Issue(field, "unsupported_compatibility", True, target[:80]))

    seen: set[str] = set()
    for number, _unit, written in numbers_with_units(text):
        if number not in sheet.index.numbers and written not in seen:
            seen.add(written)
            issues.append(Issue(field, "number_not_in_facts", False, written))
    for ref in references(text):
        if _UNIT_ONLY.match(ref) or ref in seen:
            continue
        norm = norm_reference(ref)
        if norm in sheet.index.references or norm_number(ref) in sheet.index.numbers:
            continue
        if norm.lower() in re.sub(r"[^a-z0-9]", "", sheet.index.text):
            continue
        seen.add(ref)
        issues.append(Issue(field, "reference_not_in_facts", False, ref))
    lowered = text.lower()
    for brand in KNOWN_BRANDS:
        if re.search(
            rf"(?<![\w-]){re.escape(brand)}(?![\w-])", lowered
        ) and not re.search(
            rf"(?<![\w-]){re.escape(brand)}(?![\w-])", sheet.index.text
        ):
            issues.append(Issue(field, "brand_not_in_facts", False, brand))
    for claim in WATCHED_CLAIMS:
        if claims and claim.startswith("garanti"):
            continue  # the service check above speaks for it
        if re.search(rf"(?<!\w){re.escape(claim)}(?!\w)", lowered) and not _in_facts(
            claim, sheet
        ):
            issues.append(Issue(field, "unsupported_claim", False, claim))
    for value in sheet.variant_values:
        if len(value) >= 2 and re.search(
            rf"(?<!\w){re.escape(value.lower())}(?!\w)", lowered
        ):
            issues.append(Issue(field, "variant_specific", False, value))
    if field in {"description", "long_description"} and sheet.source_texts:
        overlap = source_overlap(text, sheet.source_texts)
        if overlap > SOURCE_OVERLAP_MAX:
            issues.append(Issue(field, "source_overlap", False, f"{overlap:.0%}"))
    if len(text) >= 80:
        en, fr = len(_EN_WORDS.findall(text)), len(_FR_WORDS.findall(text))
        if (lang == "fr" and en > fr) or (lang == "en" and fr > en):
            issues.append(Issue(field, "language", False, lang))
    return issues


def check_field(
    field: str,
    value: Any,
    sheet: FactSheet,
    *,
    lang: str = "fr",
    spec: FieldSpec | None = None,
    service_claims: bool | None = None,
) -> list[Issue]:
    """The issues of one proposed (or accepted) field.

    ``spec`` (lot 6): the content type's own field (limit, HTML, list);
    without it, the lots 1-2 view by field name (``FIELD_LIMITS``,
    ``features`` a list, ``long_description`` HTML). ``service_claims``:
    a warranty or after-sales claim needs a fact typed by a person (by
    default, on a brand and a « Notre sélection » line)."""
    issues: list[Issue] = []
    is_list = spec.list_ if spec is not None else field == "features"
    if is_list:
        item_max = spec.limit if spec is not None and spec.limit else FEATURE_MAX_LENGTH
        most = spec.max_items if spec is not None else FEATURES_MAX
        least = spec.min_items if spec is not None else FEATURES_MIN
        items = [str(v) for v in (value or [])]
        if most is not None and len(items) > most:
            issues.append(Issue(field, "too_many_items", True, str(len(items))))
        elif least is not None and len(items) < least:
            issues.append(Issue(field, "too_few_items", False, str(len(items))))
        for item in items:
            if len(item) > item_max:
                issues.append(Issue(field, "too_long", True, str(item_max)))
            issues.extend(
                _check_text(
                    field, item, sheet, lang=lang, service_claims=service_claims
                )
            )
        return _dedupe(issues)
    text = str(value or "")
    limit = spec.limit if spec is not None else FIELD_LIMITS.get(field)
    if limit is not None and len(text) > limit:
        issues.append(Issue(field, "too_long", True, str(limit)))
    is_html = spec.html if spec is not None else field == "long_description"
    if is_html and text:
        if _ALLOWED_TAGS.search(text) or (clean_html(text) or "") != text:
            issues.append(Issue(field, "html_removed", False, None))
        if re.search(r"<h1\b", text, re.IGNORECASE):
            issues.append(Issue(field, "html_removed", False, "h1"))
    issues.extend(
        _check_text(field, text, sheet, lang=lang, service_claims=service_claims)
    )
    return _dedupe(issues)


def _dedupe(issues: list[Issue]) -> list[Issue]:
    out: list[Issue] = []
    for issue in issues:
        if issue not in out:
            out.append(issue)
    return out


def check_draft(
    fields: dict[str, Any],
    facts_used: dict[str, list[str]],
    sheet: FactSheet,
    *,
    lang: str = "fr",
    specs: dict[str, FieldSpec] | None = None,
    service_claims: bool | None = None,
) -> list[Issue]:
    """Every issue of a draft: its fields, its citations, its sources
    (``specs``: the content type's fields, lot 6)."""
    issues: list[Issue] = []
    known = set(sheet.by_id())
    for field, value in fields.items():
        issues.extend(
            check_field(
                field,
                value,
                sheet,
                lang=lang,
                spec=(specs or {}).get(field),
                service_claims=service_claims,
            )
        )
        unknown = [i for i in facts_used.get(field, []) if i not in known]
        if unknown:
            issues.append(Issue(field, "unknown_fact", False, ", ".join(unknown[:5])))
    if sheet.suspicious:
        issues.append(Issue("_sheet", "source_suspicious", False, None))
    return issues


# --- translations (lot 4) ---------------------------------------------------

#: A translated field holding HTML (checked against the allow-list).
TRANSLATION_HTML_FIELDS = frozenset({"long_description", "body_html"})
#: The key prefix of a blog article's cited-product label.
PRODUCT_LABEL_PREFIX = "product_label:"


def _numbers(text: str) -> set[str]:
    """The numbers of a text, normalised (« 15,6 » = « 15.6 »)."""
    index = FactIndex()
    index.add(_plain(text))
    return index.numbers


def _refs(text: str) -> set[str]:
    return {
        norm_reference(ref)
        for ref in references(_plain(text))
        if not _UNIT_ONLY.match(ref)
    }


def translation_limit(entity_type: str, field: str) -> int | None:
    """The column limit of a translated field (``None``: no limit): lots
    1-5 by name, the others from the content type's field specs (lot 6)."""
    if field.startswith(PRODUCT_LABEL_PREFIX):
        return BLOG_PRODUCT_LABEL_MAX
    if entity_type in TRANSLATION_LIMITS:
        return TRANSLATION_LIMITS[entity_type].get(field)
    from app.features.ai_writing.registry import find_adapter

    adapter = find_adapter(entity_type)
    spec = adapter.field(field) if adapter is not None else None
    if spec is not None:
        return spec.limit
    return TRANSLATION_SPEC_LIMITS.get(entity_type, {}).get(field)


#: Translated columns that are no draft field of their type (lot 6: a
#: characteristic's label is translated only).
TRANSLATION_SPEC_LIMITS: dict[str, dict[str, int]] = {
    "spec_definition": {"label_fr": 200},
}


def translation_html(entity_type: str) -> frozenset[str]:
    """The HTML fields of a translation of ``entity_type`` (the content
    type's; lots 1-5: ``long_description`` and ``body_html``)."""
    from app.features.ai_writing.registry import find_adapter

    adapter = find_adapter(entity_type)
    if adapter is None or entity_type in TRANSLATION_LIMITS:
        return TRANSLATION_HTML_FIELDS
    return frozenset(adapter.translation_html)


#: A marker of a value the shop must fill in itself (a legal page's
#: « [À COMPLÉTER : raison sociale] »): kept verbatim by any AI text.
_LEGAL_MARKER = re.compile(r"\[\s*À\s+COMPLÉTER[^\]]*\]?")


def legal_markers(text: str | None) -> list[str]:
    """The « [À COMPLÉTER : …] » markers of a text, in order."""
    return [m.group(0) for m in _LEGAL_MARKER.finditer(text or "")]


def markers_kept(before: str | None, after: str | None) -> bool:
    """Every marker of ``before`` is in ``after``, exactly as it was."""
    remaining = after or ""
    for marker in legal_markers(before):
        if marker not in remaining:
            return False
        remaining = remaining.replace(marker, "", 1)
    return True


def _check_translated_text(
    field: str, text: str, source: str, glossary: list[str], *, lang: str
) -> list[Issue]:
    issues: list[Issue] = []
    plain, plain_source = _plain(text), _plain(source)
    # What the French does not say is not translated: a price, a contact,
    # a link added by the model blocks (a source quoting one does not).
    for patterns, code in ((_PRICE, "price"), (_CONTACT, "contact")):
        for pattern in patterns:
            haystack = text if pattern.pattern.startswith("<a") else plain
            origin = source if pattern.pattern.startswith("<a") else plain_source
            match = pattern.search(haystack)
            if match and not pattern.search(origin):
                issues.append(Issue(field, code, True, match.group(0)))
                break
    added = sorted(_numbers(text) - _numbers(source))
    dropped = sorted(_numbers(source) - _numbers(text))
    if added or dropped:
        issues.append(
            Issue(field, "number_mismatch", False, ", ".join([*added, *dropped][:6]))
        )
    missing_refs = sorted(_refs(source) - _refs(text))
    added_refs = sorted(_refs(text) - _refs(source))
    if missing_refs or added_refs:
        issues.append(
            Issue(
                field,
                "reference_mismatch",
                False,
                ", ".join([*missing_refs, *added_refs][:6]),
            )
        )
    lowered, lowered_source = plain.lower(), plain_source.lower()
    for term in glossary:
        key = term.strip().lower()
        if len(key) < 2:
            continue
        term_re = rf"(?<![\w-]){re.escape(key)}(?![\w-])"
        if re.search(term_re, lowered_source) and not re.search(term_re, lowered):
            issues.append(Issue(field, "glossary_term_missing", False, term[:80]))
    if _PLACEHOLDER.search(plain) and not _PLACEHOLDER.search(plain_source):
        # A French placeholder translated stays a placeholder (blocking on
        # publication anyway); one the model added is a problem.
        issues.append(Issue(field, "placeholder", True, None))
    if len(plain) >= 80:
        en, fr = len(_EN_WORDS.findall(plain)), len(_FR_WORDS.findall(plain))
        if (lang == "en" and fr > en) or (lang == "fr" and en > fr):
            issues.append(Issue(field, "language", False, lang))
    return issues


def check_translation(
    entity_type: str,
    field: str,
    value: Any,
    source: Any,
    glossary: list[str],
    *,
    lang: str = "en",
) -> list[Issue]:
    """The issues of one translated field against its French source: same
    numbers and references, glossary terms kept, HTML within the allow-list,
    the column's length; a price, a contact or a link the French does not
    have blocks."""
    issues: list[Issue] = []
    if isinstance(value, list) or isinstance(source, list):
        items = [str(v) for v in (value or [])]
        sources = [str(v) for v in (source or [])] if isinstance(source, list) else []
        if len(items) != len(sources):
            issues.append(
                Issue(
                    field, "item_count_mismatch", False, f"{len(items)}/{len(sources)}"
                )
            )
        for item in items:
            if len(item) > TRANSLATED_FEATURE_MAX_LENGTH:
                issues.append(
                    Issue(field, "too_long", True, str(TRANSLATED_FEATURE_MAX_LENGTH))
                )
        issues.extend(
            _check_translated_text(
                field, "\n".join(items), "\n".join(sources), glossary, lang=lang
            )
        )
        return _dedupe(issues)
    text, origin = str(value or ""), str(source or "")
    limit = translation_limit(entity_type, field)
    if limit is not None and len(text) > limit:
        issues.append(Issue(field, "too_long", True, str(limit)))
    if field in translation_html(entity_type) and text:
        if _ALLOWED_TAGS.search(text) or (clean_html(text) or "") != text:
            issues.append(Issue(field, "html_removed", False, None))
    issues.extend(_check_translated_text(field, text, origin, glossary, lang=lang))
    return _dedupe(issues)


def check_translation_draft(
    entity_type: str,
    fields: dict[str, Any],
    sources: dict[str, Any],
    glossary: list[str],
    *,
    lang: str = "en",
) -> list[Issue]:
    """Every issue of a translation draft; a source field left untranslated
    is reported too."""
    issues: list[Issue] = []
    for field, value in fields.items():
        issues.extend(
            check_translation(
                entity_type, field, value, sources.get(field), glossary, lang=lang
            )
        )
    for field in sources:
        if field not in fields:
            issues.append(Issue(field, "not_translated", False, None))
    return issues


# --- blog « Conseils » assist (lot 5) ---------------------------------------


def check_blog_field(
    field: str, value: str, sheet: FactSheet, *, lang: str = "fr"
) -> list[Issue]:
    """The issues of one text the blog assist proposes for the form: the
    article's column limits, the HTML allow-list for the body, then the
    checks of every draft (price, contact, compatibility, numbers and
    references against the cited products' facts and the article's own
    texts). Nothing blocks a save (the writer edits the form): blocking
    issues are shown in red."""
    spec = _BLOG_SPECS.get(field) or FieldSpec(field)
    return check_field(field, value, sheet, lang=lang, spec=spec)


def check_blog_fields(
    fields: dict[str, str],
    facts_used: list[str],
    sheet: FactSheet,
    *,
    lang: str = "fr",
) -> list[Issue]:
    """Every issue of the texts a blog assist proposes."""
    issues: list[Issue] = []
    for field, value in fields.items():
        issues.extend(check_blog_field(field, value, sheet, lang=lang))
    known = set(sheet.by_id())
    unknown = [i for i in facts_used if i not in known]
    if unknown and fields:
        issues.append(
            Issue(next(iter(fields)), "unknown_fact", False, ", ".join(unknown[:5]))
        )
    if sheet.suspicious:
        issues.append(Issue("_sheet", "source_suspicious", False, None))
    return issues


def blocking(issues: list[Issue], field: str | None = None) -> list[Issue]:
    return [i for i in issues if i.blocking and (field is None or i.field == field)]


__all__ = [
    "legal_markers",
    "markers_kept",
    "translation_html",
    "check_blog_field",
    "check_blog_fields",
    "PRODUCT_LABEL_PREFIX",
    "TRANSLATION_HTML_FIELDS",
    "check_translation",
    "check_translation_draft",
    "translation_limit",
    "SERVICE_CLAIM_KINDS",
    "KNOWN_BRANDS",
    "WATCHED_CLAIMS",
    "Issue",
    "blocking",
    "check_draft",
    "check_field",
    "source_overlap",
]
