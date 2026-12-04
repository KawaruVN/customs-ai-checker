"""Literal document-kind gate; transport references do not establish kind."""

import re

from customs_ai.classification.enums import DocumentType
from customs_ai.extraction.config import normalize_alias
from customs_ai.extraction.packing_headers import DeterministicPackingHeaderExtractor
from customs_ai.parsers.models import ParsedWorkbook


def visible_text(document) -> str:
    if not isinstance(document, ParsedWorkbook):
        return "\n".join(page.text for page in document.pages)
    lines = []
    for sheet in document.sheets:
        grid, ranges, hidden = DeterministicPackingHeaderExtractor._sheet_grid(sheet)
        if sheet.state != "visible":
            continue
        for cell in sorted(sheet.cells, key=lambda c: (c.row, c.column)):
            merged_hidden = any(l <= cell.column <= r and t <= cell.row <= b and
                                (any(t <= row <= b for row in sheet.hidden_rows)
                                 or any(l <= col <= r for col in hidden))
                                for l, t, r, b in ranges)
            if (cell.row not in sheet.hidden_rows and cell.column not in hidden and not merged_hidden
                    and not DeterministicPackingHeaderExtractor._formula(cell)
                    and isinstance(cell.raw_value, str)):
                lines.append(cell.raw_value)
    return "\n".join(lines)


def exact_transport_kind(document) -> DocumentType | None:
    """Require a document-purpose heading, not a referenced bill identifier.

    Unsupported/mixed purpose is refused conservatively. A manifest table following
    an established Bill/AWB heading is a layout; a standalone manifest is not a Bill.
    No filename, metadata confidence or incidental AWB number supplies authority.
    """
    lines = [normalize_alias(line).strip(" :：") for line in visible_text(document).splitlines() if line.strip()]
    kinds = set()
    purpose = None
    for line in lines:
        if re.match(r"^(?:(?:ORIGINAL|COPY|NON[- ]NEGOTIABLE)\s+)*(?:ARRIVAL NOTICE|ARRIVAL ADVICE|NOTICE OF ARRIVAL|CARGO ARRIVAL NOTICE|NOTICE OF CARGO ARRIVAL|GIẤY BÁO HÀNG ĐẾN|THÔNG BÁO HÀNG ĐẾN|到货通知|到貨通知|到港通知|SEA WAYBILL|SEA WAY BILL|海运单|海運單)(?:\b|[:：\s]|$)", line):
            return None
        if re.fullmatch(r"(?:(?:ORIGINAL|COPY|OCEAN|HOUSE|MASTER|NEGOTIABLE)\s+)*BILL OF LADING(?:\s*\([^\n]*\))?", line) or line in {"海运提单", "海運提單", "提单", "提單", "VẬN ĐƠN ĐƯỜNG BIỂN"}:
            kinds.add(DocumentType.BILL_OF_LADING)
            purpose = purpose or "transport"
        elif re.fullmatch(r"(?:(?:HOUSE|MASTER|ORIGINAL|COPY)\s+)*AIR WAYBILL(?:\s*\([^\n]*\))?", line) or line in {"航空运单", "航空運單", "VẬN ĐƠN HÀNG KHÔNG"}:
            kinds.add(DocumentType.AIR_WAYBILL)
            purpose = purpose or "transport"
        elif re.match(r"^(?:(?:SHIPPING|TRANSPORT|CARGO|AIR CARGO)\s+)?MANIFEST(?:\b|[:：])", line) and purpose is None:
            purpose = "manifest"
        elif re.match(r"^(?:COMMERCIAL INVOICE|PACKING LIST|CUSTOMS DECLARATION)(?:\b|[:：])", line):
            return None
    return next(iter(kinds)) if len(kinds) == 1 and purpose == "transport" else None
