"""Conservative local Arrival Notice extraction, separate from B/L/AWB.

Only explicit labels and an explicit AN title establish observations. Reuse the
approved page/cell safety traversal, retaining unsafe evidence as review issues.
No source priority, shipment matching, active revision or measurement is inferred.
"""

from collections import defaultdict
from decimal import Decimal
import math
import re

from pydantic import Field

from customs_ai.domain.dossier import ArrivalNotice, DocumentMeta, DossierModel, Mode
from customs_ai.domain.enums import ValueOrigin
from customs_ai.domain.schema import CanonicalField, Party
from customs_ai.extraction.enums import ExtractionStatus
from customs_ai.extraction.mapper import parse_date, parse_decimal
from customs_ai.extraction.models import ExtractionCandidate, ExtractionIssue
from customs_ai.extraction.packing_headers import DeterministicPackingHeaderExtractor, _Observation
from customs_ai.extraction.workflow_evidence import explicit_bill_hierarchy
from customs_ai.parsers.models import ParsedPdfDocument, ParsedWorkbook
from customs_ai.vision.evaluator import TextQualityEvaluator

ALIASES = {
    "bill_number": ("AWB NO", "MAWB NO", "HAWB NO", "B/L NO", "BILL OF LADING NO", "SỐ VẬN ĐƠN", "提单号", "提單號", "空运单号", "空運單號"),
    "actual_pieces": ("ACTUAL PIECES", "ACTUAL PACKAGES", "TOTAL PACKAGES", "SỐ KIỆN THỰC TẾ", "实际件数", "實際件數"),
    "gross_weight": ("GROSS WEIGHT", "ACTUAL GROSS WEIGHT", "TRỌNG LƯỢNG CẢ BÌ", "毛重"),
    "net_weight": ("NET WEIGHT", "TRỌNG LƯỢNG TỊNH", "净重", "淨重"),
    "chargeable_weight": ("CHARGEABLE WEIGHT", "TRỌNG LƯỢNG TÍNH CƯỚC", "计费重量", "計費重量"),
    "weight_unit": ("WEIGHT UNIT", "ĐƠN VỊ TRỌNG LƯỢNG", "重量单位", "重量單位"),
    "package_type": ("PACKAGE TYPE", "LOẠI KIỆN", "包装类型", "包裝類型"),
    "loading_place": ("LOADING PLACE", "ĐỊA ĐIỂM XẾP HÀNG", "装货地点", "裝貨地點"),
    "vessel": ("VESSEL", "VESSEL NAME", "TÊN TÀU", "船名"),
    "voyage": ("VOYAGE", "VOYAGE NO", "SỐ CHUYẾN TÀU", "航次"),
    "flight": ("FLIGHT", "FLIGHT NO", "SỐ CHUYẾN BAY", "航班"),
    "eta": ("ETA", "ESTIMATED ARRIVAL DATE", "NGÀY ĐẾN DỰ KIẾN", "预计到港日期", "預計到港日期"),
    "actual_arrival": ("ACTUAL ARRIVAL DATE", "NGÀY ĐẾN THỰC TẾ", "实际到港日期", "實際到港日期"),
    "containers": ("CONTAINER NO", "CONTAINER NO.", "SỐ CONTAINER", "集装箱号", "集裝箱號"),
    "seals": ("SEAL NO", "SEAL NO.", "SEAL NUMBER", "SỐ SEAL", "SỐ NIÊM PHONG", "封条号", "封條號"),
    "notify_party.name": ("NOTIFY PARTY", "AN NOTIFY PARTY", "BÊN ĐƯỢC THÔNG BÁO", "通知方"),
    "notify_party.address": ("NOTIFY PARTY ADDRESS", "ĐỊA CHỈ BÊN ĐƯỢC THÔNG BÁO", "通知方地址"),
    "notify_party.tax_id": ("NOTIFY PARTY TAX ID", "MÃ SỐ THUẾ BÊN ĐƯỢC THÔNG BÁO", "通知方税号", "通知方稅號"),
}
_TITLES = frozenset({"ARRIVAL NOTICE", "THÔNG BÁO HÀNG ĐẾN", "GIẤY BÁO HÀNG ĐẾN", "到货通知", "到貨通知", "到港通知"})
_OTHER_TITLES = frozenset({"COMMERCIAL INVOICE", "PACKING LIST", "AIR WAYBILL", "BILL OF LADING", "SEA WAYBILL", "CARGO MANIFEST"})
_NUMERIC = frozenset({"actual_pieces", "gross_weight", "net_weight", "chargeable_weight"})
_DATES = frozenset({"eta", "actual_arrival"})
_REFERENCE_LISTS = frozenset({"containers", "seals"})
_WEIGHT_LABEL = r"(?:GROSS|NET|CHARGEABLE)\s+WEIGHT"
_COMBINED_WEIGHTS = re.compile(rf"^(?:ACTUAL\s+)?{_WEIGHT_LABEL}\s*[/&|]\s*{_WEIGHT_LABEL}(?:\s|[:：]|$)")


def _issue(code, path=None):
    return ExtractionIssue(code=code, message="Arrival Notice evidence requires review.", field_path=path, is_review_required=True)


class ArrivalExtractionResult(DossierModel):
    arrival_notice: ArrivalNotice
    status: ExtractionStatus
    issues: list[ExtractionIssue] = Field(default_factory=list)
    candidates: list[ExtractionCandidate] = Field(default_factory=list)


class DeterministicArrivalExtractor(DeterministicPackingHeaderExtractor):
    def __init__(self):
        self.quality = TextQualityEvaluator()
        self.labels = [self._compile(path, alias) for path, aliases in ALIASES.items() for alias in aliases]
        self.labels += [self._compile(None, label) for label in ("DESCRIPTION OF GOODS", "MARKS AND NUMBERS", "NOTES", "REMARKS", "PORT OF LOADING", "PLACE OF RECEIPT", "STORAGE LOCATION")]
        self.labels.sort(key=lambda label: len(label.alias), reverse=True)

    def _observe(self, path, raw, value, doc_id, observations, issues, *, page=None, sheet=None, cell=None, confidence=None, blocked=False):
        parsed = None
        code = None
        if blocked or raw.lstrip().startswith("="):
            code = "UNSAFE_ARRIVAL_VALUE"
        elif not raw.strip():
            code = "MISSING_ARRIVAL_VALUE"
        elif path in _NUMERIC:
            numeric = Decimal(str(value)) if type(value) is float and math.isfinite(value) else value
            parsed = parse_decimal(numeric)
            if parsed is None:
                code = "INVALID_ARRIVAL_NUMBER"
        elif path in _DATES:
            parsed = parse_date(value)
            if parsed is None:
                code = "INVALID_ARRIVAL_DATE"
        elif type(value) is not str:
            code = "INVALID_ARRIVAL_TEXT"
        elif path.startswith("notify_party.") and raw.strip().upper() in {"SAME AS CONSIGNEE", "SAME AS ABOVE", "AS ABOVE"}:
            code = "UNRESOLVED_ARRIVAL_PARTY_REFERENCE"
        elif "\n" in raw or self._match(raw.lstrip())[0] is not None:
            code = "AMBIGUOUS_ARRIVAL_VALUE"
        elif path in _REFERENCE_LISTS and re.search(r"[\s,;|]", raw.strip()):
            code = "AMBIGUOUS_CONTAINER_LIST" if path == "containers" else "AMBIGUOUS_SEAL_LIST"
        else:
            parsed = raw.strip()
        if code:
            issues.append(_issue(code, path))
        candidate = ExtractionCandidate(field_path=path, raw_value=raw, typed_value=parsed,
                                        source_document_id=doc_id, page=page, sheet=sheet, cell=cell,
                                        extraction_method="deterministic_arrival")
        observations.append(_Observation(candidate, parsed, bool(code)))

    @staticmethod
    def _title_lines(document):
        if isinstance(document, ParsedPdfDocument):
            return [line.strip().upper() for page in document.pages for line in page.text.splitlines()]
        lines = []
        for sheet in document.sheets:
            grid, ranges, hidden = DeterministicPackingHeaderExtractor._sheet_grid(sheet)
            for cell in sheet.cells:
                if sheet.state != "visible" or cell.row in sheet.hidden_rows or cell.column in hidden:
                    continue
                if DeterministicPackingHeaderExtractor._formula(cell):
                    continue
                if any(left <= cell.column <= right and top <= cell.row <= bottom and
                       (any(top <= row <= bottom for row in sheet.hidden_rows) or any(left <= col <= right for col in hidden))
                       for left, top, right, bottom in ranges):
                    continue
                if type(cell.raw_value) is str:
                    lines.extend(line.strip().upper() for line in cell.raw_value.splitlines())
        return lines

    def extract(self, document: ParsedPdfDocument | ParsedWorkbook, *, mode: Mode, meta: DocumentMeta | None = None) -> ArrivalExtractionResult:
        identity = document.document_id
        source_meta = DocumentMeta.model_validate(meta.model_dump(mode="python")) if meta is not None else DocumentMeta(document_id=identity)
        if source_meta.document_id != identity:
            raise ValueError("Arrival source metadata mismatch.")
        empty = ArrivalNotice(meta=source_meta, mode=mode)
        issues = []
        observations = []
        try:
            if type(document) not in (ParsedPdfDocument, ParsedWorkbook):
                raise ValueError("Unsupported Arrival Notice input.")
            document = type(document).model_validate(document.model_dump(mode="python", warnings="error"))
            lines = set(self._title_lines(document))
            if not lines.intersection(_TITLES) or lines.intersection(_OTHER_TITLES):
                empty.meta.requires_review = True
                return ArrivalExtractionResult(arrival_notice=empty, status=ExtractionStatus.NEEDS_REVIEW,
                                               issues=[_issue("ARRIVAL_KIND_NOT_ESTABLISHED")])
            if any(_COMBINED_WEIGHTS.match(line) for line in lines):
                issues.append(_issue("AMBIGUOUS_ARRIVAL_VALUE", "gross_weight"))
            hierarchy = explicit_bill_hierarchy(document)
            if hierarchy:
                source_meta.hierarchy = hierarchy
                issues.append(_issue("ARRIVAL_HIERARCHY_REQUIRES_SCOPE_MAPPING", "bill_number"))
            if isinstance(document, ParsedWorkbook):
                self._workbook(document, observations, issues)
            else:
                self._pdf(document, observations, issues)
        except (ValueError, TypeError, OverflowError):
            empty.meta.requires_review = True
            return ArrivalExtractionResult(arrival_notice=empty, status=ExtractionStatus.NEEDS_REVIEW,
                                           issues=[_issue("INVALID_ARRIVAL_SOURCE")])
        grouped = defaultdict(list)
        for observation in observations:
            grouped[observation.candidate.field_path].append(observation)
        values = {}
        for path, group in grouped.items():
            if any(o.blocked for o in group):
                continue
            if path not in _REFERENCE_LISTS and len({o.value for o in group}) > 1:
                issues.append(_issue("CONFLICTING_ARRIVAL_VALUES", path))
                continue
            accepted = []
            seen = set()
            for observation in group:
                if observation.value in seen:
                    continue
                seen.add(observation.value)
                data = observation.candidate.model_dump(exclude={"field_path", "typed_value"})
                accepted.append(CanonicalField(origin=ValueOrigin.EXTRACTED, normalized_value=observation.value, **data))
            if accepted:
                values[path] = accepted if path in _REFERENCE_LISTS else accepted[0]
        if not values and not issues:
            issues.append(_issue("NO_ARRIVAL_FIELDS"))
        party = {path.split(".", 1)[1]: values.pop(path) for path in list(values) if path.startswith("notify_party.")}
        if party:
            values["notify_party"] = Party(**party)
        source_meta.requires_review = source_meta.requires_review or bool(issues)
        arrival = ArrivalNotice(meta=source_meta, mode=mode, **values)
        return ArrivalExtractionResult(arrival_notice=arrival,
                                       status=ExtractionStatus.NEEDS_REVIEW if issues else ExtractionStatus.EXTRACTED,
                                       issues=issues, candidates=[o.candidate for o in observations])


def extract_arrival_notice(document, *, mode: Mode, meta: DocumentMeta | None = None):
    return DeterministicArrivalExtractor().extract(document, mode=mode, meta=meta)
