"""The API is language-agnostic: an error is a code, details and an English
fallback message; the frontends translate the code from the shared catalogue
``shared/utils/src/apiErrors/{en,fr}.json`` (decision of 18/11/2026).

This test keeps it so: every code the backend raises has its English and
French text, the placeholders of a text are details the raise provides, and
no message is written in French any more.
"""

from __future__ import annotations

import ast
import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from app.core.errors import AppError, fill_placeholders

BACKEND = Path(__file__).resolve().parents[2]
APP = BACKEND / "app"
CATALOGUE = BACKEND.parent / "shared" / "utils" / "src" / "apiErrors"
PLACEHOLDER = re.compile(r"\{([a-z_][a-z0-9_]*)\}")
FRENCH = re.compile(r"[éèàçêùâîôûœ«»]")
#: Words an English sentence does not hold two of (quoted labels set apart).
FRENCH_WORDS = re.compile(
    r"\b(le|la|les|des|une|du|aux|est|sont|pour|avec|dans|sur|pas|qui|que|cette"
    r"|ce|ces|au|ou|et|un|ne|se|par|leur)\b|\b[ldnsjcm]['’]\w",
    re.IGNORECASE,
)
QUOTED = re.compile(r"«[^»]*»|“[^”]*”|``[^`]*``|`[^`]*`")


def _reads_as_french(text: str) -> bool:
    """A text without accents can be French all the same (« Le panier est
    vide »): two French function words outside a quoted label give it away."""
    bare = QUOTED.sub(" ", text)
    return len({found.group(0).lower() for found in FRENCH_WORDS.finditer(bare)}) >= 2


def _catalogue(lang: str) -> dict[str, str]:
    path = CATALOGUE / f"{lang}.json"
    if not path.exists():  # pragma: no cover - run outside the monorepo
        pytest.skip("shared catalogue not available here")
    data: dict[str, str] = json.loads(path.read_text())
    return data


def _text(node: ast.AST | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(
            str(v.value) if isinstance(v, ast.Constant) else "{}" for v in node.values
        )
    if isinstance(node, ast.BinOp):
        return (_text(node.left) or "") + (_text(node.right) or "")
    if isinstance(node, ast.IfExp):
        return (_text(node.body) or "") + (_text(node.orelse) or "")
    return None


def _base_name(node: ast.expr) -> str | None:
    return getattr(node, "id", None) or getattr(node, "attr", None)


def _coded_errors(trees: list[ast.Module]) -> set[str]:
    """``AppError`` and the backend's classes deriving from it, raised by
    name with a code (``FileImportError(code=…)``)."""
    classes = [
        (node.name, {_base_name(base) for base in node.bases})
        for tree in trees
        for node in ast.walk(tree)
        if isinstance(node, ast.ClassDef)
    ]
    names = {"AppError"}
    grown = True
    while grown:
        grown = False
        for name, bases in classes:
            if name not in names and bases & names:
                names.add(name)
                grown = True
    return names


def _is_super_init(node: ast.Call) -> bool:
    """``super().__init__(…)``: a subclass of ``AppError`` passing its code."""
    func = node.func
    return (
        isinstance(func, ast.Attribute)
        and func.attr == "__init__"
        and isinstance(func.value, ast.Call)
        and _base_name(func.value.func) == "super"
    )


def _raises() -> list[dict[str, Any]]:
    """Every ``AppError(code=…, message=…, details={…})`` of the backend
    (and of its subclasses), plus the codes built by the helpers (rate
    limits, gift card states, the ``_invalid`` helpers of the homepage and
    the media)."""
    found: list[dict[str, Any]] = []
    sources = [
        (path, ast.parse(path.read_bytes()))
        for path in sorted(APP.rglob("*.py"))
        if "tests" not in path.parts and "alembic" not in path.parts
    ]
    coded = _coded_errors([tree for _, tree in sources])
    for path, tree in sources:
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            kw = {k.arg: k.value for k in node.keywords}
            if name in coded or _is_super_init(node):
                code = kw.get("code")
                details = kw.get("details")
                keys = (
                    {str(k.value) for k in details.keys if isinstance(k, ast.Constant)}
                    if isinstance(details, ast.Dict)
                    else None  # built elsewhere: not checked
                )
                codes: list[str] = []
                if isinstance(code, ast.Constant):
                    codes = [str(code.value)]
                elif isinstance(code, ast.IfExp):
                    codes = [
                        str(c.value)
                        for c in (code.body, code.orelse)
                        if isinstance(c, ast.Constant)
                    ]
                for value in codes:
                    found.append(
                        {
                            "where": f"{path.relative_to(BACKEND)}:{node.lineno}",
                            "code": value,
                            "message": _text(kw.get("message")),
                            "details": keys,
                        }
                    )
            elif name == "rate_limited" and node.args:
                scope = node.args[0]
                if isinstance(scope, ast.Constant):
                    found.append(
                        {
                            "where": f"{path.relative_to(BACKEND)}:{node.lineno}",
                            "code": f"{scope.value!s}.rate_limited",
                            "message": None,
                            "details": {"scope", "window_seconds"},
                        }
                    )
            elif name == "_invalid":
                code_kw = kw.get("code")
                code_value = str(
                    code_kw.value
                    if isinstance(code_kw, ast.Constant)
                    else node.args[1].value
                    if len(node.args) > 1 and isinstance(node.args[1], ast.Constant)
                    else "media.invalid"
                )
                found.append(
                    {
                        "where": f"{path.relative_to(BACKEND)}:{node.lineno}",
                        "code": code_value,
                        "message": _text(node.args[0]) if node.args else None,
                        "details": None,
                    }
                )
    for state in ("redeemed", "expired", "cancelled"):
        found.append(
            {
                "where": "gift_cards.py",
                "code": f"gift_card.{state}",
                "message": None,
                "details": {"state"},
            }
        )
    return found


def test_both_catalogues_have_the_same_codes() -> None:
    en, fr = _catalogue("en"), _catalogue("fr")
    assert set(en) == set(fr)
    for code in en:
        assert set(PLACEHOLDER.findall(en[code])) == set(
            PLACEHOLDER.findall(fr[code])
        ), code


def test_subclasses_of_app_error_are_scanned() -> None:
    """The coded errors raised by their own name are checked too."""
    codes = {r["code"] for r in _raises()}
    assert "supplier.import.xls_unsupported" in codes  # FileImportError(…)
    assert "supplier.import.too_many_rows" in codes  # super().__init__(…)
    assert "supplier.feed.http_error" in codes  # FeedError(…)
    assert "supplier.import.row.sku_missing" in codes  # CellError(…)


def test_every_raised_code_is_in_the_catalogue() -> None:
    en = _catalogue("en")
    missing = sorted({r["code"] for r in _raises()} - set(en))
    assert missing == [], (
        f"Add these codes to shared/utils/src/apiErrors/en.json and fr.json: {missing}"
    )


def test_placeholders_are_details_the_raise_provides() -> None:
    en = _catalogue("en")
    wrong = [
        (
            r["where"],
            r["code"],
            sorted(set(PLACEHOLDER.findall(en[r["code"]])) - r["details"]),
        )
        for r in _raises()
        if r["code"] in en
        and r["details"] is not None
        and set(PLACEHOLDER.findall(en[r["code"]])) - r["details"]
    ]
    assert wrong == []


def test_no_error_message_is_written_in_french() -> None:
    french = [
        (r["where"], r["code"], r["message"])
        for r in _raises()
        if r["message"] and FRENCH.search(r["message"])
    ]
    assert french == [], "Fallback messages are English (the catalogue's text)"


def _raised_texts() -> list[tuple[str, str]]:
    """Every string literal inside a ``raise`` statement of the backend."""
    found: list[tuple[str, str]] = []
    for path in sorted(APP.rglob("*.py")):
        if "tests" in path.parts or "alembic" in path.parts:
            continue
        for node in ast.walk(ast.parse(path.read_bytes())):
            if not isinstance(node, ast.Raise) or node.exc is None:
                continue
            found.extend(
                (f"{path.relative_to(BACKEND)}:{part.lineno}", part.value)
                for part in ast.walk(node.exc)
                if isinstance(part, ast.Constant) and isinstance(part.value, str)
            )
    return found


def test_no_raised_text_is_written_in_french() -> None:
    """The text of a ``ValueError`` leaves the server too: in the 422 of a
    validator, or as the message of the ``AppError`` a route wraps it in
    (``message=str(exc)``), which the scan of the literal messages above
    cannot see."""
    french = [
        (where, text)
        for where, text in _raised_texts()
        if FRENCH.search(text) or _reads_as_french(text)
    ]
    assert french == [], "Exception texts are English"


def _schema_texts(node: Any, path: str = "") -> Iterator[tuple[str, str]]:
    """Every ``description``, ``title`` and ``summary`` of the OpenAPI schema."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key in ("description", "title", "summary") and isinstance(value, str):
                yield f"{path}/{key}", value
            else:
                yield from _schema_texts(value, f"{path}/{key}")
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from _schema_texts(value, f"{path}/{index}")


def test_the_french_detector_knows_both_languages() -> None:
    assert _reads_as_french("Le panier est vide")
    assert _reads_as_french("Aucune URL de webhook pour ce depart")
    assert not _reads_as_french("The cart is empty.")
    assert not _reads_as_french("Use “Passer à la suite” to move the parcel on.")


def test_the_openapi_schema_is_written_in_english() -> None:
    """Descriptions of fields, parameters and routes: an English sentence may
    quote a label of the interface, it is not written in French."""
    from app.main import app

    french = [
        (where, text)
        for where, text in _schema_texts(app.openapi())
        if _reads_as_french(text)
    ]
    assert french == [], "The OpenAPI schema is in English"


def test_placeholders_are_filled_from_the_details() -> None:
    error = AppError(
        code="cart.stock.insufficient",
        status_code=409,
        message="“{product_name}”: only {available} left.",
        details={"product_name": "Écran", "available": 2},
    )
    assert error.message == "“Écran”: only 2 left."
    assert fill_placeholders("{missing} stays", {}) == "{missing} stays"


@pytest.mark.asyncio
async def test_the_message_does_not_follow_the_callers_language() -> None:
    from starlette.requests import Request

    from app.core.errors import app_error_handler

    request = Request(
        {
            "type": "http",
            "headers": [(b"accept-language", b"fr-FR,fr;q=0.9")],
            "method": "GET",
            "path": "/",
        }
    )
    response = await app_error_handler(
        request, AppError(code="cart.empty", message="Your cart is empty.")
    )
    body = json.loads(bytes(response.body))
    assert body["error"] == {
        "code": "cart.empty",
        "message": "Your cart is empty.",
        "details": {},
    }
