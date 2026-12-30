"""Bounded native PDF invoice tables with source-page evidence."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext
import re

from customs_ai.domain.enums import ValueOrigin
from customs_ai.domain.schema import CanonicalField, InvoiceItem
from customs_ai.extraction.config import InvoiceExtractionConfig, normalize_alias
from customs_ai.extraction.enums import ExtractionStatus
from customs_ai.extraction.mapper import parse_date, parse_decimal
from customs_ai.extraction.models import ExtractionCandidate, ExtractionIssue, InvoiceItemExtractionResult
from customs_ai.normalization.core import normalize_currency


_METHOD = "deterministic_pdf_invoice_layout"
_CELL = re.compile(r"\S+(?: \S+)*")
_SEQUENCE = re.compile(r"[0-9]{1,6}")
_COLUMNS = ("item_number", "description", "origin", "unit", "quantity", "unit_price", "amount")
_TOTAL = re.compile(r"(?:GRAND TOTAL|TOTAL INVOICE VALUE|TOTAL AMOUNT|TOTAL|TỔNG CỘNG|合计|總計)(?: *(?:合计|合計))?")
_HEADER_FIELD = {
    "invoice_number": re.compile(r"(?:INVOICE (?:NO\.?|NUMBER|#)(?: *[发發]票[号號](?:[码碼])?)?|[发發]票[号號](?:[码碼])?) *[:：] *(.*)", re.I),
    "invoice_date": re.compile(r"(?:(?:INVOICE DATE|DATE OF INVOICE|ISSUE DATE)(?: *[发發]票日期| *日期)?|[发發]票日期) *[:：] *(.*)", re.I),
}
_NOTES = re.compile(r"^(?:NOTE|NOTES|REMARK|REMARKS|备注)(?:[ :：]|$)")


@dataclass(frozen=True)
class _Row:
    page: int
    line: str
    cells: tuple[re.Match[str], ...]


class _UnsafeTable(ValueError):
    pass


def _label(cell: re.Match[str]) -> str:
    return normalize_alias(cell.group()).rstrip(" :：")


def _is_header(row: _Row, aliases: tuple[set[str], ...]) -> bool:
    return len(row.cells) == len(aliases) and all(
        _label(cell) in names for cell, names in zip(row.cells, aliases, strict=True)
    )


def _in_column(cell: re.Match[str], heading: _Row, index: int) -> bool:
    centers = [(column.start() + column.end()) / 2 for column in heading.cells]
    center = (cell.start() + cell.end()) / 2
    left = 0 if index == 0 else (centers[index - 1] + centers[index]) / 2
    right = ((centers[index] + centers[index + 1]) / 2 if index + 1 < len(centers)
             else centers[index] + (centers[index] - centers[index - 1]) / 2)
    return left <= center < right


def _candidate(document_id: str, path: str, raw: str, page: int, value=None) -> ExtractionCandidate:
    return ExtractionCandidate(field_path=path, raw_value=raw, typed_value=value,
                               source_document_id=document_id, page=page, extraction_method=_METHOD)


def _issue(code: str, message: str, field_path: str | None = None) -> ExtractionIssue:
    return ExtractionIssue(code=code, message=message, field_path=field_path, is_review_required=True)


def _compact_date(raw: str) -> date | None:
    if not re.fullmatch(r"[0-9]{8}", raw):
        return parse_date(raw)
    return parse_date(f"{raw[:4]}-{raw[4:6]}-{raw[6:]}")


def _header_values(document_id: str, prelude: list[_Row]) -> list[ExtractionCandidate]:
    candidates = []
    for row in prelude:
        if _NOTES.match(normalize_alias(row.cells[0].group())):
            continue
        for index, cell in enumerate(row.cells):
            for path, pattern in _HEADER_FIELD.items():
                match = pattern.fullmatch(cell.group())
                if match is None:
                    continue
                raw = match.group(1)
                if not raw and index + 1 < len(row.cells):
                    raw = row.cells[index + 1].group()
                if raw:
                    if path == "invoice_number" and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,127}", raw):
                        continue
                    value = _compact_date(raw) if path == "invoice_date" else raw
                    candidates.append(_candidate(document_id, path, raw, row.page, value))
    return candidates


def _subheader(document_id: str, heading: _Row, following: _Row) -> tuple[bool, ExtractionCandidate | None]:
    combined = _label(heading.cells[2]) == "BRAND/"
    subfields = following.cells
    if combined:
        if (following.page != heading.page or not subfields
                or _label(subfields[0]) != "ORIGIN" or not _in_column(subfields[0], heading, 2)):
            raise _UnsafeTable
        subfields = subfields[1:]
    if following.page == heading.page and len(subfields) == 2:
        price, amount = subfields
        if _in_column(price, heading, 5) and _in_column(amount, heading, 6):
            currency = normalize_currency(amount.group())
            if currency is None or currency != normalize_currency(price.group()):
                raise _UnsafeTable
            return True, _candidate(document_id, "currency", amount.group(), following.page, currency)
    if combined and subfields:
        raise _UnsafeTable
    return combined, None


def _number(cell: re.Match[str]) -> Decimal:
    value = parse_decimal(cell.group()) if len(cell.group()) <= 64 else None
    if value is None:
        raise _UnsafeTable
    return value


def _item(document_id: str, index: int, row: _Row, origin_row: _Row | None, heading: _Row) -> tuple[InvoiceItem, list[ExtractionCandidate]]:
    if len(row.cells) < 7:
        raise _UnsafeTable
    sequence, *description, brand_or_origin, unit, quantity, price, amount = row.cells
    if (not _SEQUENCE.fullmatch(sequence.group()) or int(sequence.group()) != index + 1
            or not _in_column(sequence, heading, 0)
            or any(not _in_column(cell, heading, position) for position, cell in enumerate(
                (brand_or_origin, unit, quantity, price, amount), start=2
            ))):
        raise _UnsafeTable
    raw_description = row.line[description[0].start():description[-1].end()]
    if raw_description.startswith("=") or not re.fullmatch(r"[A-Za-z][A-Za-z0-9./ -]{0,15}", unit.group()):
        raise _UnsafeTable
    fields = {
        "item_number": (sequence.group(), sequence.group()),
        "description": (raw_description, " ".join(raw_description.split())),
        "unit": (unit.group(), unit.group()),
        "quantity": (quantity.group(), _number(quantity)),
        "unit_price": (price.group(), _number(price)),
        "amount": (amount.group(), _number(amount)),
    }
    if origin_row is not None:
        if origin_row.page != row.page or len(origin_row.cells) != 1 or not _in_column(origin_row.cells[0], heading, 2):
            raise _UnsafeTable
        brand, origin = brand_or_origin.group(), origin_row.cells[0].group()
        fields["brand"] = (brand, brand)
    else:
        origin = brand_or_origin.group()
    if not any(char.isalpha() for char in origin) or any(char in origin for char in "=:："):
        raise _UnsafeTable
    fields["origin"] = (origin, origin)
    if any(raw.startswith("=") for raw, _ in fields.values()):
        raise _UnsafeTable
    item = InvoiceItem(**{
        name: CanonicalField(raw_value=raw, normalized_value=value, origin=ValueOrigin.EXTRACTED,
                             source_document_id=document_id, page=row.page, extraction_method=_METHOD)
        for name, (raw, value) in fields.items()
    })
    candidates = [_candidate(document_id, f"items[{index}].{path}", raw, row.page, value)
                  for path, (raw, value) in fields.items()]
    return item, candidates


def extract_native_invoice_table(
    document_id: str, pages: tuple[str, ...], config: InvoiceExtractionConfig,
) -> tuple[InvoiceItemExtractionResult | None, list[ExtractionCandidate]]:
    """Read a numbered table with explicit columns and a printed final total.

    A second page without a repeated header can only continue a valid sequence
    in the same columns. A Brand/Origin column requires two distinct source lines.
    """
    aliases = tuple({normalize_alias(alias) for alias in config.items[path]} for path in _COLUMNS)
    aliases[2].add("BRAND/")
    aliases[4].add("QUANITY")
    rows = [_Row(page, line, cells)
            for page, text in enumerate(pages, 1) for line in text.splitlines()
            if (cells := tuple(_CELL.finditer(line)))]
    start = next((index for index, row in enumerate(rows) if _is_header(row, aliases)), None)
    if start is None:
        return None, []

    headers = _header_values(document_id, rows[:start])
    items, candidates, issues = [], [], []
    heading = rows[start]
    index = start
    combined = False
    total = None
    currency = None
    try:
        with localcontext() as context:
            context.prec = 144  # Both operands are limited to 64 characters.
            while index < len(rows):
                row = rows[index]
                first = _label(row.cells[0])
                if _is_header(row, aliases):
                    if (total is not None or index + 1 >= len(rows)
                            or first != _label(heading.cells[0])
                            or _label(row.cells[2]) != _label(heading.cells[2])):
                        raise _UnsafeTable
                    heading = row
                    consumed, found_currency = _subheader(document_id, heading, rows[index + 1])
                    combined = _label(heading.cells[2]) == "BRAND/"
                    if found_currency:
                        if currency is not None and currency != found_currency.typed_value:
                            raise _UnsafeTable
                        currency = found_currency.typed_value
                        headers.append(found_currency)
                    index += 2 if consumed else 1
                    continue
                if _TOTAL.fullmatch(first):
                    if total is not None or not items or len(row.cells) < 2 or not _in_column(row.cells[-1], heading, 6):
                        raise _UnsafeTable
                    total = _number(row.cells[-1])
                    headers.append(_candidate(document_id, "total_amount", row.cells[-1].group(), row.page, total))
                elif total is None:
                    if combined and index + 1 >= len(rows):
                        raise _UnsafeTable
                    origin_row = rows[index + 1] if combined else None
                    item, observations = _item(document_id, len(items), row, origin_row, heading)
                    if item.quantity.normalized_value * item.unit_price.normalized_value != item.amount.normalized_value:
                        issues.append(_issue("PDF_INVOICE_LINE_AMOUNT_MISMATCH",
                                             "Printed line amount differs from quantity times unit price.",
                                             f"items[{len(items)}].amount"))
                    items.append(item)
                    candidates.extend(observations)
                    index += int(combined)
                elif _SEQUENCE.fullmatch(first) and _in_column(row.cells[0], heading, 0):
                    raise _UnsafeTable
                index += 1
            if total is None:
                raise _UnsafeTable
            if sum(item.amount.normalized_value for item in items) != total:
                issues.append(_issue("PDF_INVOICE_TOTAL_MISMATCH", "Printed invoice total differs from the sum of line amounts.",
                                     "total_amount"))
    except _UnsafeTable:
        issue = _issue("AMBIGUOUS_PDF_INVOICE_TABLE", "PDF line boundaries, sequence, currency or final total require review.")
        return InvoiceItemExtractionResult(status=ExtractionStatus.NEEDS_REVIEW, issues=[issue]), []
    return InvoiceItemExtractionResult(
        items=items, candidates=candidates, issues=issues,
        status=ExtractionStatus.NEEDS_REVIEW if issues else ExtractionStatus.EXTRACTED,
    ), headers
