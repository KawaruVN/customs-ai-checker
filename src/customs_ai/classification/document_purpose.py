"""Identify explicit transport and arrival headings independently of clue scores."""

from enum import Enum
import re

from customs_ai.classification.text_utils import normalize_text
from customs_ai.parsers.models import ParsedWorkbook
from customs_ai.parsers.workbook_safety import visible_workbook_text


class DocumentPurpose(Enum):
    BILL_OF_LADING = "BILL_OF_LADING"
    AIR_WAYBILL = "AIR_WAYBILL"
    ARRIVAL_NOTICE = "ARRIVAL_NOTICE"
    UNSUPPORTED_OR_MIXED = "UNSUPPORTED_OR_MIXED"


_ARRIVAL_TITLES = (
    "CARGO ARRIVAL NOTICE", "NOTICE OF CARGO ARRIVAL", "GIẤY THÔNG BÁO HÀNG ĐẾN",
    "ARRIVAL NOTICE", "ARRIVAL ADVICE", "NOTICE OF ARRIVAL", "GIẤY BÁO HÀNG ĐẾN",
    "THÔNG BÁO HÀNG ĐẾN", "到货通知", "到貨通知", "到港通知",
)
_COPY_PREFIX = re.compile(r"^(?:(?:ORIGINAL|COPY|NON[- ]NEGOTIABLE) )+")
_ARRIVAL_PREFIX = re.compile(rf"^(?:{'|'.join(map(re.escape, _ARRIVAL_TITLES))})(?:[ :]|$)")
_UNSUPPORTED = re.compile(
    r"^(?:SEA WAYBILL|SEA WAY BILL|海运单|海運單|TRUCK WAY ?BILL|ROAD WAY ?BILL|"
    r"ROAD ARRIVAL NOTICE|TRUCK ARRIVAL NOTICE|VẬN ĐƠN ĐƯỜNG BỘ|VẬN ĐƠN XE TẢI|公路运单|公路運單|"
    r"(?:RAIL|RAILWAY) (?:WAY ?BILL|CONSIGNMENT NOTE|ARRIVAL NOTICE)|VẬN ĐƠN ĐƯỜNG SẮT|铁路运单|鐵路運單|"
    r"(?:FIATA )?MULTIMODAL TRANSPORT (?:DOCUMENT|BILL OF LADING|WAY ?BILL)|VẬN ĐƠN ĐA PHƯƠNG THỨC|"
    r"COMMERCIAL INVOICE|PACKING LIST|CUSTOMS DECLARATION)(?:\b|[ :]|$)"
)
_ROAD_FIELD_ON_PARTY_LINE = re.compile(
    r"^(?:SHIPPER|CONSIGNEE|EXPORTER|IMPORTER|NOTIFY PARTY)\b.* "
    r"(?:TRUCK|ROAD) WAY ?BILL (?:NO\.?|NUMBER) *[:#]"
)
_MANIFEST = re.compile(r"^(?:(?:SHIPPING|TRANSPORT|CARGO|AIR CARGO) )?MANIFEST(?:\b|:)")
_UNSUPPORTED_MODE = re.compile(
    r"^(?:MODE OF TRANSPORT|TRANSPORT MODE|PHƯƠNG THỨC VẬN CHUYỂN|PHƯƠNG THỨC VẬN TẢI)"
    r" *: *(?:ROAD|TRUCK|RAIL|RAILWAY|MULTIMODAL|ĐƯỜNG BỘ|ĐƯỜNG SẮT|ĐA PHƯƠNG THỨC)(?:\b|$)"
)
_ROAD_ARRIVAL_LABEL = re.compile(
    r"^(?:BIỂN SỐ XE(?: *[车車]牌)?|TRUCK (?:REGISTRATION|PLATE)(?: NO\.?)?|"
    r"LAND BORDER CROSSING|CỬA KHẨU ĐƯỜNG BỘ)(?: *:|$)"
)
_BILL_TITLE = re.compile(r"(?:(?:ORIGINAL|COPY|OCEAN|HOUSE|MASTER|NEGOTIABLE) )*BILL OF LADING(?: *\([^\n]*\))?")
_AIR_TITLE = re.compile(r"(?:(?:HOUSE|MASTER|ORIGINAL|COPY) )*AIR WAYBILL(?: *\([^\n]*\))?")
_BILL_TITLES = frozenset({"海运提单", "海運提單", "提单", "提單", "VẬN ĐƠN ĐƯỜNG BIỂN"})
_AIR_TITLES = frozenset({"航空运单", "航空運單", "VẬN ĐƠN HÀNG KHÔNG"})


def visible_text(document) -> str:
    if isinstance(document, ParsedWorkbook):
        return "\n".join(text for sheet in document.sheets for text in visible_workbook_text(sheet))
    return "\n".join(page.text for page in sorted(document.pages, key=lambda page: page.page))


def document_purpose(text: str) -> DocumentPurpose | None:
    """Require explicit headings and veto conflicting or unsupported purposes."""
    purpose = None
    has_road_arrival_label = False
    has_arrival_title_prefix = False
    for raw in text.splitlines():
        line = normalize_text(raw).upper().rstrip(" :")
        without_copy = _COPY_PREFIX.sub("", line)
        # PDF text can put a party field and the adjacent waybill label on one line.
        if (_UNSUPPORTED.match(without_copy) or _UNSUPPORTED_MODE.match(line)
                or _ROAD_FIELD_ON_PARTY_LINE.match(line)):
            return DocumentPurpose.UNSUPPORTED_OR_MIXED
        if _ROAD_ARRIVAL_LABEL.match(line):
            has_road_arrival_label = True
        if without_copy in _ARRIVAL_TITLES:
            heading = DocumentPurpose.ARRIVAL_NOTICE
        elif _ARRIVAL_PREFIX.match(without_copy):
            has_arrival_title_prefix = True
            continue  # E.g. "ARRIVAL NOTICE NO" also occurs on a titled AN.
        elif _BILL_TITLE.fullmatch(line) or line in _BILL_TITLES:
            heading = DocumentPurpose.BILL_OF_LADING
        elif _AIR_TITLE.fullmatch(line) or line in _AIR_TITLES:
            heading = DocumentPurpose.AIR_WAYBILL
        elif _MANIFEST.match(without_copy):
            if purpose not in {DocumentPurpose.BILL_OF_LADING, DocumentPurpose.AIR_WAYBILL}:
                return DocumentPurpose.UNSUPPORTED_OR_MIXED
            continue  # Allow a cargo table inside an established B/L or AWB.
        else:
            continue
        if purpose is not None and heading != purpose:
            return DocumentPurpose.UNSUPPORTED_OR_MIXED
        purpose = heading

    if has_arrival_title_prefix and purpose != DocumentPurpose.ARRIVAL_NOTICE:
        return DocumentPurpose.UNSUPPORTED_OR_MIXED
    if purpose == DocumentPurpose.ARRIVAL_NOTICE and has_road_arrival_label:
        return DocumentPurpose.UNSUPPORTED_OR_MIXED
    return purpose
