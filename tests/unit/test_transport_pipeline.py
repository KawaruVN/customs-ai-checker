from datetime import date
from decimal import Decimal
import json

import pytest

from customs_ai.classification.enums import DocumentType
from customs_ai.extraction.enums import ExtractionStatus
from customs_ai.extraction.transport_config import load_transport_extraction_config
from customs_ai.extraction.transport_headers import DeterministicTransportHeaderExtractor
from customs_ai.extraction.transport_references import DeterministicTransportReferenceExtractor, iso6346_valid
from customs_ai.extraction.transport_safety import exact_transport_kind
from customs_ai.parsers.models import ParsedCell, ParsedPdfDocument, ParsedPdfPage, ParsedSheet, ParsedWorkbook
from customs_ai.repositories.extraction_models import deserialize_result, serialize_result


def pdf(text, **changes):
    return ParsedPdfDocument(**(dict(document_id="TRANSPORT-UNIT", page_count=1, has_text_layer=True,
        needs_ocr=False, pages=[ParsedPdfPage(page=1, text=text)]) | changes))


def book(rows, **sheet_changes):
    cells = [ParsedCell(coordinate=f"{chr(65+c)}{r+1}", row=r+1, column=c+1,
                        raw_value=value, data_type="f" if str(value).startswith("=") else "s",
                        is_formula=str(value).startswith("="))
             for r, row in enumerate(rows) for c, value in enumerate(row) if value is not None]
    return ParsedWorkbook(document_id="TRANSPORT-UNIT", file_type="xlsx", parser_used="openpyxl",
        workbook_name="synthetic.xlsx", sheet_count=1,
        sheets=[ParsedSheet(**(dict(name="Transport", index=0, state="visible", cells=cells) | sheet_changes))])


def test_all_24_header_paths_and_raw_provenance():
    cfg = load_transport_extraction_config()
    values = {path: "001-Source" for path in cfg.headers}
    values.update(etd="2026-12-03", eta="2026/12/04", package_count="0.00", gross_weight="113.00", volume="12.50")
    text = "BILL OF LADING\n" + "\n".join(f"{cfg.headers[p][0]}: {v}" for p, v in values.items())
    result = DeterministicTransportHeaderExtractor().extract(pdf(text))
    assert result.status == ExtractionStatus.EXTRACTED
    assert len(result.candidates) == 24
    for path in cfg.headers:
        value = result.transport_document
        for part in path.split("."):
            value = getattr(value, part)
        assert value is not None, path
        assert value.source_document_id == "TRANSPORT-UNIT" and value.page == 1
        assert value.confidence is None and value.bounding_box is None
    assert result.transport_document.package_count.normalized_value.as_tuple() == Decimal("0.00").as_tuple()
    assert result.transport_document.etd.normalized_value == date(2026, 12, 3)


@pytest.mark.parametrize("label,path", [
    ("SHIPPER ADDRESS", "shipper.address"), ("CONSIGNEE TAX ID", "consignee.tax_id"),
    ("NOTIFY PARTY ADDRESS", "notify_party.address"), ("发货人税号", "shipper.tax_id"),
    ("收貨人地址", "consignee.address"), ("MÃ SỐ THUẾ BÊN ĐƯỢC THÔNG BÁO", "notify_party.tax_id"),
])
def test_specific_role_labels_do_not_contaminate_names(label, path):
    result = DeterministicTransportHeaderExtractor().extract(pdf(f"BILL OF LADING\n{label}: 000123"))
    role, field = path.split(".")
    party = getattr(result.transport_document, role)
    assert getattr(party, field).normalized_value == "000123"
    assert party.name is None


@pytest.mark.parametrize("text", ["DELIVERY DATE: 2026-12-03", "A SHIPPER NAME: Fake", "DESCRIPTION OF GOODS: SHIPPER: Fake", "NET WEIGHT: 113.00", "CHARGEABLE WEIGHT: 113.00"])
def test_nonlabels_and_wrong_weight_date_kinds_are_opaque(text):
    result = DeterministicTransportHeaderExtractor().extract(pdf("BILL OF LADING\n" + text))
    assert result.transport_document.shipper is None
    assert result.transport_document.etd is result.transport_document.eta is result.transport_document.gross_weight is None


def test_three_way_conflict_remains_sticky_without_majority_voting():
    result = DeterministicTransportHeaderExtractor().extract(pdf("BILL OF LADING\nGROSS WEIGHT: 108.00\nGROSS WEIGHT: 113.00\nGROSS WEIGHT: 113.00"))
    assert result.status == ExtractionStatus.NEEDS_REVIEW
    assert result.transport_document.gross_weight is None
    assert len(result.candidates) == 3


@pytest.mark.parametrize("raw", ["1,200", "=2*3", "NaN", "True"])
def test_ambiguous_and_formula_numbers_abstain(raw):
    result = DeterministicTransportHeaderExtractor().extract(pdf(f"BILL OF LADING\nGROSS WEIGHT: {raw}"))
    assert result.status == ExtractionStatus.NEEDS_REVIEW
    assert result.transport_document.gross_weight is None


def test_multiline_address_stops_at_specific_label_and_cargo_boundary():
    result = DeterministicTransportHeaderExtractor().extract(pdf("BILL OF LADING\nSHIPPER ADDRESS: 10 Source Road\nDistrict 2\nCONSIGNEE: Distinct Buyer\nDESCRIPTION OF GOODS: Pumps"))
    assert result.transport_document.shipper.address.raw_value == "10 Source Road\nDistrict 2"
    assert result.transport_document.consignee.name.normalized_value == "Distinct Buyer"


@pytest.mark.parametrize("metadata", [dict(hidden_columns=["B"]), dict(hidden_rows=[2]), dict(state="hidden")])
def test_hidden_cells_never_supply_trusted_values(metadata):
    result = DeterministicTransportHeaderExtractor().extract(book([["BILL OF LADING"], ["GROSS WEIGHT", "113.00"]], **metadata))
    assert result.transport_document.gross_weight is None
    assert result.status == ExtractionStatus.NEEDS_REVIEW


def test_formula_excel_value_keeps_expression_without_execution():
    result = DeterministicTransportHeaderExtractor().extract(book([["BILL OF LADING"], ["GROSS WEIGHT", "=100+13"]]))
    assert result.transport_document.gross_weight is None
    assert any(c.raw_value == "=100+13" for c in result.candidates)


@pytest.mark.parametrize("title", ["ARRIVAL NOTICE", "SEA WAYBILL", "SHIPPING MANIFEST", "AIR CARGO MANIFEST", "COMMERCIAL INVOICE", "UNKNOWN"])
def test_awb_reference_does_not_authorize_unsupported_kind(title):
    assert exact_transport_kind(pdf(f"{title}\nAIR WAYBILL NO: 001-12345678\nSHIPPER: Synthetic")) is None


@pytest.mark.parametrize("title,kind", [("BILL OF LADING", DocumentType.BILL_OF_LADING), ("AIR WAYBILL", DocumentType.AIR_WAYBILL)])
def test_established_transport_kind_allows_internal_manifest_layout(title, kind):
    assert exact_transport_kind(pdf(f"{title}\nCARGO MANIFEST\nCONTAINER NO: CSQU3054383")) == kind


def test_hidden_or_formula_kind_clues_do_not_authorize():
    assert exact_transport_kind(book([["AIR WAYBILL"], ["AWB NO", "001"]], hidden_rows=[1])) is None
    assert exact_transport_kind(book([['="AIR WAYBILL"'], ["AWB NO", "001"]])) is None


def test_independent_reference_lists_preserve_tokens_coordinates_and_checksum():
    result = DeterministicTransportReferenceExtractor().extract(pdf("BILL OF LADING\nCONTAINER NO: CSQU 305438 3\nSEAL NO: 00001a, 00002b"))
    assert iso6346_valid("CSQU3054383")
    assert result.transport_document.container_numbers[0].normalized_value == "CSQU3054383"
    assert result.transport_document.container_numbers[0].raw_value == "CSQU 305438 3"
    assert [s.normalized_value for s in result.transport_document.seal_numbers] == ["00001a", "00002b"]
    assert len(result.transport_document.container_numbers) != len(result.transport_document.seal_numbers)


def test_invalid_container_digit_remains_reviewable_without_invented_id():
    result = DeterministicTransportReferenceExtractor().extract(pdf("BILL OF LADING\nCONTAINER NO: CSQU3054384"))
    assert result.status == ExtractionStatus.NEEDS_REVIEW
    assert result.transport_document.container_numbers == []
    assert any(i.code == "INVALID_CONTAINER_CHECK_DIGIT" for i in result.issues)


def test_vertical_excel_reference_table_and_deduplication():
    result = DeterministicTransportReferenceExtractor().extract(book([
        ["BILL OF LADING"], ["CONTAINER NO", "SEAL NO"], ["CSQU3054383", "000001"], ["CSQU3054383", "000002"]]))
    assert [c.normalized_value for c in result.transport_document.container_numbers] == ["CSQU3054383"]
    assert [c.normalized_value for c in result.transport_document.seal_numbers] == ["000001", "000002"]
    assert result.transport_document.seal_numbers[1].cell == "B4"


def test_native_and_unsafe_pdf_pages_preserve_page_semantics():
    source = pdf("", page_count=2, pages=[ParsedPdfPage(page=1, text="BILL OF LADING"), ParsedPdfPage(page=2, text="BILL OF LADING\nB/L NO: 000002")])
    result = DeterministicTransportHeaderExtractor().extract(source)
    assert result.transport_document.document_number.page == 2
    source.needs_ocr = True
    assert DeterministicTransportHeaderExtractor().extract(source).transport_document.document_number is None


def test_codec_v3_roundtrip_preserves_decimal_candidate_types_and_rejects_unknown_pair():
    result = DeterministicTransportHeaderExtractor().extract(pdf("BILL OF LADING\nB/L NO: 000001\nGROSS WEIGHT: 113.0000"))
    wire = serialize_result(result)
    envelope = json.loads(wire)
    assert (envelope["format_version"], envelope["result_type"]) == (3, "transport_document")
    restored = deserialize_result(wire)
    assert restored == result
    assert restored.transport_document.gross_weight.normalized_value.as_tuple() == Decimal("113.0000").as_tuple()
    envelope["format_version"] = 2
    with pytest.raises(ValueError):
        deserialize_result(json.dumps(envelope))


@pytest.mark.parametrize("title", ["NON-NEGOTIABLE SEA WAYBILL", "ARRIVAL ADVICE", "CARGO ARRIVAL NOTICE", "COPY ARRIVAL NOTICE"])
def test_unsupported_purpose_remains_blocked_even_with_embedded_full_awb_heading(title):
    assert exact_transport_kind(pdf(title + "\nAIR WAYBILL\nAWB NO: 00123456789")) is None


@pytest.mark.parametrize("title", [
    "GIẤY THÔNG BÁO HÀNG ĐẾN", "TRUCK WAYBILL NO: X", "VẬN ĐƠN ĐƯỜNG BỘ", "MODE OF TRANSPORT: ROAD",
])
def test_unsupported_purpose_vetoes_transport_regardless_of_heading_order(title):
    assert exact_transport_kind(pdf(f"{title}\nBILL OF LADING\nB/L NO: 000001")) is None
    assert exact_transport_kind(pdf(f"BILL OF LADING\n{title}\nB/L NO: 000001")) is None


def test_hidden_and_formula_titles_cannot_veto_a_visible_bill():
    document = book([["TRUCK WAYBILL"], ["BILL OF LADING"], ['="ARRIVAL NOTICE"']], hidden_rows=[1])
    assert exact_transport_kind(document) == DocumentType.BILL_OF_LADING


def test_same_as_consignee_is_unresolved_and_never_copied_as_identity():
    result = DeterministicTransportHeaderExtractor().extract(pdf("BILL OF LADING\nCONSIGNEE: Source Party\nNOTIFY PARTY: SAME AS CONSIGNEE"))
    assert result.transport_document.consignee.name.normalized_value == "Source Party"
    assert result.transport_document.notify_party is None
    assert any(i.code == "UNRESOLVED_PARTY_REFERENCE" for i in result.issues)


def test_unverified_visual_text_cannot_become_trusted_transport_data():
    from customs_ai.vision.enums import TextResolutionSource, VerificationLevel
    from customs_ai.vision.models import ResolvedPdfDocument, ResolvedPdfPage
    document = ResolvedPdfDocument(document_id="TRANSPORT-VISUAL", page_count=1,
        visual_pages=[1], requires_review=False, pages=[ResolvedPdfPage(page=1,
            text="BILL OF LADING\nB/L NO: 000001\nGROSS WEIGHT: 113.00",
            source=TextResolutionSource.OCR_LOCAL, verification_level=VerificationLevel.UNVERIFIED,
            confidence=0.99, requires_review=False)])
    result = DeterministicTransportHeaderExtractor().extract(document)
    assert result.status == ExtractionStatus.NEEDS_REVIEW
    assert result.transport_document.document_number is None
    assert result.transport_document.gross_weight is None


def test_partially_hidden_merged_reference_label_never_authorizes_vertical_values():
    result = DeterministicTransportReferenceExtractor().extract(book([
        ["BILL OF LADING"], ["CONTAINER NO", None], ["CSQU3054383", None]],
        merged_ranges=["A2:B2"], hidden_columns=["B"]))
    assert result.transport_document.container_numbers == []
    assert result.status == ExtractionStatus.NEEDS_REVIEW


@pytest.mark.parametrize("term", ["FREIGHT PREPAID", "Freight Collect", "CƯỚC TRẢ TRƯỚC", "运费到付", "運費預付"])
def test_explicit_freight_payment_phrase_is_source_value_without_inference(term):
    for document in [pdf("BILL OF LADING\n" + term), book([["BILL OF LADING"], [term]])]:
        result = DeterministicTransportHeaderExtractor().extract(document)
        assert result.transport_document.freight_term.normalized_value == term
        assert result.transport_document.freight_term.raw_value == term
