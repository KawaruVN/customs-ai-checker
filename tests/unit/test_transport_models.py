from datetime import date, datetime, time, timezone
from decimal import Decimal
from typing import get_args

import pytest
from pydantic import ValidationError

from customs_ai.domain.enums import ValueOrigin
from customs_ai.domain.schema import (
    CanonicalField, CanonicalShipment, Invoice, PackingList, Party, TransportDocument,
)
from customs_ai.extraction.enums import ExtractionStatus
from customs_ai.extraction.mapper import parse_date, parse_decimal
from customs_ai.extraction.models import ExtractionCandidate, ExtractionIssue
from customs_ai.extraction.transport_models import TransportExtractionResult


def field(value, raw="Synthetic raw", **provenance):
    return CanonicalField(
        normalized_value=value, raw_value=raw, origin=ValueOrigin.EXTRACTED,
        source_document_id="DOC-TRANSPORT", **provenance,
    )


def transport():
    return TransportDocument(
        document_number=field("000045Ab", " 000045Ab ", page=2),
        shipper=Party(
            name=field("Synthetic Shipper", "Synthetic Shipper", page=1),
            tax_id=field("000101", "000101", page=1),
            address=field("Shipper Address", "Shipper Address", page=1),
        ),
        consignee=Party(
            name=field("Synthetic Consignee", "Synthetic Consignee", page=1),
            tax_id=field("000202", "000202", page=1),
            address=field("Consignee Address", "Consignee Address", page=1),
        ),
        notify_party=Party(
            name=field("Synthetic Notify", "Synthetic Notify", page=1),
            tax_id=field("000303", "000303", page=1),
            address=field("Notify Address", "Notify Address", page=1),
        ),
        vessel=field("Synthetic Vessel", page=2),
        voyage=field("000007E", page=2),
        port_of_loading=field("SOURCE Loading Place", page=2),
        port_of_discharge=field("SOURCE Discharge Place", page=2),
        place_of_receipt=field("SOURCE Receipt Place", page=2),
        place_of_delivery=field("SOURCE Delivery Place", page=2),
        etd=field(date(2026, 10, 29), "2026/10/29", page=2),
        eta=field(date(2026, 11, 1), "2026-11-01", page=2),
        package_count=field(Decimal("0.00"), "0.00", sheet="Transport", cell="C3"),
        package_type=field("CTNS", "CTNS", sheet="Transport", cell="D3"),
        gross_weight=field(Decimal("12345678901234567890.1200"), "12345678901234567890.1200", page=3),
        volume=field(Decimal("0.2000"), "0.2000", page=3),
        container_numbers=[field("AbCU0000001", "AbCU0000001", sheet="Transport", cell="A8")],
        seal_numbers=[
            field("000007a", "000007a", sheet="Transport", cell="C8"),
            field("000008b", "000008b", sheet="Transport", cell="C9"),
        ],
        freight_term=field("Freight Collect", "Freight Collect", page=3),
    )


def result(**changes):
    return TransportExtractionResult(
        **({"transport_document": transport(), "status": ExtractionStatus.EXTRACTED} | changes)
    )


@pytest.mark.parametrize("name,kind", [
    ("etd", date), ("eta", date), ("package_count", Decimal),
    ("gross_weight", Decimal), ("volume", Decimal), ("package_type", str),
    ("document_number", str), ("vessel", str), ("voyage", str), ("flight", str),
])
def test_contract_retains_authoritative_canonical_annotations(name, kind):
    annotation = TransportDocument.model_fields[name].annotation
    assert CanonicalField[kind] in get_args(annotation)
    assert TransportExtractionResult.model_fields["transport_document"].annotation is TransportDocument
    assert TransportExtractionResult.model_fields["status"].annotation is ExtractionStatus


def test_canonical_json_roundtrip_preserves_dates_precision_roles_raw_and_locations():
    original = result()
    restored = TransportExtractionResult.model_validate_json(original.model_dump_json())
    assert restored == original
    doc = restored.transport_document
    assert type(doc) is TransportDocument
    assert type(doc.etd.normalized_value) is date
    assert type(doc.eta.normalized_value) is date
    assert doc.etd.normalized_value == date(2026, 10, 29)
    assert doc.package_count.normalized_value.as_tuple() == Decimal("0.00").as_tuple()
    assert doc.gross_weight.normalized_value.as_tuple() == Decimal("12345678901234567890.1200").as_tuple()
    assert doc.volume.normalized_value.as_tuple() == Decimal("0.2000").as_tuple()
    assert doc.package_type.normalized_value == "CTNS"
    assert doc.document_number.normalized_value == "000045Ab"
    assert doc.document_number.raw_value == " 000045Ab "
    assert doc.document_number.page == 2
    assert doc.package_count.sheet == "Transport" and doc.package_count.cell == "C3"
    assert doc.shipper.tax_id.normalized_value == "000101"
    assert doc.consignee.tax_id.normalized_value == "000202"
    assert doc.notify_party.tax_id.normalized_value == "000303"
    assert doc.shipper.name != doc.consignee.name != doc.notify_party.name
    assert doc.flight is None


def test_reference_lists_remain_independent_unpaired_strings_with_own_provenance():
    doc = result().transport_document
    assert len(doc.container_numbers) == 1
    assert len(doc.seal_numbers) == 2
    assert doc.container_numbers[0].normalized_value == "AbCU0000001"
    assert [v.normalized_value for v in doc.seal_numbers] == ["000007a", "000008b"]
    assert doc.container_numbers[0].cell == "A8"
    assert doc.seal_numbers[0].cell == "C8"
    assert doc.seal_numbers[1].cell == "C9"
    assert not hasattr(doc, "container_seal_pairs")


def test_missing_optional_values_confidence_and_geometry_are_not_fabricated():
    source = TransportDocument(document_number=field("000009", "000009", page=4))
    value = result(transport_document=source)
    doc = value.transport_document
    assert doc.document_number.confidence is None
    assert doc.document_number.bounding_box is None
    assert doc.document_number.extraction_method is None
    assert doc.shipper is doc.consignee is doc.notify_party is None
    assert doc.etd is doc.eta is doc.package_count is doc.package_type is None
    assert doc.container_numbers == doc.seal_numbers == []
    assert set(TransportExtractionResult.model_fields) == {"transport_document", "status", "issues", "candidates"}


@pytest.mark.parametrize("status", [ExtractionStatus.NEEDS_REVIEW, ExtractionStatus.FAILED])
def test_empty_and_uncertain_results_preserve_explicit_non_success_status(status):
    value = result(transport_document=TransportDocument(), status=status)
    assert value.status is status
    assert value.transport_document.document_number is None
    assert value.transport_document.container_numbers == []
    assert value.issues == value.candidates == []
    unresolved = result(
        transport_document=TransportDocument(gross_weight=field(None, "uncertain")),
        status=status,
    )
    assert unresolved.transport_document.gross_weight.normalized_value is None
    assert unresolved.transport_document.gross_weight.raw_value == "uncertain"


@pytest.mark.parametrize("doc", [
    TransportDocument(),
    TransportDocument(shipper=Party()),
    TransportDocument(gross_weight=field(None, "uncertain")),
    TransportDocument(container_numbers=[field(None, "uncertain")]),
    TransportDocument(document_number=field("000001"), eta=field(None, "uncertain")),
])
def test_extracted_rejects_empty_or_present_but_unresolved_values(doc):
    with pytest.raises(ValidationError):
        result(transport_document=doc)


def test_review_required_issues_cannot_be_hidden_by_success_status():
    issue = ExtractionIssue(code="CONFLICT", message="Synthetic conflict", is_review_required=True)
    with pytest.raises(ValidationError, match="review-required"):
        result(issues=[issue])
    value = result(status=ExtractionStatus.NEEDS_REVIEW, issues=[issue])
    assert value.issues[0] == issue and value.issues[0].is_review_required
    informational = ExtractionIssue(code="INFO", message="Synthetic information")
    assert result(issues=[informational]).issues[0] == informational


def test_success_does_not_require_completeness_or_claim_business_pass():
    value = result(transport_document=TransportDocument(document_number=field("000001")))
    assert value.status is ExtractionStatus.EXTRACTED
    assert value.transport_document.gross_weight is None
    assert not hasattr(value, "shipment_pass") and not hasattr(value, "required_source")
    with pytest.raises(ValidationError):
        result(status="PASS")


@pytest.mark.parametrize("extra", ["invoice", "items", "arrival_notice", "actual_arrival", "shipment_pass", "required_source"])
def test_unapproved_result_and_business_fields_are_rejected(extra):
    with pytest.raises(ValidationError):
        result(**{extra: "not-authorized"})


@pytest.mark.parametrize("change", [
    {"arrival_notice_number": "AN-001"},
    {"shipper": {"seller": "not-a-transport-role"}},
    {"package_type": field(Decimal("1"))},
    {"document_number": field(12)},
    {"gross_weight": field("not-a-decimal")},
    {"eta": field("2026-02-30")},
    {"container_numbers": field("000001")},
    {"seal_numbers": [field(12)]},
])
def test_canonical_unknown_fields_wrong_types_and_list_shapes_fail_closed(change):
    data = transport().model_dump(mode="python") | change
    with pytest.raises(ValidationError):
        result(transport_document=data)


@pytest.mark.parametrize("missing", ["raw_value", "source_document_id"])
def test_extracted_fields_require_original_source_grounding(missing):
    data = transport().model_dump(mode="python")
    data["document_number"][missing] = None
    with pytest.raises(ValidationError):
        result(transport_document=data)


def test_outer_result_is_frozen_but_nested_contracts_are_explicitly_shallow():
    value = result()
    for name, replacement in [
        ("status", ExtractionStatus.FAILED), ("transport_document", TransportDocument()),
        ("issues", []), ("candidates", []),
    ]:
        with pytest.raises(ValidationError, match="frozen_instance"):
            setattr(value, name, replacement)
    value.issues.append(ExtractionIssue(code="REVIEW", message="Synthetic", is_review_required=True))
    with pytest.raises(ValidationError):
        TransportExtractionResult.model_validate(value)


def test_mutable_defaults_and_canonical_lists_are_isolated_between_results():
    first = result(transport_document=TransportDocument(), status=ExtractionStatus.NEEDS_REVIEW)
    second = result(transport_document=TransportDocument(), status=ExtractionStatus.NEEDS_REVIEW)
    first.issues.append(ExtractionIssue(code="INFO", message="Synthetic"))
    first.candidates.append(ExtractionCandidate(field_path="gross_weight", raw_value="=1+1"))
    first.transport_document.container_numbers.append(field("000007"))
    first.transport_document.seal_numbers.append(field("000008"))
    assert second.issues == second.candidates == []
    assert second.transport_document.container_numbers == second.transport_document.seal_numbers == []


def test_constructor_detaches_caller_canonical_and_primitive_snapshots():
    doc = transport()
    issue = ExtractionIssue(code="INFO", message="Synthetic")
    candidate = ExtractionCandidate(
        field_path="gross_weight", raw_value="113.00", typed_value=Decimal("113.00"),
        source_document_id="DOC-TRANSPORT", page=3,
    )
    issues, candidates = [issue], [candidate]
    value = result(transport_document=doc, issues=issues, candidates=candidates)
    doc.document_number.normalized_value = "CHANGED"
    doc.seal_numbers.clear()
    issue.code = "CHANGED"
    candidate.raw_value = "CHANGED"
    issues.clear()
    candidates.clear()
    assert value.transport_document.document_number.normalized_value == "000045Ab"
    assert len(value.transport_document.seal_numbers) == 2
    assert value.issues[0].code == "INFO"
    assert value.candidates[0].raw_value == "113.00"


@pytest.mark.parametrize("value", [
    Decimal("113.0000"), date(2026, 10, 30), datetime(2026, 10, 30, 12, tzinfo=timezone.utc),
    time(12, 30), True, 7, 1.25, "000007", None,
])
def test_python_candidate_roundtrip_preserves_primitive_type_value_and_provenance(value):
    candidate = ExtractionCandidate(
        field_path="gross_weight", raw_value="Synthetic candidate", typed_value=value,
        source_document_id="DOC-TRANSPORT", page=3, sheet="Transport", cell="G9",
        bounding_box=(1.0, 2.0, 3.0, 4.0), confidence=0.8, extraction_method="synthetic",
    )
    original = result(status=ExtractionStatus.NEEDS_REVIEW, candidates=[candidate])
    restored = TransportExtractionResult.model_validate(original.model_dump(mode="python"))
    observed = restored.candidates[0]
    assert type(observed) is ExtractionCandidate
    assert type(observed.typed_value) is type(value)
    assert observed.typed_value == value
    if isinstance(value, Decimal):
        assert observed.typed_value.as_tuple() == value.as_tuple()
    assert observed.model_dump() == candidate.model_dump()
    assert observed is not candidate


@pytest.mark.parametrize("mutate", [
    lambda doc: setattr(doc.gross_weight, "normalized_value", "bad"),
    lambda doc: setattr(doc.document_number, "source_document_id", None),
    lambda doc: setattr(doc.shipper.tax_id, "normalized_value", 12),
    lambda doc: doc.container_numbers.append("bad"),
])
def test_mutated_canonical_instances_cannot_bypass_nested_revalidation(mutate):
    doc = transport()
    mutate(doc)
    with pytest.raises(ValidationError):
        result(transport_document=doc)
    value = result()
    mutate(value.transport_document)
    with pytest.raises(ValidationError):
        TransportExtractionResult.model_validate(value)


def test_mutated_primitive_instances_and_unsafe_constructed_results_are_revalidated():
    candidate = ExtractionCandidate(field_path="document_number", raw_value="000007")
    candidate.page = 0
    with pytest.raises(ValidationError):
        result(candidates=[candidate])
    issue = ExtractionIssue(code="INFO", message="Synthetic")
    issue.code = None
    with pytest.raises(ValidationError):
        result(issues=[issue])
    forged = TransportExtractionResult.model_construct(
        transport_document=TransportDocument(), status=ExtractionStatus.EXTRACTED,
    )
    with pytest.raises(ValidationError):
        TransportExtractionResult.model_validate(forged)


@pytest.mark.parametrize("name", ["issues", "candidates"])
@pytest.mark.parametrize("bad", [None, (), {}, "not-a-list"])
def test_result_primitive_collections_reject_non_list_shapes(name, bad):
    with pytest.raises(ValidationError):
        result(**{name: bad})


def test_status_and_transport_payload_are_required_and_primitives_not_redefined():
    with pytest.raises(ValidationError):
        TransportExtractionResult(transport_document=TransportDocument())
    with pytest.raises(ValidationError):
        TransportExtractionResult(status=ExtractionStatus.NEEDS_REVIEW)
    assert TransportExtractionResult.model_fields["issues"].annotation == list[ExtractionIssue]
    assert TransportExtractionResult.model_fields["candidates"].annotation == list[ExtractionCandidate]
    assert set(ExtractionStatus) == {
        ExtractionStatus.EXTRACTED, ExtractionStatus.NEEDS_REVIEW, ExtractionStatus.FAILED,
    }


def test_compatibility_keeps_existing_canonical_and_lexical_types_unchanged():
    aggregate = CanonicalShipment(
        invoices=[Invoice(invoice_number=field("000001"))],
        packing_lists=[PackingList(packing_list_number=field("000002"))],
        transport_documents=[result().transport_document],
    )
    restored = CanonicalShipment.model_validate_json(aggregate.model_dump_json())
    assert restored.schema_version == "0.1"
    assert restored.invoices[0].invoice_number.normalized_value == "000001"
    assert restored.packing_lists[0].packing_list_number.normalized_value == "000002"
    assert restored.transport_documents[0].document_number.normalized_value == "000045Ab"
    assert parse_decimal("0.00").as_tuple() == Decimal("0.00").as_tuple()
    assert parse_decimal("1,200") is None
    assert parse_date("2026/10/30") == date(2026, 10, 30)
    assert parse_date("01/02/2026") is None
