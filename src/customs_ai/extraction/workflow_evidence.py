"""Physical evidence needed by dossier checks outside canonical envelopes."""

import re

from customs_ai.classification.document_purpose import document_purpose, visible_text
from customs_ai.domain.enums import ValueOrigin
from customs_ai.domain.schema import CanonicalField
from customs_ai.extraction.models import ExtractionCandidate
from customs_ai.extraction.packing_headers import DeterministicPackingHeaderExtractor
from customs_ai.normalization.core import normalize_unit
from customs_ai.parsers.models import ParsedPdfDocument, ParsedWorkbook
from customs_ai.vision.enums import TextResolutionSource, VerificationLevel
from customs_ai.vision.evaluator import TextQualityEvaluator
from customs_ai.vision.models import ResolvedPdfDocument

_OCR_CONTEXT_METHOD = "cross_verified_transport_context/1"
_OCR_KIND = "workflow.transport_kind"
_OCR_WEIGHT_UNIT = "workflow.transport_weight_unit"


class _WeightUnitReader(DeterministicPackingHeaderExtractor):
    def __init__(self):
        self.quality = TextQualityEvaluator()
        self.labels = [self._compile("weight_unit", alias) for alias in (
            "WEIGHT UNIT", "ĐƠN VỊ TRỌNG LƯỢNG", "重量单位", "重量單位",
        )]
        self.labels.extend(self._compile(None, alias, item=True) for alias in (
            "DESCRIPTION OF GOODS", "ITEM CODE", "MÃ HÀNG", "货号", "貨號",
        ))

    def _observe(self, path, raw, value, doc_id, observations, issues, *, page=None,
                 sheet=None, cell=None, confidence=None, blocked=False):
        unit = normalize_unit(value)
        if blocked or unit not in {"KG", "G", "T"}:
            observations.append(None)
            return
        observations.append(CanonicalField[str](raw_value=raw, normalized_value=unit,
            origin=ValueOrigin.EXTRACTED, source_document_id=doc_id, page=page,
            sheet=sheet, cell=cell, extraction_method="deterministic_workflow_weight_unit"))


def read_weight_unit(document, gross_weight):
    if gross_weight is None or gross_weight.origin != ValueOrigin.EXTRACTED:
        return None
    reader = _WeightUnitReader()
    observations, issues = [], []
    if isinstance(document, (ParsedPdfDocument, ResolvedPdfDocument)):
        reader._pdf(document, observations, issues)
    elif isinstance(document, ParsedWorkbook):
        reader._workbook(document, observations, issues)
    if issues or not observations or None in observations:
        return None
    if len({field.normalized_value for field in observations}) != 1:
        return None
    return next((field for field in observations if field.page == gross_weight.page and field.sheet == gross_weight.sheet), None)


def explicit_bill_hierarchy(document):
    """Identify explicit level labels and abstain on mixed master/house scope."""
    levels = set()
    for line in visible_text(document).splitlines():
        heading = " ".join(line.strip().upper().split())
        heading = re.sub(r"^(?:(?:ORIGINAL|COPY|OCEAN) )+", "", heading)
        for level, short in (("MASTER", "MAWB"), ("HOUSE", "HAWB")):
            kind = r"(?:AIR WAYBILL|AIRWAY BILL|BILL OF LADING|AWB|B/L)"
            if (re.match(rf"^(?:{level} {kind}|{short})(?:\b|$)", heading)
                    or re.fullmatch(rf"{kind}\s*\({level}\)", heading)):
                levels.add(level)
    return next(iter(levels)) if len(levels) == 1 else "UNKNOWN" if levels else None


def transport_visual_context(document, kind, gross_weight):
    """Capture the minimal verified source context in the existing v3 candidate list."""
    if not isinstance(document, ResolvedPdfDocument) or not document.visual_pages:
        return []
    if explicit_bill_hierarchy(document) or any(
        page.source != TextResolutionSource.TEXT_LAYER
        and (page.source != TextResolutionSource.CROSS_VERIFIED_VISUAL or page.verification_level != VerificationLevel.CROSS_VERIFIED)
        for page in document.pages
    ):
        return []
    for page in document.pages:
        for line in page.text.splitlines():
            purpose = document_purpose(line)
            if purpose is not None and purpose.value == kind.value:
                context = [ExtractionCandidate(
                    field_path=_OCR_KIND, source_document_id=document.document_id, page=page.page,
                    raw_value=line, typed_value=kind.value, extraction_method=_OCR_CONTEXT_METHOD,
                )]
                if unit := read_weight_unit(document, gross_weight):
                    context.append(ExtractionCandidate(
                        field_path=_OCR_WEIGHT_UNIT, source_document_id=document.document_id, page=unit.page,
                        raw_value=unit.raw_value, typed_value=unit.normalized_value, extraction_method=_OCR_CONTEXT_METHOD,
                    ))
                return context
    return []


def read_transport_context(document, result, expected_kind):
    """Evaluate native purpose first, then a stored cross-verified PDF context if needed."""
    purpose = document_purpose(visible_text(document))
    kind = purpose.value if purpose is not None else None
    hierarchy = explicit_bill_hierarchy(document)
    gross_weight = result.transport_document.gross_weight
    unit = read_weight_unit(document, gross_weight)
    if not isinstance(document, ParsedPdfDocument) or kind not in {None, expected_kind} or hierarchy:
        return kind, hierarchy, unit
    proof = [
        candidate for candidate in result.candidates
        if (candidate.extraction_method == _OCR_CONTEXT_METHOD and candidate.source_document_id == document.document_id
            and candidate.page is not None and 1 <= candidate.page <= document.page_count
            and candidate.sheet is None and candidate.cell is None)
    ]
    headings = [candidate for candidate in proof if candidate.field_path == _OCR_KIND]
    if len(headings) != 1 or headings[0].typed_value != expected_kind:
        return kind, hierarchy, unit
    heading_purpose = document_purpose(headings[0].raw_value)
    if heading_purpose is None or heading_purpose.value != expected_kind:
        return kind, hierarchy, unit
    units = [candidate for candidate in proof if candidate.field_path == _OCR_WEIGHT_UNIT]
    if unit is None and gross_weight is not None and gross_weight.origin == ValueOrigin.EXTRACTED and len(units) == 1:
        observed = units[0]
        normalized = normalize_unit(observed.raw_value)
        if observed.page == gross_weight.page and normalized in {"KG", "G", "T"} and observed.typed_value == normalized:
            unit = CanonicalField[str](raw_value=observed.raw_value, normalized_value=normalized, origin=ValueOrigin.EXTRACTED,
                source_document_id=document.document_id, page=observed.page, extraction_method=_OCR_CONTEXT_METHOD)
    return expected_kind, hierarchy, unit
