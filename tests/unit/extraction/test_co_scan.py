from datetime import date

import pytest

from customs_ai.extraction.co_scan import certification_box, read_co_scan, reference_recheck_box
from customs_ai.extraction.enums import ExtractionStatus
from customs_ai.vision.evaluator import TextQualityEvaluator
from customs_ai.vision.models import ProviderTextResult


def _form(reference="0000042-ab", extra=""):
    return (
        f"Reference No. {reference}\nCERTIFICATE OF ORIGIN\nFORM E\n"
        "11. Declaration by the exporter\nNOV. 02, 2026\n"
        "12. Certification\nNOV. 28, 2026\n13. Other details\n"
        + extra
    )


def _providers(first, second):
    return [ProviderTextResult(provider="Windows OCR", text=first),
            ProviderTextResult(provider="RapidOCR", text=second, confidence=0.9)]


def _read(*pages):
    return read_co_scan("CO-SYNTHETIC", "SHP-SYNTHETIC", "a" * 64, list(pages), TextQualityEvaluator())


def test_cross_verified_certificate_keeps_literal_reference_date_and_physical_pages():
    notes = "OVERLEAF NOTES\nInstruction for using FORM E and filling the reference field."
    result = _read(_providers(_form(), _form()), _providers(_form(), _form()), _providers(notes, notes))
    assert result.status == ExtractionStatus.EXTRACTED
    assert result.certificate_pages == [1, 2]
    assert result.overleaf_pages == [3]
    reference, = result.evidence.references
    assert reference.normalized_value == reference.raw_value == "0000042-ab"
    assert reference.page == 1 and reference.source_document_id == result.document_id
    assert result.issue_date.raw_value == "NOV. 28, 2026"
    assert result.issue_date.normalized_value == date(2026, 11, 28)
    assert {item.page for item in result.observations} == {1, 2}


@pytest.mark.parametrize("incorrect", ["000042-ab", "0000042-AB", "0000042-ac"])
def test_reference_disagreement_is_never_resolved_by_majority(incorrect):
    result = _read(_providers(_form(), _form()), _providers(_form(), _form(incorrect)), _providers(_form(), _form()))
    assert result.status == ExtractionStatus.NEEDS_REVIEW
    assert result.evidence.meta.requires_review and result.evidence.references == []
    assert result.issue_date is None
    assert "CO_REFERENCE_CONFLICT" in result.issues
    assert any(item.page == 2 and item.raw_value == incorrect for item in result.observations)


def test_different_certificates_inside_one_pdf_are_not_linked():
    another = _form("0000008-ab")
    result = _read(_providers(_form(), _form()), _providers(another, another))
    assert result.evidence.references == [] and "CO_REFERENCE_CONFLICT" in result.issues


def test_incomplete_second_reference_is_not_silently_dropped():
    second = _form(extra="Reference No. ???")
    result = _read(_providers(_form(), second))
    assert result.status == ExtractionStatus.NEEDS_REVIEW and result.evidence.references == []
    assert "CO_REFERENCE_UNVERIFIED" in result.issues


@pytest.mark.parametrize("second", ["", "COMMERCIAL INVOICE\nReference No. 0000042-ab", "See FORM E instructions for a C/O reference."])
def test_unverified_reading_is_only_a_preview(second):
    result = _read(_providers(_form(), second))
    assert result.status == ExtractionStatus.NEEDS_REVIEW and result.evidence.references == []
    assert any(item.raw_value == "0000042-ab" for item in result.observations)


def test_date_conflict_is_a_review_issue_without_selecting_a_date():
    deviates = _form().replace("NOV. 28", "NOV. 29")
    result = _read(_providers(_form(), deviates))
    assert result.status == ExtractionStatus.NEEDS_REVIEW
    assert len(result.evidence.references) == 1
    assert result.issue_date is None and "CO_ISSUE_DATE_UNVERIFIED" in result.issues


@pytest.mark.parametrize("other", ["ISSUE DATE: invalid", "DATE OF ISSUE:", "ISSUE DATE: 2026-02-30"])
def test_malformed_explicit_date_cannot_be_ignored(other):
    result = _read(_providers(_form(), _form(extra=other)))
    assert result.issue_date is None and "CO_ISSUE_DATE_UNVERIFIED" in result.issues


def test_missing_date_on_second_certificate_prevents_date_verification():
    incomplete = _form().replace("NOV. 28, 2026", "")
    result = _read(_providers(_form(), _form()), _providers(incomplete, incomplete))
    assert result.issue_date is None and "CO_ISSUE_DATE_UNVERIFIED" in result.issues


def test_notes_are_not_a_form_even_with_the_same_reference_and_words():
    notes = "OVERLEAF NOTES\nRefer to CERTIFICATE OF ORIGIN (FORM E)\nReference No. 0000042-ab"
    result = _read(_providers(notes, notes))
    assert result.evidence is None and not result.observations
    assert result.overleaf_pages == [1]


def test_reference_label_does_not_match_a_prefix_of_another_word():
    unrelated = _form().replace("Reference No. 0000042-ab", "REFERENCE NOISE0000042-ab")
    result = _read(_providers(unrelated, unrelated))
    assert result.status == ExtractionStatus.NEEDS_REVIEW
    assert result.evidence.references == []
    assert not [item for item in result.observations if item.field == "reference"]


def test_compact_printed_month_date_matches_the_spaced_reading():
    compact = _form().replace("NOV. 28, 2026", "NOV.28,2026")
    result = _read(_providers(_form(), compact))
    assert result.status == ExtractionStatus.EXTRACTED
    assert result.issue_date.normalized_value == date(2026, 11, 28)


def test_interleaved_certification_date_requires_two_independent_reads_in_same_region():
    windows = _form().replace("12. Certification", "12.\nCertification")
    rapid = _form().replace("NOV. 28, 2026", "13.\nOther city, NOV. _28, 2026")
    page = _providers(windows, rapid)
    lines = [
        {"text": "12. Certification", "bounds": [90, 90, 50, 10]},
        {"text": "NOV. 02, 2026", "bounds": [2, 140, 80, 10]},
        {"text": "Other city, NOV. _28, 2026", "bounds": [120, 140, 70, 10]},
        {"text": "Place and date, signature and stamp of certifying authority", "bounds": [100, 156, 100, 10]},
    ]
    page[1].structured_content = {"lines": lines}
    quality = TextQualityEvaluator()
    assert certification_box(page, (210, 180), quality) == (119, 139, 191, 151)
    assert _read(page).issue_date is None
    for day in ("28", "29"):
        reread = _providers("Other city, NOV. 28, 2026", f"Other city, NOV. {day}, 2026")
        result = read_co_scan("doc", "shipment", "b" * 64, [page], quality, certification_pages={1: reread})
        if day == "28":
            assert result.issue_date.normalized_value == date(2026, 11, 28)
            assert sum(item.reading == "certification_region" for item in result.observations) == 2
        else:
            assert result.issue_date is None and "CO_ISSUE_DATE_UNVERIFIED" in result.issues
    lines.append(lines[2])
    assert certification_box(page, (210, 180), quality) is None
    del lines[-2:]
    assert certification_box(page, (210, 180), quality) is None


def _positioned_readings():
    results = _providers(_form("0000442-ab"), _form())
    results[0].structured_content = {"references": [{"words": [
        {"text": "Reference", "bounds": [15, 10, 45, 10]},
        {"text": "No.", "bounds": [65, 10, 15, 10]},
        {"text": "0000442-ab", "bounds": [84, 10, 54, 10]},
    ]}]}
    return results


def test_reference_recheck_uses_only_the_value_box_after_the_label():
    assert reference_recheck_box(_positioned_readings(), (150, 100), TextQualityEvaluator()) == (82, 8, 140, 22)


@pytest.mark.parametrize("geometry", [
    [84, 10, 120, 10],  # Outside the rendered image.
    [84, 30, 54, 10],   # Another visual line.
    [70, 10, 54, 10],   # Overlaps the label.
    [True, 10, 54, 10],  # Invalid coordinates.
])
def test_invalid_reference_geometry_never_supplies_a_crop(geometry):
    results = _positioned_readings()
    results[0].structured_content["references"][0]["words"][-1]["bounds"] = geometry
    assert reference_recheck_box(results, (150, 100), TextQualityEvaluator()) is None


def _recheck(focused):
    return read_co_scan("CO-SYNTHETIC", "SHP-SYNTHETIC", "a" * 64, [_positioned_readings()],
                        TextQualityEvaluator(), focused_pages={1: focused})


def test_two_literal_region_readings_resolve_single_label_and_preserve_original_disagreement():
    result = _recheck(_providers("0000042-ab", "0000042-ab"))
    assert result.status == ExtractionStatus.EXTRACTED
    field, = result.evidence.references
    assert field.raw_value == "0000042-ab" and field.page == 1
    assert field.extraction_method == "cross_verified_form_e_reference_region"
    assert {(item.raw_value, item.reading) for item in result.observations if item.field == "reference"} == {
        ("0000442-ab", "page"), ("0000042-ab", "page"), ("0000042-ab", "reference_region"),
    }


@pytest.mark.parametrize("focused", [
    _providers("0000042-ab", "0000442-ab"),
    _providers("0000099-ab", "0000099-ab"),  # Might be a neighboring printed number.
    _providers("0000042-ab", "0000042-ab")[:1],
    [ProviderTextResult(provider="Windows OCR", text="0000042-ab"),
     ProviderTextResult(provider="RapidOCR", text="0000042-ab", confidence=0.3)],
])
def test_unsafe_reference_reread_does_not_authorize_any_candidate(focused):
    result = _recheck(focused)
    assert result.status == ExtractionStatus.NEEDS_REVIEW and result.evidence.references == []
