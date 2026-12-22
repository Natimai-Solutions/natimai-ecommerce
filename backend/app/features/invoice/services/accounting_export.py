"""Accounting export of the issued invoices — FEC format (M3).

Produces the 18 columns of the *Fichier des Écritures Comptables* in their
imposed order, separated by vertical bars: it is the form that every French
accounting software (Sage included) knows how to import. An invoice becomes a
balanced entry:

* one line on the debit of the customer account (total including taxes),
* one line on the credit of the sales account per rate (base excluding taxes),
* one line on the credit of the tax account per rate (tax amount).

To be distinguished from the CSV export of `admin_invoices`: that one lists the
invoices flat to check at a glance the continuity of the numbering, it cannot
be imported as a journal.

The account numbers come from the « plan comptable général » and remain
module constants: the accountant can map them otherwise, and a single place
to change is better than scattered literals.

The amounts use the decimal comma and the dates the ``AAAAMMJJ`` form,
both required by the specification.
"""

from __future__ import annotations

import csv
import datetime
import io
from decimal import Decimal
from typing import Any

from app.features.invoice.models.invoice import Invoice
from app.features.invoice.services.numbering import shop_local
from app.utils.csv_export import safe_cell

FEC_COLUMNS = [
    "JournalCode",
    "JournalLib",
    "EcritureNum",
    "EcritureDate",
    "CompteNum",
    "CompteLib",
    "CompAuxNum",
    "CompAuxLib",
    "PieceRef",
    "PieceDate",
    "EcritureLib",
    "Debit",
    "Credit",
    "EcritureLet",
    "DateLet",
    "ValidDate",
    "Montantdevise",
    "Idevise",
]

JOURNAL_CODE = "VE"
JOURNAL_LABEL = "Ventes"
ACCOUNT_CUSTOMER = "411000"
ACCOUNT_CUSTOMER_LABEL = "Clients"
ACCOUNT_SALES = "707000"
ACCOUNT_SALES_LABEL = "Ventes de marchandises"
ACCOUNT_TAX = "445710"
ACCOUNT_TAX_LABEL = "Taxe collectee"


def _amount(value: Decimal | str | int) -> str:
    """FEC amounts: two decimals, comma separator."""
    return f"{Decimal(str(value)):.2f}".replace(".", ",")


def _date(value: datetime.datetime) -> str:
    """FEC dates: AAAAMMJJ, in the shop's time (like the number)."""
    return shop_local(value).strftime("%Y%m%d")


def invoice_to_fec_rows(invoice: Invoice) -> list[dict[str, str]]:
    """Unfolds an invoice into its set of balanced entries."""
    entry_date = _date(invoice.issued_at)
    label = f"Facture {invoice.invoice_number}"

    # Le modèle de main range tout dans `snapshot` (figé à l'émission) plutôt
    # que dans des colonnes dédiées : c'est cette copie qui fait foi, elle ne
    # bouge plus même si le client change de nom ensuite.
    snapshot: dict[str, Any] = invoice.snapshot or {}
    buyer: dict[str, Any] = snapshot.get("buyer") or {}
    customer_label = str(buyer.get("name") or buyer.get("email") or "")

    def _row(**overrides: str) -> dict[str, str]:
        row = dict.fromkeys(FEC_COLUMNS, "")
        row.update(
            {
                "JournalCode": JOURNAL_CODE,
                "JournalLib": JOURNAL_LABEL,
                "EcritureNum": invoice.invoice_number,
                "EcritureDate": entry_date,
                "PieceRef": invoice.invoice_number,
                "PieceDate": entry_date,
                "EcritureLib": label,
                "ValidDate": entry_date,
                "Idevise": invoice.currency,
                "Debit": "0,00",
                "Credit": "0,00",
            }
        )
        row.update(overrides)
        return row

    rows = [
        _row(
            CompteNum=ACCOUNT_CUSTOMER,
            CompteLib=ACCOUNT_CUSTOMER_LABEL,
            CompAuxLib=customer_label,
            Debit=_amount(invoice.total_incl_tax),
            Montantdevise=_amount(invoice.total_incl_tax),
        )
    ]

    for entry in snapshot.get("tax_breakdown") or []:
        rate = str(entry.get("rate_pct", "0"))
        rows.append(
            _row(
                CompteNum=ACCOUNT_SALES,
                CompteLib=ACCOUNT_SALES_LABEL,
                EcritureLib=f"{label} - base {rate} %",
                Credit=_amount(entry.get("base_excl_tax", "0")),
                Montantdevise=_amount(entry.get("base_excl_tax", "0")),
            )
        )
        tax_amount = Decimal(str(entry.get("tax_amount", "0")))
        # Un groupe à 0 % ne produit pas de ligne de taxe : une écriture à zéro
        # au crédit du compte de TVA n'a pas de sens comptable.
        if tax_amount > 0:
            rows.append(
                _row(
                    CompteNum=ACCOUNT_TAX,
                    CompteLib=ACCOUNT_TAX_LABEL,
                    EcritureLib=f"{label} - taxe {rate} %",
                    Credit=_amount(tax_amount),
                    Montantdevise=_amount(tax_amount),
                )
            )

    return rows


def export_invoices_to_fec(invoices: list[Invoice]) -> str:
    """Renders the invoices as a FEC file separated by vertical bars."""
    buffer = io.StringIO()
    writer = csv.DictWriter(
        buffer,
        fieldnames=FEC_COLUMNS,
        delimiter="|",
        lineterminator="\r\n",
        quoting=csv.QUOTE_MINIMAL,
    )
    writer.writeheader()
    for invoice in invoices:
        # The file is often opened in a spreadsheet: a customer name starting
        # with « = » must not run there (audit 2026-11, S10).
        writer.writerows(
            {key: safe_cell(value) for key, value in row.items()}
            for row in invoice_to_fec_rows(invoice)
        )
    return buffer.getvalue()
