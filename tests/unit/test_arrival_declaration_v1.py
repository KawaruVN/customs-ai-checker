"""Synthetic AN evidence and honest structured/manual declaration contracts."""

from datetime import date, datetime, timezone
from decimal import Decimal
import hashlib

from openpyxl import Workbook
import pytest
from pydantic import ValidationError

from customs_ai.application.declaration_intake import manual_field, parse_declaration_draft, revise_declaration_draft
from customs_ai.domain.dossier import (
    AcceptedException, ArrivalNotice, DeclarationDraft, DocumentMeta, DossierInput,
    InvoiceEvidence, TransportEvidence,
)
from customs_ai.domain.enums import ValueOrigin
from customs_ai.domain.schema import CanonicalField, CanonicalShipment, Invoice, TransportDocument
from customs_ai.extraction.arrival import extract_arrival_notice
from customs_ai.extraction.enums import ExtractionStatus
from customs_ai.extraction.workflow_evidence import read_weight_unit
from customs_ai.parsers.excel import XlsxParser
from customs_ai.parsers.models import ParsedPdfDocument, ParsedPdfPage


def cf(value, **changes):
    return CanonicalField(normalized_value=value, raw_value=str(value), origin=ValueOrigin.EXTRACTED,
                          source_document_id="AN-1", page=1, **changes)


def pdf(text, **changes):
    return ParsedPdfDocument(document_id="AN-1", page_count=1, has_text_layer=True,
                             needs_ocr=False, pages=[ParsedPdfPage(page=1, text=text)], **changes)


def test_manual_declared_values_are_not_fabricated_document_evidence():
    value = manual_field("000012")
    assert value.origin == ValueOrigin.MANUAL
    assert value.raw_value == value.normalized_value == "000012"
    assert value.source_document_id is value.page is value.cell is value.confidence is None
    assert manual_field("113.0000", kind="decimal").normalized_value.as_tuple() == Decimal("113.0000").as_tuple()
    assert manual_field("2026-12-03", kind="date").normalized_value == date(2026, 12, 3)


@pytest.mark.parametrize("value,kind", [
    (None, "str"), (True, "decimal"), ("1,200", "decimal"), ("NaN", "decimal"),
    ("=1+1", "decimal"), ("01/02/2026", "date"), ("2026-02-30", "date"),
    ("", "str"), (12, "str"), ("X", "unknown"),
])
def test_ambiguous_manual_values_fail_instead_of_becoming_guessed_defaults(value, kind):
    with pytest.raises(ValueError):
        manual_field(value, kind=kind)


def test_manual_revision_retains_original_and_versions_with_actor():
    before = DeclarationDraft(actor="local-operator", bill_number=manual_field("000001"))
    snapshot = before.model_dump_json()
    after = revise_declaration_draft(before, {"bill_number": manual_field("000002")}, actor="review-operator")
    assert before.model_dump_json() == snapshot
    assert after.draft_id == before.draft_id
    assert after.version == 2 and after.actor == "review-operator"
    assert after.bill_number.normalized_value == "000002"
    assert before.bill_number.normalized_value == "000001"


def test_dossier_json_roundtrip_preserves_units_scope_dates_precision_and_roles():
    an = ArrivalNotice(meta=DocumentMeta(document_id="AN-1", shipment_scope="SCOPE", hierarchy="HOUSE"),
                       mode="AIR", bill_number=cf("000009"), gross_weight=cf(Decimal("113.0000")),
                       weight_unit=cf("kg"), eta=cf(date(2026, 12, 4)))
    value = DossierInput(mode="AIR", scope="SCOPE", arrival_notices=[an],
                         declaration=DeclarationDraft(actor="local-user", gross_weight=manual_field("113.0000", kind="decimal")))
    restored = DossierInput.model_validate_json(value.model_dump_json())
    assert restored.arrival_notices[0].gross_weight.normalized_value.as_tuple() == Decimal("113.0000").as_tuple()
    assert type(restored.arrival_notices[0].eta.normalized_value) is date
    assert restored.arrival_notices[0].meta.hierarchy == "HOUSE"
    assert restored.arrival_notices[0].actual_arrival is None
    assert restored.arrival_notices[0].net_weight is None
    assert restored.arrival_notices[0].meta.active_confirmed is False
    assert restored.declaration.gross_weight.origin == ValueOrigin.MANUAL
    assert CanonicalShipment().schema_version == "0.1"
    assert not hasattr(TransportDocument(), "arrival_notice")


@pytest.mark.parametrize("change", [
    {"unknown": True}, {"mode": "ROAD"}, {"gross_weight": cf(Decimal("NaN"))},
    {"gross_weight": {"normalized_value": "1", "origin": "EXTRACTED", "raw_value": "1"}},
    {"gross_weight": CanonicalField(normalized_value=Decimal("1"), origin=ValueOrigin.EXTRACTED,
                                      raw_value="1", source_document_id="OTHER", page=1)},
    {"gross_weight": CanonicalField(normalized_value=Decimal("1"), origin=ValueOrigin.EXTRACTED,
                                      raw_value="1", source_document_id="AN-1")},
])
def test_strict_unsupported_unproven_and_cross_document_values_fail(change):
    with pytest.raises(ValidationError):
        ArrivalNotice.model_validate({"meta": {"document_id": "AN-1"}, "mode": "AIR"} | change)


def test_nested_mutations_and_duplicate_documents_cannot_hide_in_dossier():
    invoice = Invoice(invoice_number=cf("000009"))
    invoice.invoice_number.source_document_id = "WRONG"
    with pytest.raises(ValidationError):
        InvoiceEvidence(meta=DocumentMeta(document_id="AN-1"), invoice=invoice)
    an = ArrivalNotice(meta=DocumentMeta(document_id="AN-1"), mode="AIR")
    with pytest.raises(ValidationError):
        DossierInput(mode="AIR", scope="S", arrival_notices=[an, an])
    with pytest.raises(ValidationError):
        DossierInput(mode="AIR", scope="S", require_actual_arrival="false")


def test_exception_is_evidence_record_not_authorization_or_source_override():
    value = AcceptedException(exception_id="E-1", finding_key="F-1", field_ids=["gross_weight"],
                              document_ids=["AN-1", "AWB-1"], differing_values={"AN": "113", "AWB": "108"},
                              reason="Specific evidenced discrepancy", evidence=["record-1"], accepted_by="operator",
                              accepted_at=datetime.now(timezone.utc), input_hash="a" * 64)
    assert value.authority_confirmed is False
    with pytest.raises(ValidationError):
        AcceptedException.model_validate(value.model_dump() | {"accepted_at": datetime(2026, 12, 3)})
    with pytest.raises(ValidationError):
        AcceptedException.model_validate(value.model_dump() | {"input_hash": "unbound"})


def test_combined_an_weight_labels_are_never_silently_extracted():
    result = extract_arrival_notice(pdf("ARRIVAL NOTICE\nAWB NO: 000009\nGROSS WEIGHT / CHARGEABLE WEIGHT: 113 / 120"), mode="AIR")
    assert result.status == ExtractionStatus.NEEDS_REVIEW
    assert result.arrival_notice.gross_weight is None and result.arrival_notice.chargeable_weight is None
    assert any(issue.code == "AMBIGUOUS_ARRIVAL_VALUE" for issue in result.issues)


def test_weight_unit_cannot_be_borrowed_from_an_unrelated_worksheet(tmp_path):
    book = Workbook()
    book.active.title = "Packing"
    book.active.append(["TOTAL GROSS WEIGHT", "113"])
    book.create_sheet("Other shipment").append(["WEIGHT UNIT", "KG"])
    path = tmp_path / "unrelated-unit.xlsx"
    book.save(path)
    parsed = XlsxParser().parse("PL", path)
    gross = CanonicalField[Decimal](origin=ValueOrigin.EXTRACTED, normalized_value=Decimal("113"),
        raw_value="113", source_document_id="PL", sheet="Packing", cell="B1")
    assert read_weight_unit(parsed, gross) is None


def test_native_an_with_awb_reference_keeps_an_identity_and_distinct_weight_kinds():
    result = extract_arrival_notice(pdf("ARRIVAL NOTICE\nAWB NO: 000009\nACTUAL PIECES: 0\nGROSS WEIGHT: 113.00\nCHARGEABLE WEIGHT: 120.00\nWEIGHT UNIT: KG\nETA: 2026-12-04"), mode="AIR")
    an = result.arrival_notice
    assert result.status == ExtractionStatus.EXTRACTED
    assert an.bill_number.normalized_value == "000009"
    assert an.actual_pieces.normalized_value == Decimal("0")
    assert an.gross_weight.normalized_value == Decimal("113.00")
    assert an.chargeable_weight.normalized_value == Decimal("120.00")
    assert an.weight_unit.normalized_value == "KG"
    assert an.actual_arrival is None
    assert an.gross_weight.source_document_id == "AN-1" and an.gross_weight.page == 1
    assert an.gross_weight.confidence is an.gross_weight.bounding_box is None
    assert an.meta.active_confirmed is False


def test_chargeable_only_an_cannot_supply_gross_and_eta_cannot_supply_actual_arrival():
    result = extract_arrival_notice(pdf("ARRIVAL NOTICE\nAWB NO: 000009\nCHARGEABLE WEIGHT: 120.00\nETA: 2026-12-04"), mode="AIR")
    assert result.arrival_notice.gross_weight is None
    assert result.arrival_notice.actual_arrival is None
    assert result.arrival_notice.chargeable_weight.normalized_value == Decimal("120.00")


@pytest.mark.parametrize("title", ["GIẤY THÔNG BÁO HÀNG ĐẾN", "  Giấy  thông báo hàng đến："])
def test_full_vietnamese_arrival_title_preserves_bill_reference(title):
    result = extract_arrival_notice(pdf(
        f"{title}\nARRIVAL NOTICE NO: AN0001\nB/L NO: 000009\nGROSS WEIGHT: 113.00"
    ), mode="SEA")
    assert result.status == ExtractionStatus.EXTRACTED
    assert result.arrival_notice.bill_number.normalized_value == "000009"
    assert result.arrival_notice.bill_number.page == 1


@pytest.mark.parametrize("mode", ["SEA", "AIR"])
@pytest.mark.parametrize("cue", ["BIỂN SỐ XE车牌: QA-1234", "MODE OF TRANSPORT: ROAD"])
def test_vietnamese_arrival_with_road_evidence_does_not_supply_sea_or_air_actuals(mode, cue):
    result = extract_arrival_notice(pdf(f"GIẤY THÔNG BÁO HÀNG ĐẾN\n{cue}\nGROSS WEIGHT: 113.00"), mode=mode)
    assert result.status == ExtractionStatus.NEEDS_REVIEW
    assert result.arrival_notice.gross_weight is None
    assert result.issues[0].code == "ARRIVAL_KIND_NOT_ESTABLISHED"


@pytest.mark.parametrize("title", ["AIR WAYBILL", "SEA WAYBILL", "CARGO MANIFEST", "NOTES: ARRIVAL NOTICE", "ARRIVAL NOTICE\nCOMMERCIAL INVOICE"])
def test_wrong_ambiguous_or_embedded_an_titles_do_not_authorize_extraction(title):
    result = extract_arrival_notice(pdf(title + "\nAWB NO: 000009\nGROSS WEIGHT: 113.00"), mode="AIR")
    assert result.status == ExtractionStatus.NEEDS_REVIEW
    assert result.arrival_notice.gross_weight is None
    assert result.arrival_notice.meta.requires_review


def test_conflicts_stay_sticky_even_with_three_observations():
    result = extract_arrival_notice(pdf("ARRIVAL NOTICE\nGROSS WEIGHT: 113.00\nGROSS WEIGHT: 108.00\nGROSS WEIGHT: 113.00"), mode="AIR")
    assert result.status == ExtractionStatus.NEEDS_REVIEW
    assert result.arrival_notice.gross_weight is None
    assert len(result.candidates) == 3


def test_unsafe_pdf_abstains_without_invoking_vision():
    value = pdf("ARRIVAL NOTICE\nGROSS WEIGHT: 113.00")
    value.needs_ocr = True
    result = extract_arrival_notice(value, mode="AIR")
    assert result.status == ExtractionStatus.NEEDS_REVIEW
    assert result.arrival_notice.gross_weight is None


def test_real_xlsx_shifted_cells_provenance_source_hash_and_formula_safety(tmp_path):
    path = tmp_path / "synthetic-arrival.xlsx"
    book = Workbook()
    sheet = book.active
    sheet.title = "Synthetic AN"
    sheet["C4"] = "ARRIVAL NOTICE"
    sheet["C7"] = "AWB NO"
    sheet["D7"] = "000009"
    sheet["C8"] = "GROSS WEIGHT"
    sheet["D8"] = "113.0000"
    sheet["C9"] = "WEIGHT UNIT"
    sheet["D9"] = "KG"
    sheet["C10"] = "ACTUAL PIECES"
    sheet["D10"] = "=1+1"
    book.save(path)
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    result = extract_arrival_notice(XlsxParser().parse("AN-1", path), mode="AIR")
    assert result.arrival_notice.gross_weight.normalized_value.as_tuple() == Decimal("113.0000").as_tuple()
    assert result.arrival_notice.gross_weight.sheet == "Synthetic AN"
    assert result.arrival_notice.gross_weight.cell == "D8"
    assert result.arrival_notice.actual_pieces is None
    assert result.status == ExtractionStatus.NEEDS_REVIEW
    assert any(c.raw_value == "=1+1" for c in result.candidates)
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before


def test_grouped_hidden_columns_cannot_supply_trusted_arrival_values(tmp_path):
    path = tmp_path / "synthetic-hidden-arrival.xlsx"
    book = Workbook()
    sheet = book.active
    sheet["A1"] = "ARRIVAL NOTICE"
    sheet["A3"] = "GROSS WEIGHT"
    sheet["B3"] = "113.00"
    sheet.column_dimensions.group("B", "D", hidden=True)
    book.save(path)
    result = extract_arrival_notice(XlsxParser().parse("AN-1", path), mode="AIR")
    assert result.arrival_notice.gross_weight is None
    assert result.status == ExtractionStatus.NEEDS_REVIEW


def test_native_xlsx_decimal_numeric_cells_use_existing_finite_number_policy(tmp_path):
    path = tmp_path / "synthetic-native-number.xlsx"
    book = Workbook()
    sheet = book.active
    sheet["A1"] = "ARRIVAL NOTICE"
    sheet["A3"] = "GROSS WEIGHT"
    sheet["B3"] = 113.25
    book.save(path)
    result = extract_arrival_notice(XlsxParser().parse("AN-1", path), mode="AIR")
    assert result.arrival_notice.gross_weight.normalized_value == Decimal("113.25")
    assert result.arrival_notice.gross_weight.raw_value == "113.25"


def test_transport_weight_unit_is_additive_evidence_not_canonical_mutation():
    value = TransportEvidence(meta=DocumentMeta(document_id="AN-1"), transport_document=TransportDocument(), weight_unit=cf("KG"))
    assert value.weight_unit.normalized_value == "KG"
    assert "weight_unit" not in TransportDocument.model_fields


@pytest.mark.parametrize("reviewed_by", ["", " ", " operator", "operator "])
def test_manual_source_review_actor_must_be_explicit_trimmed_identity(reviewed_by):
    with pytest.raises(ValidationError):
        DocumentMeta(document_id="AN-1", reviewed_by=reviewed_by)


def test_manual_source_review_actor_remains_distinct_from_unverified_active_claim():
    meta = DocumentMeta(document_id="AN-1", reviewed_by="local-reviewer")
    assert meta.reviewed_by == "local-reviewer"
    assert meta.active_confirmed is False and meta.active_evidence is None


@pytest.mark.parametrize("value", [0, True, 1234567890, "01/02/2026"])
def test_structured_dates_do_not_silently_convert_numeric_epochs_or_ambiguous_text(value):
    with pytest.raises(ValidationError):
        DeclarationDraft(actor="operator", eta={"origin": "MANUAL", "raw_value": str(value), "normalized_value": value})


def test_excluded_documents_require_reasons_and_cannot_overlap_included_source():
    an = ArrivalNotice(meta=DocumentMeta(document_id="AN-1"), mode="AIR")
    with pytest.raises(ValidationError):
        DossierInput(mode="AIR", scope="S", arrival_notices=[an], excluded_documents={"AN-1": "Old revision"})
    with pytest.raises(ValidationError):
        DossierInput(mode="AIR", scope="S", excluded_documents={"OLD-AN": " "})
    value = DossierInput(mode="AIR", scope="S", excluded_documents={"OLD-AN": "Superseded with evidenced active revision"})
    assert value.excluded_documents["OLD-AN"].startswith("Superseded")


def test_context_catalogs_are_explicit_user_evidence_and_default_to_missing():
    empty = DossierInput(mode="SEA", scope="S")
    assert empty.declaration_type_catalog == empty.customs_office_catalog == {}
    assert empty.context_catalog_version is empty.context_catalog_evidence is None
    explicit = DossierInput(mode="SEA", scope="S", declaration_type_catalog={"SYNTHETIC-IMPORT": "Synthetic import context"},
                            customs_office_catalog={"SYNTHETIC-OFFICE": "Synthetic test office"},
                            context_catalog_version="synthetic-v1", context_catalog_evidence="Synthetic fixture, not official catalog",
                            context_catalog_reviewed_by="test-operator")
    assert explicit.context_catalog_version == "synthetic-v1"
    assert explicit.context_catalog_reviewed_by == "test-operator"
    with pytest.raises(ValidationError):
        DossierInput(mode="SEA", scope="S", declaration_type_catalog={" ": " "})
    with pytest.raises(ValidationError):
        DossierInput(mode="SEA", scope="S", context_catalog_evidence=" ")


def test_an_notify_role_specific_name_address_and_tax_preserve_source():
    result = extract_arrival_notice(pdf("ARRIVAL NOTICE\nNOTIFY PARTY: Synthetic Notify\nNOTIFY PARTY ADDRESS: Synthetic Address\nNOTIFY PARTY TAX ID: 000123\nAWB NO: 000009"), mode="AIR")
    assert result.status == ExtractionStatus.EXTRACTED
    party = result.arrival_notice.notify_party
    assert party.name.normalized_value == "Synthetic Notify"
    assert party.address.normalized_value == "Synthetic Address"
    assert party.tax_id.normalized_value == "000123"
    assert party.tax_id.source_document_id == "AN-1" and party.tax_id.page == 1


def test_an_notify_same_as_consignee_does_not_copy_a_role_identity():
    result = extract_arrival_notice(pdf("ARRIVAL NOTICE\nNOTIFY PARTY: SAME AS CONSIGNEE\nAWB NO: 000009"), mode="AIR")
    assert result.status == ExtractionStatus.NEEDS_REVIEW
    assert result.arrival_notice.notify_party is None
    assert any(c.raw_value == "SAME AS CONSIGNEE" for c in result.candidates)
