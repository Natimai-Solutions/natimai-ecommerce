"""Supplier catalogue import from a CSV or Excel file.

A ``file`` supplier has no API: it sends a spreadsheet. This module reads it
(CSV with its delimiter detected; ``.xlsx`` through openpyxl), applies the
**column mapping** declared on the supplier (``Supplier.column_mapping``:
``{internal field: file header}``) and produces the
:class:`~app.features.integrations.suppliers.base.NormalizedProductData` the
orchestrator handles exactly like a page of an API catalogue.

Numbers are read in French as in English notation: thousands spaces and
non-breaking spaces ignored, decimal comma or point, currency symbols
removed. An unreadable row is reported, never dropped silently.

A refused file raises :class:`FileImportError` and a rejected row is a
:class:`RowError`: both carry a stable code, its English text and the
details filling it (shared catalogue ``apiErrors``), for the admin to show
them in its own language.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

from app.core.errors import AppError
from app.features.integrations.models.supplier import (
    FILE_MAPPING_REQUIRED,
    FILE_MAPPING_TARGETS,
)
from app.features.integrations.suppliers.base import NormalizedProductData

#: Extensions read by openpyxl; anything else is read as CSV.
EXCEL_EXTENSIONS: tuple[str, ...] = (".xlsx", ".xlsm")


async def max_rows_setting(session: Any = None) -> int:
    """Most rows an import accepts (the worker's memory guard), runtime
    setting ``supplier_file_import_max_rows`` (R5); files above
    ``supplier_file_import_inline_max_rows`` are imported in the background,
    not in the request."""
    from app.core import runtime_settings

    return int(await runtime_settings.get("supplier_file_import_max_rows", session))


_DELIMITERS = ",;\t|"
_NUMBER_JUNK_RE = re.compile(r"[^\d,.\-]")
_NUMERIC_TARGETS = frozenset({"price", "quantity", "weight"})

# Spellings accepted for the refurbished-lot columns (case-insensitive).
_CONDITION_ALIASES = {
    "new": "new",
    "neuf": "new",
    "neuve": "new",
    "refurbished": "refurbished",
    "refurb": "refurbished",
    "reconditionne": "refurbished",
    "reconditionné": "refurbished",
    "occasion": "refurbished",
}
_AVAILABILITY_ALIASES = {
    "stock": "stock",
    "on_demand": "on_demand",
    "sur commande": "on_demand",
    "continuous": "continuous",
    "continu": "continuous",
    "lot": "lot",
}


class FileImportError(AppError, ValueError):
    """A file that cannot be imported: unreadable, refused or whose mapping
    does not fit. A stable ``code``, its English ``message`` and the
    ``details`` filling it; ``status_code`` is the API's answer (400)."""


class CellError(AppError, ValueError):
    """A cell that cannot be read: its row is rejected (:class:`RowError`)."""


def _parse_choice(value: str | None, aliases: dict[str, str], label: str) -> str | None:
    if value is None:
        return None
    key = value.strip().lower()
    if key not in aliases:
        raise CellError(
            code="supplier.import.row.unknown_value",
            message="{field}: unknown value “{value}”.",
            details={"field": label, "value": value},
        )
    return aliases[key]


def _parse_decimal(value: str | None, label: str) -> Decimal | None:
    try:
        return parse_number(value)
    except ValueError as exc:
        raise CellError(
            code="supplier.import.row.number_unreadable",
            message="{field}: unreadable number “{value}”.",
            details={"field": label, "value": value},
        ) from exc


def _parse_int(
    value: str | None, label: str, *, maximum: int | None = None
) -> int | None:
    if value is None:
        return None
    number = _parse_decimal(value, label)
    if number is None:
        return None
    if number < 0 or number != number.to_integral_value():
        raise CellError(
            code="supplier.import.row.integer_expected",
            message="{field}: a positive whole number is expected.",
            details={"field": label},
        )
    if maximum is not None and number > maximum:
        raise CellError(
            code="supplier.import.row.above_maximum",
            message="{field}: at most {maximum}.",
            details={"field": label, "maximum": maximum},
        )
    return int(number)


@dataclass(slots=True)
class ParsedFile:
    """Raw tabular content: headers and rows (text values)."""

    headers: list[str]
    rows: list[dict[str, str]]
    total_rows: int


@dataclass(slots=True)
class RowError:
    """A rejected row and why (1-based number, header row included): the
    code of the shared catalogue, its English text and its details."""

    row_number: int
    code: str
    message: str
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class FileImportResult:
    """What :func:`rows_to_products` produces."""

    products: list[NormalizedProductData]
    errors: list[RowError] = field(default_factory=list)


def _clean_header(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _decode_csv(content: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise FileImportError(
        code="supplier.import.encoding_unknown",
        message="The file's encoding is not recognised (UTF-8 or Windows-1252).",
    )


def _read_csv(content: bytes, *, max_rows: int | None) -> ParsedFile:
    text = _decode_csv(content)
    sample = text[:4096]
    try:
        dialect: Any = csv.Sniffer().sniff(sample, delimiters=_DELIMITERS)
    except csv.Error:
        dialect = csv.excel
        if sample.count(";") > sample.count(","):
            dialect = csv.excel_tab if "\t" in sample else _semicolon_dialect()
    reader = csv.reader(io.StringIO(text), dialect)
    headers: list[str] = []
    rows: list[dict[str, str]] = []
    total = 0
    for raw in reader:
        if not headers:
            if not any(cell.strip() for cell in raw):
                continue
            headers = [_clean_header(cell) for cell in raw]
            continue
        if not any(cell.strip() for cell in raw):
            continue
        total += 1
        if max_rows is not None and len(rows) >= max_rows:
            continue
        rows.append(
            {
                headers[i]: (raw[i].strip() if i < len(raw) else "")
                for i in range(len(headers))
                if headers[i]
            }
        )
    if not headers:
        raise FileImportError(
            code="supplier.import.no_header_row",
            message="The file has no header row.",
        )
    return ParsedFile(headers=[h for h in headers if h], rows=rows, total_rows=total)


def _semicolon_dialect() -> type[csv.Dialect]:
    class _Semicolon(csv.excel):
        delimiter = ";"

    return _Semicolon


#: A .xlsx is a zip: a few kilobytes can inflate to gigabytes (audit
#: 2026-11). Checked from the zip directory before openpyxl reads anything.
# The worker has 512 Mo: openpyxl loads the shared strings whole.
MAX_XLSX_UNCOMPRESSED_BYTES = 120 * 1024 * 1024
MAX_XLSX_ENTRIES = 2000


def _check_zip_bomb(content: bytes) -> None:
    import zipfile

    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            entries = archive.infolist()
    except zipfile.BadZipFile as exc:
        raise _unreadable_excel(exc) from exc
    if len(entries) > MAX_XLSX_ENTRIES:
        raise FileImportError(
            code="supplier.import.excel.too_many_parts",
            message="Workbook refused: too many internal parts.",
            details={"max_entries": MAX_XLSX_ENTRIES},
        )
    if sum(entry.file_size for entry in entries) > MAX_XLSX_UNCOMPRESSED_BYTES:
        raise FileImportError(
            code="supplier.import.excel.too_large",
            message="Workbook refused: more than {max_mb} MB once uncompressed.",
            details={"max_mb": MAX_XLSX_UNCOMPRESSED_BYTES // (1024 * 1024)},
        )


def _unreadable_excel(exc: Exception) -> FileImportError:
    return FileImportError(
        code="supplier.import.unreadable",
        message="The file could not be read.",
        details={"error": str(exc)},
    )


def _read_excel(content: bytes, *, max_rows: int | None) -> ParsedFile:
    _check_zip_bomb(content)
    try:
        from openpyxl import load_workbook
    except ImportError as exc:  # pragma: no cover - dependency declared
        raise FileImportError(
            code="supplier.import.excel.unsupported",
            message="Excel files cannot be read: openpyxl is not installed.",
        ) from exc

    try:
        workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception as exc:  # noqa: BLE001 - openpyxl raises many types
        raise _unreadable_excel(exc) from exc

    sheet = workbook.worksheets[0] if workbook.worksheets else None
    if sheet is None:
        raise FileImportError(
            code="supplier.import.excel.no_sheet",
            message="The workbook has no sheet.",
        )

    headers: list[str] = []
    rows: list[dict[str, str]] = []
    total = 0
    for raw in sheet.iter_rows(values_only=True):
        cells = [_cell_text(v) for v in raw]
        if not headers:
            if not any(cells):
                continue
            headers = cells
            continue
        if not any(cells):
            continue
        total += 1
        if max_rows is not None and len(rows) >= max_rows:
            continue
        rows.append(
            {
                headers[i]: (cells[i] if i < len(cells) else "")
                for i in range(len(headers))
                if headers[i]
            }
        )
    workbook.close()
    if not headers:
        raise FileImportError(
            code="supplier.import.excel.no_header_row",
            message="The sheet has no header row.",
        )
    return ParsedFile(headers=[h for h in headers if h], rows=rows, total_rows=total)


def _cell_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def read_tabular_file(
    content: bytes, filename: str, *, max_rows: int | None = None
) -> ParsedFile:
    """Read a CSV file or an Excel workbook as text rows.

    ``max_rows`` caps the rows kept (``total_rows`` counts them all).
    """
    if not content:
        raise FileImportError(
            code="supplier.import.empty_file", message="The file is empty."
        )
    lowered = filename.lower()
    if lowered.endswith(EXCEL_EXTENSIONS):
        return _read_excel(content, max_rows=max_rows)
    if lowered.endswith(".xls"):
        raise FileImportError(
            code="supplier.import.xls_unsupported",
            message=(
                "The .xls format (Excel 97-2003) is not supported: "
                "save the file as .xlsx or CSV."
            ),
        )
    return _read_csv(content, max_rows=max_rows)


async def read_scanned_tabular_file(
    content: bytes, filename: str, *, max_rows: int | None = None
) -> ParsedFile:
    """:func:`read_tabular_file` after the antivirus (audit 2026-11): a
    supplier catalogue, uploaded or downloaded, is a file from outside like
    any attachment. Refused when infected."""
    from app.features.attachment.antivirus.base import AntivirusError
    from app.features.attachment.antivirus.factory import get_antivirus_scanner

    try:
        scan = await get_antivirus_scanner().scan_bytes(content)
    except AntivirusError as exc:
        # Refused either way; said in words instead of a bare 500.
        raise FileImportError(
            code="supplier.import.antivirus_unavailable",
            message="Antivirus unavailable: the file could not be checked, try again.",
        ) from exc
    if not scan.is_clean:
        raise FileImportError(
            code="supplier.import.infected",
            message="The file was rejected by the antivirus.",
            details={"signature": scan.signature},
        )
    return read_tabular_file(content, filename, max_rows=max_rows)


def validate_mapping(
    mapping: dict[str, str] | None, headers: list[str] | None = None
) -> list[str]:
    """Check a mapping; returns its problems, in English (empty = valid)."""
    problems: list[str] = []
    if not mapping:
        return ["No column mapping defined"]
    for target in FILE_MAPPING_REQUIRED:
        if not mapping.get(target):
            problems.append(f"Required field “{target}” is not mapped")
    for target, column in mapping.items():
        if target not in FILE_MAPPING_TARGETS:
            problems.append(f"Unknown internal field “{target}”")
        elif headers is not None and column and column not in headers:
            problems.append(f"Column “{column}” (for {target}) is not in the file")
    return problems


def parse_number(value: str | None) -> Decimal | None:
    """Read “1 234,50”, “1,234.50”, “12.5 €” or “12” as a Decimal
    (``ValueError`` when it is not a number)."""
    if value is None:
        return None
    text = value.replace(" ", "").replace(" ", "").replace(" ", "").strip()
    text = _NUMBER_JUNK_RE.sub("", text)
    if not text:
        return None
    if "," in text and "." in text:
        # The last separator is the decimal one, the other the thousands.
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif "," in text:
        # A single comma is the decimal one (“12,5”). An English “1,234”
        # reads 1.234: a supplier writing so also writes a decimal point,
        # which the previous branch covers.
        if text.count(",") > 1:
            text = text.replace(",", "")
        else:
            text = text.replace(",", ".")
    try:
        return Decimal(text)
    except InvalidOperation as exc:
        raise ValueError(f"unreadable number: {value!r}") from exc


def rows_to_products(
    rows: list[dict[str, str]],
    mapping: dict[str, str],
    *,
    default_currency: str | None = None,
) -> FileImportResult:
    """Apply the mapping to the rows; the unreadable ones go to ``errors``."""
    products: list[NormalizedProductData] = []
    errors: list[RowError] = []

    def _get(row: dict[str, str], target: str) -> str | None:
        column = mapping.get(target)
        if not column:
            return None
        value = row.get(column)
        if value is None:
            return None
        value = value.strip()
        return value or None

    for index, row in enumerate(rows, start=2):  # row 1 = headers
        try:
            sku = _get(row, "supplier_sku")
            name = _get(row, "name")
            if not sku:
                raise CellError(
                    code="supplier.import.row.sku_missing",
                    message="Empty supplier reference (supplier_sku).",
                )
            if not name:
                raise CellError(
                    code="supplier.import.row.name_missing",
                    message="Empty name (name).",
                )

            numeric = {
                target: _parse_decimal(_get(row, target), target)
                for target in _NUMERIC_TARGETS
            }
            price = numeric["price"]
            quantity = numeric["quantity"]
            weight = numeric["weight"]
            if price is not None and price < 0:
                raise CellError(
                    code="supplier.import.row.negative_price",
                    message="price: a price cannot be negative.",
                )
            if quantity is not None and quantity < 0:
                raise CellError(
                    code="supplier.import.row.negative_quantity",
                    message="quantity: a quantity cannot be negative.",
                )

            currency = (_get(row, "currency") or default_currency or "").upper() or None

            products.append(
                NormalizedProductData(
                    supplier_sku=sku,
                    name=name[:100],
                    description=(_get(row, "description") or None),
                    manufacturer=_get(row, "manufacturer"),
                    vendor_part_number=_get(row, "vendor_part_number"),
                    category=_get(row, "category"),
                    subcategory=_get(row, "subcategory"),
                    price=price,
                    quantity=quantity,
                    currency=currency,
                    weight=float(weight) if weight is not None else None,
                    image_url=_get(row, "image_url"),
                    spec_url=_get(row, "spec_url"),
                    upc=_get(row, "upc"),
                    ean=_get(row, "ean"),
                    condition=_parse_choice(
                        _get(row, "condition"), _CONDITION_ALIASES, "condition"
                    ),
                    condition_grade=(_get(row, "condition_grade") or "").upper()[:5]
                    or None,
                    battery_health_pct=_parse_int(
                        _get(row, "battery_health_pct"),
                        "battery_health_pct",
                        maximum=100,
                    ),
                    os_licence=_get(row, "os_licence"),
                    warranty_months=_parse_int(
                        _get(row, "warranty_months"), "warranty_months"
                    ),
                    availability_mode=_parse_choice(
                        _get(row, "availability_mode"),
                        _AVAILABILITY_ALIASES,
                        "availability_mode",
                    ),
                    extra={"source": "file", "row_number": index},
                )
            )
        except CellError as exc:
            errors.append(
                RowError(
                    row_number=index,
                    code=exc.code,
                    message=exc.message,
                    details=exc.details,
                )
            )

    return FileImportResult(products=products, errors=errors)
