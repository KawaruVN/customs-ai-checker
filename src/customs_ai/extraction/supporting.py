"""Recognize explicitly titled conditional evidence and its physical references."""

from hashlib import sha256
import re

from customs_ai.classification.document_purpose import visible_text
from customs_ai.classification.text_utils import normalize_text
from customs_ai.domain.dossier import DocumentMeta, SupportingEvidence
from customs_ai.domain.enums import ValueOrigin
from customs_ai.domain.schema import CanonicalField
from customs_ai.extraction.packing_headers import DeterministicPackingHeaderExtractor
from customs_ai.parsers.models import ParsedPdfDocument
from customs_ai.vision.evaluator import TextQualityEvaluator

_TITLES = {
    "CERTIFICATE_OF_ORIGIN": {"CERTIFICATE OF ORIGIN", "GIẤY CHỨNG NHẬN XUẤT XỨ", "原产地证", "原產地證"},
    "PERMIT": {"IMPORT PERMIT", "EXPORT PERMIT", "GIẤY PHÉP NHẬP KHẨU", "GIẤY PHÉP XUẤT KHẨU"},
    "SPECIALIZED_INSPECTION": {"SPECIALIZED INSPECTION CERTIFICATE", "GIẤY CHỨNG NHẬN KIỂM TRA CHUYÊN NGÀNH"},
}
_LABELS = {
    "CERTIFICATE_OF_ORIGIN": ("C/O NO", "C/O NUMBER", "CERTIFICATE NO", "SỐ C/O", "原产地证号", "原產地證號"),
    "PERMIT": ("PERMIT NO", "PERMIT NUMBER", "SỐ GIẤY PHÉP"),
    "SPECIALIZED_INSPECTION": ("CERTIFICATE NO", "INSPECTION CERTIFICATE NO", "SỐ GIẤY CHỨNG NHẬN"),
}
_OTHER_TITLES = {"COMMERCIAL INVOICE", "PACKING LIST", "ARRIVAL NOTICE", "BILL OF LADING", "AIR WAYBILL",
                 "SEA WAYBILL", "CUSTOMS DECLARATION", "CARGO MANIFEST"}
_DECLARATION_TITLE = re.compile(
    r"(?:TỜ KHAI HẢI QUAN|TỜ KHAI HÀNG H(?:ÓA|OÁ) (?:NHẬP|XUẤT) KHẨU)(?: *\([^)]*\))?"
)


class _ReferenceReader(DeterministicPackingHeaderExtractor):
    def __init__(self, kind, form_e_pages):
        self.quality = TextQualityEvaluator()
        self.form_e_pages = form_e_pages
        self.labels = [self._compile("references", alias) for alias in _LABELS[kind]]
        if form_e_pages:
            self.labels.extend(self._compile("form_e_reference", alias) for alias in ("REFERENCE NO.", "REFERENCE NO"))
        self.labels.sort(key=lambda label: len(label.alias), reverse=True)

    def _observe(self, path, raw, value, doc_id, observations, issues, *, page=None,
                 sheet=None, cell=None, confidence=None, blocked=False):
        if path == "form_e_reference" and page not in self.form_e_pages:
            return
        number = value.strip() if type(value) is str else ""
        if blocked or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,127}", number):
            observations.append(None)
            return
        observations.append(CanonicalField[str](raw_value=raw, normalized_value=number,
            origin=ValueOrigin.EXTRACTED, source_document_id=doc_id, page=page, sheet=sheet,
            cell=cell, extraction_method="deterministic_supporting_reference"))


def read_supporting_evidence(document, *, source_hash, shipment_id):
    """A presence/reference observation only. Applicability is reviewed separately."""
    lines = {normalize_text(line).upper() for line in visible_text(document).splitlines()}
    kinds = [kind for kind, titles in _TITLES.items() if titles & lines]
    if (len(kinds) != 1 or _OTHER_TITLES & lines
            or any(_DECLARATION_TITLE.fullmatch(line) for line in lines)):
        return None
    kind = kinds[0]
    form_e_pages = set()
    if kind == "CERTIFICATE_OF_ORIGIN" and isinstance(document, ParsedPdfDocument):
        for page in document.pages:
            headings = {normalize_text(line).upper() for line in page.text.splitlines()}
            if "FORM E" in headings and _TITLES[kind] & headings:
                form_e_pages.add(page.page)
    reader = _ReferenceReader(kind, form_e_pages)
    observations, issues = [], []
    if isinstance(document, ParsedPdfDocument):
        reader._pdf(document, observations, issues)
    else:
        reader._workbook(document, observations, issues)
    resolved = not issues and observations and None not in observations
    # Multiple different header reference numbers do not establish one identity.
    resolved = bool(resolved and len({field.normalized_value for field in observations}) == 1)
    evidence_id = "SUP-" + sha256(f"supporting/1:{kind}:{source_hash}".encode()).hexdigest()
    return SupportingEvidence(kind=kind, references=observations[:1] if resolved else [],
        meta=DocumentMeta(document_id=document.document_id, extraction_id=evidence_id,
                          source_hash=source_hash, shipment_scope=shipment_id,
                          requires_review=not resolved))
