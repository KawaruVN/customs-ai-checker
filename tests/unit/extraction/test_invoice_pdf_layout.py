from decimal import Decimal

import pytest

from customs_ai.extraction.config import load_invoice_extraction_config
from customs_ai.extraction.enums import ExtractionStatus
from customs_ai.extraction.invoice_pdf import extract_native_invoice_table


_STARTS = (2, 10, 42, 61, 72, 85, 102)


def _row(*values):
    parts = []
    for index, value in enumerate(values):
        parts.append(" " * (_STARTS[index] - sum(len(part) for part in parts)) + value)
    return "".join(parts)


def _extract(*lines):
    return extract_native_invoice_table("SYNTHETIC", ("\n".join(lines),), load_invoice_extraction_config())


_HEADER = _row("Item", "Description of Goods", "Brand/", "Unit", "Quanity", "Unit Price", "Amount")
_SUBHEADER = _row("", "", "Origin", "", "", "USD", "USD")
_FIRST = _row("001", "Synthetic Pump", "Demo", "PCS", "2", "10.00", "20.00")
_ORIGIN = _row("", "", "Japan")
_TOTAL = _row("", "Grand Total", "", "", "", "", "20.00")


@pytest.mark.parametrize("rows", [
    (_FIRST, _TOTAL),
    (_FIRST, _ORIGIN, _FIRST, _ORIGIN, _TOTAL),
    (_row("002", "Synthetic Pump", "Demo", "PCS", "2", "10.00", "20.00"), _ORIGIN, _TOTAL),
    (_row("001", "Synthetic Pump", "Demo", "PCS", "1,200", "10.00", "20.00"), _ORIGIN, _TOTAL),
    (_row("001", "Synthetic Pump", "Demo", "PCS", "=1+1", "10.00", "20.00"), _ORIGIN, _TOTAL),
    (_FIRST, _ORIGIN),
    (_FIRST, _ORIGIN, _TOTAL, _row("002", "Hidden Second Table", "Demo", "PCS", "2", "10.00", "20.00")),
])
def test_unresolved_structure_abstains_on_all_rows(rows):
    result, headers = _extract(_HEADER, _SUBHEADER, *rows)
    assert result.status == ExtractionStatus.NEEDS_REVIEW
    assert not result.items and not headers
    assert result.issues[0].code == "AMBIGUOUS_PDF_INVOICE_TABLE"


def test_currency_disagreement_abstains_instead_of_assigning_a_price_currency():
    result, headers = _extract(_HEADER, _row("", "", "Origin", "", "", "EUR", "USD"), _FIRST, _ORIGIN, _TOTAL)
    assert result.status == ExtractionStatus.NEEDS_REVIEW
    assert not result.items and not headers


def test_mismatched_line_and_grand_total_preserve_both_printed_values():
    row = _row("001", "Synthetic Pump", "Demo", "PCS", "2", "10.00", "19.99")
    result, headers = _extract(_HEADER, _SUBHEADER, row, _ORIGIN, _TOTAL)
    assert result.status == ExtractionStatus.NEEDS_REVIEW
    assert result.items[0].amount.normalized_value == Decimal("19.99")
    assert {issue.code for issue in result.issues} == {"PDF_INVOICE_LINE_AMOUNT_MISMATCH", "PDF_INVOICE_TOTAL_MISMATCH"}
    footer, = [candidate for candidate in headers if candidate.field_path == "total_amount"]
    assert footer.raw_value == "20.00" and footer.typed_value == Decimal("20.00")


def test_prose_invoice_without_explicit_columns_stays_unsupported():
    result, headers = _extract("COMMERCIAL INVOICE", "Invoice No.: 0001", "Item Qty Total", _FIRST, _TOTAL)
    assert result is None and not headers
