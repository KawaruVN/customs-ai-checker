"""Conservative transport labels using the approved page/cell safety machinery."""

from decimal import Decimal
import math
import re

from customs_ai.domain.enums import ValueOrigin
from customs_ai.domain.schema import CanonicalField, Party, TransportDocument
from customs_ai.extraction.config import normalize_alias
from customs_ai.extraction.enums import ExtractionStatus
from customs_ai.extraction.mapper import parse_date, parse_decimal
from customs_ai.extraction.models import ExtractionCandidate, ExtractionIssue
from customs_ai.extraction.packing_headers import DeterministicPackingHeaderExtractor, _Observation
from customs_ai.extraction.transport_config import TransportExtractionConfig, load_transport_extraction_config
from customs_ai.extraction.transport_models import TransportExtractionResult
from customs_ai.parsers.models import ParsedPdfDocument, ParsedWorkbook
from customs_ai.vision.models import ResolvedPdfDocument
from customs_ai.vision.evaluator import TextQualityEvaluator


def issue(code, path=None):
    return ExtractionIssue(code=code, message="Transport source evidence requires review.",
                           field_path=path, is_review_required=True)


class DeterministicTransportHeaderExtractor(DeterministicPackingHeaderExtractor):
    """Adapt the approved label/visibility engine, without changing Packing logic."""

    reference_only = False

    def __init__(self, config=None):
        self.config = TransportExtractionConfig.model_validate(config or load_transport_extraction_config())
        self.quality = TextQualityEvaluator()
        self.labels = []
        maps = [(self.config.headers, not self.reference_only),
                (self.config.reference_lists, self.reference_only)]
        for fields, active in maps:
            for path, aliases in fields.items():
                self.labels.extend(self._compile(path if active else None, alias) for alias in aliases)
        self.labels.extend(self._compile(None, alias, item=normalize_alias(alias) in
                           {"DESCRIPTION OF GOODS", "MÔ TẢ HÀNG HÓA", "货物描述", "貨物描述"})
                           for alias in self.config.boundary_labels)
        self.labels.extend(self._compile(None, alias) for alias in (
            "BILL OF LADING", "AIR WAYBILL", "ARRIVAL NOTICE", "SEA WAYBILL",
            "COMMERCIAL INVOICE", "PACKING LIST", "CARGO MANIFEST"))
        self.labels.sort(key=lambda label: len(normalize_alias(label.alias)), reverse=True)

    def _spans(self, text):
        spans = super()._spans(text)
        if len(spans) == 1 and spans[0][0].path == "freight_term" and not spans[0][1].strip():
            # These explicit phrases encode the payment term themselves; unlike
            # a bare generic FREIGHT TERM label, no neighbouring value is needed.
            if normalize_alias(text) in {"FREIGHT PREPAID", "FREIGHT COLLECT", "CƯỚC TRẢ TRƯỚC",
                    "CƯỚC TRẢ SAU", "运费预付", "運費預付", "运费到付", "運費到付"}:
                return [(spans[0][0], text)]
        return spans

    def _observe(self, path, raw, value, doc_id, observations, issues, *, page=None, sheet=None,
                 cell=None, confidence=None, blocked=False):
        parsed = None
        code = None
        if blocked or raw.lstrip().startswith("="):
            code = "UNSAFE_TRANSPORT_CELL"
        elif not raw.strip():
            code = "MISSING_LABEL_VALUE"
        elif any(self._match(line.lstrip())[0] is not None for line in raw.splitlines()[1:]):
            code = "AMBIGUOUS_MULTILINE_VALUE"
        elif path in {"package_count", "gross_weight", "volume"}:
            native = Decimal(str(value)) if type(value) is float and math.isfinite(value) else value
            parsed = parse_decimal(native)
            if parsed is None:
                code = "INVALID_DECIMAL"
        elif path in {"etd", "eta"}:
            parsed = parse_date(value)
            if parsed is None:
                code = "INVALID_DATE"
        elif not isinstance(value, str):
            code = "INVALID_STRING"
        elif path.endswith(".name") and normalize_alias(raw) in {"SAME AS CONSIGNEE", "SAME AS ABOVE", "SAME AS SHIPPER"}:
            code = "UNRESOLVED_PARTY_REFERENCE"
        elif path == "document_number" and re.fullmatch(r"[A-Z]{3}[UJZ][ -]?\d{6}[ -]?\d", raw.strip(), re.I):
            code = "CONTAINER_NOT_BILL_NUMBER"
        else:
            parsed = raw.strip()
        if code:
            issues.append(issue(code, path))
        # Specific labels are grounded; confidence/geometry are not invented.
        candidate = ExtractionCandidate(field_path=path, raw_value=raw,
            typed_value=parsed if parsed is not None else value, source_document_id=doc_id,
            page=page, sheet=sheet, cell=cell, extraction_method="deterministic_transport")
        observations.append(_Observation(candidate, parsed, bool(code)))

    def _pdf(self, document, observations, issues):
        if not self._safe_pdf(document):
            issues.append(issue("UNSAFE_PDF_EVIDENCE"))
            return
        for page in sorted(document.pages, key=lambda p: p.page):
            lines = page.text.splitlines()
            consumed = set()
            cargo = False
            for index, line in enumerate(lines):
                if index in consumed:
                    continue
                if not line.strip():
                    cargo = False
                    continue
                spans = self._spans(line)
                if not spans:
                    continue
                if spans[0][0].path is None:
                    cargo = spans[0][0].item
                    continue
                for label, raw in spans:
                    if label.path is None:
                        cargo |= label.item
                        continue
                    if cargo:
                        issues.append(issue("UNSUPPORTED_CARGO_CONTEXT", label.path))
                        continue
                    if not raw.strip() and len(spans) == 1 and index + 1 < len(lines):
                        following = lines[index + 1]
                        if following.strip() and not self._spans(following):
                            raw = following
                            consumed.add(index + 1)
                    if label.path.endswith(".address") and raw.strip():
                        extra = []
                        for offset in range(index + 1, min(len(lines), index + 9)):
                            if offset in consumed:
                                continue
                            next_line = lines[offset]
                            if not next_line.strip() or self._spans(next_line):
                                break
                            extra.append(next_line)
                            consumed.add(offset)
                        if extra:
                            raw += "\n" + "\n".join(extra)
                        next_index = index + 9
                        if (index + 8 in consumed and next_index < len(lines)
                                and lines[next_index].strip() and not self._spans(lines[next_index])):
                            issues.append(issue("ADDRESS_CONTINUATION_LIMIT", label.path))
                    self._observe(label.path, raw, raw, document.document_id, observations, issues, page=page.page)

    def _resolve_transport(self, observations, issues):
        grouped = {}
        for observation in observations:
            grouped.setdefault(observation.candidate.field_path, []).append(observation)
        fields = {}
        for path, group in grouped.items():
            good = [o for o in group if not o.blocked]
            if len(good) != len(group) or len({o.value for o in good}) > 1:
                if len({o.value for o in good}) > 1:
                    issues.append(issue("CONFLICTING_FIELD_VALUES", path))
                continue
            if good:
                o = good[0]
                fields[path] = CanonicalField(origin=ValueOrigin.EXTRACTED, normalized_value=o.value,
                    **o.candidate.model_dump(exclude={"field_path", "typed_value"}))
        for role in ("shipper", "consignee", "notify_party"):
            party = {key.split(".")[1]: fields.pop(key) for key in list(fields) if key.startswith(role + ".")}
            if party:
                fields[role] = Party(**party)
        return TransportDocument(**fields)

    def extract(self, document):
        observations, issues = [], []
        if not isinstance(document, (ParsedPdfDocument, ResolvedPdfDocument, ParsedWorkbook)):
            return TransportExtractionResult(transport_document=TransportDocument(), status=ExtractionStatus.FAILED,
                                             issues=[issue("UNSUPPORTED_TRANSPORT_SOURCE")])
        try:
            document = type(document).model_validate(document.model_dump(mode="python", warnings="error"))
            if not document.document_id.strip():
                raise ValueError("Missing identity")
            if isinstance(document, ParsedWorkbook):
                self._workbook(document, observations, issues)
            else:
                self._pdf(document, observations, issues)
            result = self._resolve_transport(observations, issues)
            if not observations and not issues:
                issues.append(issue("NO_TRANSPORT_EVIDENCE"))
        except (ValueError, TypeError, OverflowError):
            return TransportExtractionResult(transport_document=TransportDocument(), status=ExtractionStatus.NEEDS_REVIEW,
                                             issues=[issue("INVALID_TRANSPORT_METADATA")])
        return TransportExtractionResult(transport_document=result,
            status=ExtractionStatus.NEEDS_REVIEW if issues else ExtractionStatus.EXTRACTED,
            issues=[issue(i.code, i.field_path) for i in issues], candidates=[o.candidate for o in observations])


def extract_transport_headers(document, config=None):
    return DeterministicTransportHeaderExtractor(config).extract(document)
