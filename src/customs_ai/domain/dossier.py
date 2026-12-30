"""Additive dossier contracts; existing canonical schema 0.1 is unchanged.

These contracts distinguish document identity, source scope, AN operational facts
and user-entered declaration drafts. Presence is not source eligibility or PASS.
"""

from datetime import date, datetime
from decimal import Decimal
import re
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator, model_validator

from customs_ai.domain.enums import ValueOrigin
from customs_ai.domain.schema import CanonicalField, CustomsDeclaration, Invoice, PackingList, Party, TransportDocument
from customs_ai.extraction.mapper import parse_date

Mode = Literal["SEA", "AIR"]
Hierarchy = Literal["MASTER", "HOUSE", "DIRECT", "UNKNOWN"]


def canonical_fields(value):
    if isinstance(value, CanonicalField):
        yield value
    elif isinstance(value, BaseModel):
        for _, child in value:
            yield from canonical_fields(child)
    elif isinstance(value, (list, tuple)):
        for child in value:
            yield from canonical_fields(child)
    elif isinstance(value, dict):
        for child in value.values():
            yield from canonical_fields(child)


class DossierModel(BaseModel):
    model_config = ConfigDict(extra="forbid", revalidate_instances="always", hide_input_in_errors=True)

    @model_validator(mode="before")
    @classmethod
    def detach_snapshot(cls, value):
        def plain(item):
            if isinstance(item, BaseModel):
                return plain(item.model_dump(mode="python", warnings="error"))
            if isinstance(item, dict):
                data = {key: plain(child) for key, child in item.items()}
                for key, child in data.items():
                    if key in {"date", "invoice_date", "etd", "eta", "actual_arrival"} and isinstance(child, dict):
                        normalized = child.get("normalized_value")
                        if normalized is not None and parse_date(normalized) is None:
                            raise ValueError("Dossier date requires an explicit calendar date.")
                    elif key == "invoice_dates" and isinstance(child, dict):
                        for calendar in child.values():
                            normalized = calendar.get("normalized_value") if isinstance(calendar, dict) else None
                            if normalized is not None and parse_date(normalized) is None:
                                raise ValueError("Invoice date requires an explicit calendar date.")
                return data
            if isinstance(item, list):
                return [plain(child) for child in item]
            return item
        try:
            return plain(value)
        except (TypeError, ValueError):
            raise ValueError("Invalid nested dossier snapshot.") from None

    @model_validator(mode="after")
    def finite_values(self):
        for item in canonical_fields(self):
            value = item.normalized_value
            if isinstance(value, Decimal) and not value.is_finite():
                raise ValueError("Nonfinite business numeric value.")
            if item.origin == ValueOrigin.EXTRACTED and not (item.page or (item.sheet and item.cell)):
                raise ValueError("Extracted dossier values require physical source location.")
        return self


class DocumentMeta(DossierModel):
    document_id: str = Field(min_length=1, max_length=200)
    extraction_id: str | None = None
    source_hash: str | None = None
    shipment_scope: str | None = None
    hierarchy: Hierarchy = "UNKNOWN"
    active_confirmed: StrictBool = False
    active_evidence: str | None = None
    reviewed_by: str | None = None
    requires_review: StrictBool = False

    @field_validator("document_id", "extraction_id", "shipment_scope", "active_evidence", "reviewed_by")
    @classmethod
    def nonblank_if_supplied(cls, value):
        if value is not None and (not value.strip() or value != value.strip()):
            raise ValueError("Source identity/evidence must be nonblank.")
        return value

    @field_validator("source_hash")
    @classmethod
    def sha256_if_supplied(cls, value):
        if value is not None and re.fullmatch(r"[0-9a-f]{64}", value) is None:
            raise ValueError("Invalid source SHA-256.")
        return value


class SourceEvidence(DossierModel):
    meta: DocumentMeta

    @model_validator(mode="after")
    def consistent_source(self):
        for name, child in self:
            if name == "meta":
                continue
            for item in canonical_fields(child):
                if item.source_document_id is not None and item.source_document_id != self.meta.document_id:
                    raise ValueError("Field source differs from its document.")
        return self


class InvoiceEvidence(SourceEvidence):
    invoice: Invoice


class PackingEvidence(SourceEvidence):
    packing_list: PackingList
    weight_unit: CanonicalField[str] | None = None


class TransportEvidence(SourceEvidence):
    transport_document: TransportDocument
    weight_unit: CanonicalField[str] | None = None


class SupportingEvidence(SourceEvidence):
    kind: Literal["CERTIFICATE_OF_ORIGIN", "PERMIT", "SPECIALIZED_INSPECTION"]
    references: list[CanonicalField[str]] = Field(default_factory=list)


class ArrivalNotice(SourceEvidence):
    mode: Mode
    bill_number: CanonicalField[str] | None = None
    actual_pieces: CanonicalField[Decimal] | None = None
    gross_weight: CanonicalField[Decimal] | None = None
    net_weight: CanonicalField[Decimal] | None = None
    chargeable_weight: CanonicalField[Decimal] | None = None
    weight_unit: CanonicalField[str] | None = None
    package_type: CanonicalField[str] | None = None
    loading_place: CanonicalField[str] | None = None
    vessel: CanonicalField[str] | None = None
    voyage: CanonicalField[str] | None = None
    flight: CanonicalField[str] | None = None
    eta: CanonicalField[date] | None = None
    actual_arrival: CanonicalField[date] | None = None
    containers: list[CanonicalField[str]] = Field(default_factory=list)
    seals: list[CanonicalField[str]] = Field(default_factory=list)
    notify_party: Party | None = None


class DeclaredItemIdentifiers(DossierModel):
    item_code: CanonicalField[str] | None = None
    model: CanonicalField[str] | None = None


class DeclarationDraft(DossierModel):
    draft_id: str = Field(default_factory=lambda: str(uuid4()))
    version: int = Field(default=1, ge=1, strict=True)
    actor: str = Field(min_length=1, max_length=200)
    canonical: CustomsDeclaration = Field(default_factory=CustomsDeclaration)
    bill_number: CanonicalField[str] | None = None
    loading_place_code: CanonicalField[str] | None = None
    loading_place_name: CanonicalField[str] | None = None
    actual_pieces: CanonicalField[Decimal] | None = None
    gross_weight: CanonicalField[Decimal] | None = None
    weight_unit: CanonicalField[str] | None = None
    package_type: CanonicalField[str] | None = None
    vessel: CanonicalField[str] | None = None
    voyage: CanonicalField[str] | None = None
    flight: CanonicalField[str] | None = None
    eta: CanonicalField[date] | None = None
    actual_arrival: CanonicalField[date] | None = None
    containers: list[CanonicalField[str]] = Field(default_factory=list)
    seals: list[CanonicalField[str]] = Field(default_factory=list)
    invoice_dates: dict[str, CanonicalField[date]] = Field(default_factory=dict)
    origin_certificate_references: list[CanonicalField[str]] = Field(default_factory=list)
    item_identifiers: dict[str, DeclaredItemIdentifiers] = Field(default_factory=dict)
    value_basis: Literal["INVOICE_TOTAL", "INVOICE_PLUS_ADJUSTMENTS", "UNKNOWN"] = "UNKNOWN"

    @field_validator("actor", "draft_id")
    @classmethod
    def nonblank_identity(cls, value):
        if not value.strip() or value != value.strip():
            raise ValueError("Draft identity and actor must be nonblank.")
        return value

    @model_validator(mode="after")
    def manual_intake_provenance(self):
        for field in canonical_fields(self):
            if field.origin != ValueOrigin.MANUAL or any(
                value is not None for value in (
                    field.source_document_id, field.page, field.sheet, field.cell,
                    field.bounding_box, field.extraction_method, field.confidence,
                )
            ):
                raise ValueError("Structured declaration intake requires MANUAL origin without extraction provenance.")
        references = {
            item.line_reference.normalized_value.strip()
            for item in self.canonical.items
            if item.line_reference and item.line_reference.normalized_value
        }
        for reference, identifiers in self.item_identifiers.items():
            if reference != reference.strip() or reference not in references:
                raise ValueError("Declared item identifiers require a supplied, exact declaration line reference.")
            fields = list(canonical_fields(identifiers))
            if not fields or any(not field.normalized_value or not field.normalized_value.strip() for field in fields):
                raise ValueError("Declared item identifiers must be nonblank.")
        return self


class AcceptedException(DossierModel):
    """Recorded exception request/evidence; client fields do not grant authority."""

    exception_id: str = Field(min_length=1)
    finding_key: str = Field(min_length=1)
    field_ids: list[str] = Field(min_length=1)
    document_ids: list[str] = Field(min_length=1)
    differing_values: dict[str, str] = Field(min_length=1)
    reason: str = Field(min_length=1)
    evidence: list[str] = Field(min_length=1)
    accepted_by: str = Field(min_length=1)
    accepted_at: datetime
    policy_version: str = "OP-AN-DECL:1"
    input_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    authority_confirmed: StrictBool = False

    @field_validator("exception_id", "finding_key", "reason", "accepted_by", "policy_version")
    @classmethod
    def nonblank_exception_text(cls, value):
        if not value.strip():
            raise ValueError("Exception identity/reason must be nonblank.")
        return value

    @field_validator("field_ids", "document_ids", "evidence")
    @classmethod
    def meaningful_exception_references(cls, value):
        if any(not item.strip() for item in value):
            raise ValueError("Exception references must be nonblank.")
        return value

    @field_validator("differing_values")
    @classmethod
    def explicit_differing_values(cls, value):
        if any(not key.strip() or not item.strip() for key, item in value.items()):
            raise ValueError("Exception differing values must remain explicit.")
        return value

    @field_validator("accepted_at")
    @classmethod
    def aware_acceptance_time(cls, value):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Exception time must include timezone.")
        return value


class DossierInput(DossierModel):
    contract_version: Literal["dossier/1"] = "dossier/1"
    mode: Mode
    scope: str = Field(min_length=1, max_length=200)
    invoices: list[InvoiceEvidence] = Field(default_factory=list)
    packing_lists: list[PackingEvidence] = Field(default_factory=list)
    transports: list[TransportEvidence] = Field(default_factory=list)
    arrival_notices: list[ArrivalNotice] = Field(default_factory=list)
    supporting_documents: list[SupportingEvidence] = Field(default_factory=list)
    declaration: DeclarationDraft | None = None
    location_catalog: dict[str, str] = Field(default_factory=dict)
    location_catalog_version: str | None = None
    location_catalog_evidence: str | None = None
    location_field_definition: str | None = None
    location_catalog_reviewed_by: str | None = None
    declaration_type_catalog: dict[str, str] = Field(default_factory=dict)
    customs_office_catalog: dict[str, str] = Field(default_factory=dict)
    context_catalog_version: str | None = None
    context_catalog_evidence: str | None = None
    context_catalog_reviewed_by: str | None = None
    relation_evidence: str | None = None
    require_actual_arrival: StrictBool = True
    conditional_requirements: dict[str, StrictBool | None] = Field(default_factory=dict)
    applicability_evidence: dict[str, str] = Field(default_factory=dict)
    included_costs: dict[str, StrictBool | None] = Field(default_factory=dict)
    cost_kinds: dict[str, str] = Field(default_factory=dict)
    valuation_evidence: str | None = None
    exceptions: list[AcceptedException] = Field(default_factory=list)
    excluded_documents: dict[str, str] = Field(default_factory=dict)

    @field_validator("location_catalog", "declaration_type_catalog", "customs_office_catalog")
    @classmethod
    def explicit_catalog_entries(cls, value):
        if any(not key.strip() or key != key.strip() or not label.strip() for key, label in value.items()):
            raise ValueError("Catalog entries require explicit codes/names and definitions.")
        return value

    @field_validator("location_catalog_version", "location_catalog_evidence", "location_field_definition",
                     "location_catalog_reviewed_by", "context_catalog_version", "context_catalog_evidence", "context_catalog_reviewed_by")
    @classmethod
    def nonblank_optional_catalog_evidence(cls, value):
        if value is not None and (not value.strip() or value != value.strip()):
            raise ValueError("Catalog provenance must be explicit and trimmed.")
        return value

    @field_validator("scope")
    @classmethod
    def explicit_scope(cls, value):
        if not value.strip() or value != value.strip():
            raise ValueError("Shipment scope must be explicit.")
        return value

    @field_validator("excluded_documents")
    @classmethod
    def explicit_exclusion_reasons(cls, value):
        if any(not key.strip() or key != key.strip() or not reason.strip() for key, reason in value.items()):
            raise ValueError("Document exclusion requires an explicit identity and reason.")
        return value

    @model_validator(mode="after")
    def unique_documents(self):
        records = [*self.invoices, *self.packing_lists, *self.transports, *self.arrival_notices, *self.supporting_documents]
        ids = [record.meta.document_id for record in records]
        if len(ids) != len(set(ids)):
            raise ValueError("A dossier cannot contain duplicate document IDs.")
        if set(ids).intersection(self.excluded_documents):
            raise ValueError("A document cannot be both supplied and excluded.")
        return self
