"""Physical evidence needed by dossier checks outside canonical envelopes."""

import re

from customs_ai.domain.enums import ValueOrigin
from customs_ai.domain.schema import CanonicalField
from customs_ai.extraction.packing_headers import DeterministicPackingHeaderExtractor
from customs_ai.extraction.transport_safety import visible_text
from customs_ai.normalization.core import normalize_unit
from customs_ai.parsers.models import ParsedPdfDocument, ParsedWorkbook
from customs_ai.vision.evaluator import TextQualityEvaluator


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
    if isinstance(document, ParsedPdfDocument):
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
