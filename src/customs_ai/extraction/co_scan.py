"""Read literal Form E evidence from independent, page-scoped OCR transcripts."""

from datetime import date
from math import ceil, floor, isfinite
import re
from typing import Literal

from pydantic import Field

from customs_ai.classification.text_utils import normalize_text
from customs_ai.domain.dossier import DocumentMeta, DossierModel, SupportingEvidence
from customs_ai.domain.enums import ValueOrigin
from customs_ai.domain.schema import CanonicalField
from customs_ai.extraction.enums import ExtractionStatus
from customs_ai.extraction.mapper import parse_date
from customs_ai.vision.evaluator import TextQualityEvaluator
from customs_ai.vision.models import ProviderTextResult


_PROVIDERS = ("Windows OCR", "RapidOCR")
_TITLE = re.compile(r"(?:PREFERENTIAL TARIFF )?CERTIFICATE OF ORIGIN")
_OVERLEAF = re.compile(r"OVERLEAF NOTES(?: FOR FORM E)?")
_REFERENCE_LABEL = re.compile(r"^REFERENCE\s*NO(?:\.|(?=[ \t:：]|$))[ \t]*[:：]?[ \t]*(.*)$", re.I)
_REFERENCE = re.compile(r"(?=[A-Za-z0-9./_-]*[0-9])[A-Za-z0-9][A-Za-z0-9./_-]{3,127}")
_ISSUE_LABEL = re.compile(r"^(?:ISSUE DATE|DATE OF ISSUE)\s*[:：]\s*(.*)$", re.I)
_CERTIFICATION = re.compile(r"^12[.:\s]+CERTIFICATION(?:\W|$)")
_NEXT_BOX = re.compile(r"^13(?:[.:\s]+|$)")
_MONTHS = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")
_MONTH_DATE = re.compile(r"\b(" + "|".join(_MONTHS) + r")\.? *([0-9]{1,2})(?: *, *| +)([0-9]{4})\b", re.I)
_ISO_DATE = re.compile(r"\b[0-9]{4}[-/.][0-9]{2}[-/.][0-9]{2}\b")
_OTHER_TITLES = frozenset({"COMMERCIAL INVOICE", "PACKING LIST", "BILL OF LADING", "AIR WAYBILL",
                           "ARRIVAL NOTICE", "IMPORT PERMIT", "CUSTOMS DECLARATION"})
_METHOD = "cross_verified_form_e_scan"
_REGION_METHOD = "cross_verified_form_e_reference_region"


class CoScanObservation(DossierModel):
    field: Literal["reference", "issue_date"]
    provider: Literal["Windows OCR", "RapidOCR"]
    page: int = Field(ge=1)
    raw_value: str = Field(min_length=1, max_length=128)
    reading: Literal["page", "reference_region", "certification_region"] = "page"


class CoScanResult(DossierModel):
    document_id: str
    shipment_id: str
    source_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    snapshot_id: str | None = None
    status: ExtractionStatus
    evidence: SupportingEvidence | None = None
    issue_date: CanonicalField[date] | None = None
    certificate_pages: list[int] = Field(default_factory=list)
    overleaf_pages: list[int] = Field(default_factory=list)
    observations: list[CoScanObservation] = Field(default_factory=list)
    issues: list[str] = Field(default_factory=list)


def _date(raw: str) -> date | None:
    match = _MONTH_DATE.fullmatch(raw)
    if match is not None:
        month, day, year = match.groups()
        try:
            return date(int(year), _MONTHS.index(month.upper()) + 1, int(day))
        except ValueError:
            return None
    return parse_date(raw)


def _read_page(result: ProviderTextResult, page: int):
    lines = [line.strip() for line in result.text.splitlines() if line.strip()]
    headings = [normalize_text(line).upper().rstrip(" :") for line in lines]
    co_title = any(_TITLE.fullmatch(line) for line in headings)
    overleaf = any(_OVERLEAF.fullmatch(line) for line in headings)
    if overleaf and not co_title and not _OTHER_TITLES.intersection(headings):
        return "overleaf", [], False
    if not co_title or "FORM E" not in headings or overleaf or _OTHER_TITLES.intersection(headings):
        return "unknown", [], False
    observations = []
    in_certification = False
    malformed_reference = False
    for index, (raw, heading) in enumerate(zip(lines, headings, strict=True)):
        reference = _REFERENCE_LABEL.fullmatch(raw)
        if reference is not None:
            value = reference.group(1).strip() or (lines[index + 1] if index + 1 < len(lines) else "")
            if _REFERENCE.fullmatch(value):
                observations.append(CoScanObservation(field="reference", provider=result.provider, page=page, raw_value=value))
            else:
                malformed_reference = True
        if _NEXT_BOX.match(heading):
            in_certification = False
        if _CERTIFICATION.match(heading) or (heading == "CERTIFICATION" and index and headings[index-1] in {"12", "12."}):
            in_certification = True
        dates = []
        if explicit := _ISSUE_LABEL.fullmatch(raw):
            dates = [explicit.group(1).strip()]
        elif in_certification:
            dates = [match.group() for pattern in (_MONTH_DATE, _ISO_DATE) for match in pattern.finditer(raw)]
        observations.extend(CoScanObservation(field="issue_date", provider=result.provider, page=page, raw_value=value)
                            for value in dates if 0 < len(value) <= 128)
    return "certificate", observations, malformed_reference


def _values(observations, field, convert):
    return {convert(observation.raw_value) for observation in observations if observation.field == field}


def _word_bounds(word, width, height):
    bounds = word.get("bounds") if isinstance(word, dict) else None
    if not isinstance(bounds, list) or len(bounds) != 4 or any(
        type(value) not in (float, int) or not isfinite(value) for value in bounds
    ):
        return None
    x, y, w, h = bounds
    if x < 0 or y < 0 or w <= 0 or h <= 0 or x + w > width or y + h > height:
        return None
    return x, y, x + w, y + h


def certification_box(results, size, quality):
    """A two-column Form E can place box 13 before the date in OCR reading order."""
    if len(results) != 2 or {result.provider for result in results} != set(_PROVIDERS):
        return None
    for result in results:
        role, observations, _ = _read_page(result, 1)
        if role != "certificate" or not quality.evaluate_provider_result(result.text, result.confidence):
            return None
        dates = _values(observations, "issue_date", _date)
        if len(dates) != (1 if result.provider == "Windows OCR" else 0):
            return None
    rapid = next(result for result in results if result.provider == "RapidOCR")
    content = rapid.structured_content
    lines = content.get("lines") if isinstance(content, dict) else None
    if not isinstance(lines, list):
        return None
    headers, captions, candidates = [], [], []
    for line in lines:
        bounds = _word_bounds(line, *size)
        if bounds is None or not isinstance(line.get("text"), str):
            return None
        heading = normalize_text(line["text"]).upper()
        if _CERTIFICATION.match(heading):
            headers.append(bounds)
        elif re.fullmatch(r"PLACE AND DATE,? SIGNATURE AND STAMP OF CERTIFYING AUTHORITY", heading):
            captions.append(bounds)
        elif re.search(r"\b[0-9]{4}$", heading):
            candidates.append(bounds)
    if len(headers) != 1 or len(captions) != 1:
        return None
    left, top, right, bottom = captions[0]
    x, _, end, y = headers[0]
    if y >= top or end <= left or x >= right:
        return None
    nearby = [(l, t, r, b) for l, t, r, b in candidates
              if left <= l < r <= right and y < t < b <= top and top - b <= bottom - top]
    if len(nearby) != 1:
        return None
    l, t, r, b = nearby[0]
    pad = max(1, floor((b - t) * .1))
    return max(0, floor(l) - pad), max(0, floor(t) - pad), min(size[0], ceil(r) + pad), min(floor(top), ceil(b) + pad)


def reference_recheck_box(results: list[ProviderTextResult], size: tuple[int, int],
                          quality: TextQualityEvaluator) -> tuple[int, int, int, int] | None:
    """Locate one physically labelled field when the two page readings disagree."""
    if len(results) != len(_PROVIDERS) or {result.provider for result in results} != set(_PROVIDERS):
        return None
    values = {}
    for result in results:
        if not quality.evaluate_provider_result(result.text, result.confidence):
            return None
        role, observations, malformed = _read_page(result, 1)
        references = [item.raw_value for item in observations if item.field == "reference"]
        if role != "certificate" or malformed or len(references) != 1:
            return None
        values[result.provider] = references[0]
    if len(set(values.values())) != 2:
        return None

    windows = next(result for result in results if result.provider == "Windows OCR")
    content = windows.structured_content
    regions = content.get("references") if isinstance(content, dict) else None
    if not isinstance(regions, list) or len(regions) != 1 or not isinstance(regions[0], dict):
        return None
    words = regions[0].get("words")
    if not isinstance(words, list) or len(words) != 3 or any(not isinstance(word, dict) for word in words):
        return None
    label, qualifier, value = (word.get("text") for word in words)
    if (not isinstance(label, str) or label.casefold() != "reference"
            or not isinstance(qualifier, str) or qualifier.casefold().rstrip(".:：") != "no"
            or value != values["Windows OCR"]):
        return None
    width, height = size
    boxes = [_word_bounds(word, width, height) for word in words]
    if any(box is None for box in boxes):
        return None
    label_box, qualifier_box, value_box = boxes
    x, y, right, bottom = value_box
    if label_box[2] > qualifier_box[0] or qualifier_box[2] > x:
        return None
    text_height = bottom - y
    if (max(y, qualifier_box[1], label_box[1]) >= min(bottom, qualifier_box[3], label_box[3])
            or x - qualifier_box[2] > 4 * text_height):
        return None
    pad = max(2, floor(text_height * .16))
    left = max(ceil(qualifier_box[2]), floor(x) - pad)
    if y < pad or right + pad > width or bottom + pad > height:
        return None
    return left, floor(y) - pad, ceil(right) + pad, ceil(bottom) + pad


def _focused_references(page, results, quality):
    return [
        CoScanObservation(field="reference", provider=result.provider, page=page,
                          raw_value=result.text.strip(), reading="reference_region")
        for result in results
        if (result.provider in _PROVIDERS and _REFERENCE.fullmatch(result.text.strip())
            and (result.provider == "Windows OCR" or (
                result.confidence is not None and result.confidence >= quality.config.min_confidence_threshold)))
    ]


def read_co_scan(document_id: str, shipment_id: str, source_hash: str,
                 pages: list[list[ProviderTextResult]], quality: TextQualityEvaluator, *,
                 focused_pages: dict[int, list[ProviderTextResult]] | None = None,
                 certification_pages: dict[int, list[ProviderTextResult]] | None = None) -> CoScanResult:
    """Match critical fields exactly per physical page, retaining both readouts."""
    certificate_pages, overleaf_pages, observations = [], [], []
    references, dates, issues = [], [], set()
    for page, provider_results in enumerate(pages, 1):
        readings = {}
        for result in provider_results:
            if result.provider in _PROVIDERS and quality.evaluate_provider_result(result.text, result.confidence):
                if result.provider in readings:
                    issues.add("CO_PROVIDER_DUPLICATED")
                readings[result.provider] = _read_page(result, page)
                if readings[result.provider][0] == "certificate" and any(
                    (match := _ISSUE_LABEL.fullmatch(line.strip())) and _date(match.group(1).strip()) is None
                    for line in result.text.splitlines()
                ):
                    issues.add("CO_ISSUE_DATE_UNVERIFIED")
        roles = {role for role, _, _ in readings.values()}
        if roles == {"overleaf"} and len(readings) == len(_PROVIDERS):
            overleaf_pages.append(page)
            continue
        if "certificate" not in roles:
            issues.add("CO_PAGE_UNVERIFIED")
            continue
        certificate_pages.append(page)
        observations.extend(item for _, group, _ in readings.values() for item in group)
        if roles != {"certificate"} or len(readings) != len(_PROVIDERS):
            issues.add("CO_PAGE_UNVERIFIED")
            continue
        page_groups = [readings[provider][1] for provider in _PROVIDERS]
        malformed_reference = any(bad_reference for _, _, bad_reference in readings.values())
        if malformed_reference:
            issues.add("CO_REFERENCE_UNVERIFIED")
        left, right = [_values(group, "reference", str) for group in page_groups]
        if focused_pages is not None and page in focused_pages:
            focused = _focused_references(page, focused_pages[page], quality)
            observations.extend(focused)
            focused_values = {item.raw_value for item in focused}
            if (not malformed_reference and len(left) == len(right) == 1 and left != right
                    and len(focused) == 2 and {item.provider for item in focused} == set(_PROVIDERS)
                    and len(focused_values) == 1 and focused_values <= (left | right)):
                references.append(next(item for item in focused if item.provider == "Windows OCR"))
            else:
                issues.add("CO_REFERENCE_CONFLICT" if len(left | right | focused_values) > 1
                           else "CO_REFERENCE_UNVERIFIED")
        elif left != right or len(left) != 1:
            issues.add("CO_REFERENCE_CONFLICT" if len(left | right) > 1 else "CO_REFERENCE_UNVERIFIED")
        else:
            references.append(next(item for item in page_groups[0] if item.field == "reference"))
        left, right = [_values(group, "issue_date", _date) for group in page_groups]
        if len(left) == 1 and not right and certification_pages and page in certification_pages:
            readings = certification_pages[page]
            region = []
            for result in readings:
                matches = [m.group() for pattern in (_MONTH_DATE, _ISO_DATE) for m in pattern.finditer(result.text)]
                if (len(matches) == 1 and result.provider in _PROVIDERS and _date(matches[0])
                        and quality.evaluate_provider_result(result.text, result.confidence)):
                    region.append(CoScanObservation(field="issue_date", provider=result.provider, page=page,
                                                    raw_value=matches[0], reading="certification_region"))
            observations.extend(region)
            if len(readings) == len(region) == 2 and {item.provider for item in region} == set(_PROVIDERS):
                right = _values(region, "issue_date", _date)
        if left == right and len(left) == 1 and None not in left:
            dates.append(next(item for item in page_groups[0] if item.field == "issue_date"))
        elif left or right:
            issues.add("CO_ISSUE_DATE_UNVERIFIED")

    if not certificate_pages:
        issues.add("FORM_E_NOT_ESTABLISHED")
    unique_refs = {item.raw_value for item in references}
    if len(unique_refs) > 1:
        issues.add("CO_REFERENCE_CONFLICT")
    unique_dates = {_date(item.raw_value) for item in dates}
    if dates and len(dates) != len(certificate_pages):
        issues.add("CO_ISSUE_DATE_UNVERIFIED")
    if len(unique_dates) > 1:
        issues.add("CO_ISSUE_DATE_CONFLICT")
    verified_ref = []
    reference_blocked = issues.intersection({"CO_PROVIDER_DUPLICATED", "CO_PAGE_UNVERIFIED",
                                             "CO_REFERENCE_CONFLICT", "CO_REFERENCE_UNVERIFIED"})
    if not reference_blocked and len(unique_refs) == 1:
        item = next((reference for reference in references if reference.reading == "reference_region"), references[0])
        method = _REGION_METHOD if item.reading == "reference_region" else _METHOD
        verified_ref = [CanonicalField[str](origin=ValueOrigin.EXTRACTED, source_document_id=document_id, page=item.page,
                          raw_value=item.raw_value, normalized_value=item.raw_value, extraction_method=method)]
    verified_date = None
    if verified_ref and len(unique_dates) == 1 and not issues.intersection({"CO_ISSUE_DATE_UNVERIFIED", "CO_ISSUE_DATE_CONFLICT"}):
        item = dates[0]
        verified_date = CanonicalField[date](origin=ValueOrigin.EXTRACTED, source_document_id=document_id, page=item.page,
                        raw_value=item.raw_value, normalized_value=_date(item.raw_value), extraction_method=_METHOD)
    evidence = None
    if certificate_pages:
        evidence = SupportingEvidence(kind="CERTIFICATE_OF_ORIGIN", references=verified_ref,
            meta=DocumentMeta(document_id=document_id, source_hash=source_hash, shipment_scope=shipment_id,
                              requires_review=bool(issues) or not verified_ref))
    return CoScanResult(document_id=document_id, shipment_id=shipment_id, source_hash=source_hash,
        status=ExtractionStatus.EXTRACTED if evidence and not evidence.meta.requires_review else ExtractionStatus.NEEDS_REVIEW,
        evidence=evidence, issue_date=verified_date, certificate_pages=certificate_pages, overleaf_pages=overleaf_pages,
        observations=observations, issues=sorted(issues))
