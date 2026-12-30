"""Provider-neutral transport result contracts, without document interpretation.

Canonical TransportDocument and the shared extraction primitives stay authoritative.
EXTRACTED means resolved values in this result, not dossier completeness or PASS.
The outer result is frozen; nested canonical models and lists retain their existing
mutable contracts. Revalidation takes fresh snapshots and checks nested mutations.
"""

from collections.abc import Iterator
from typing import TypeVar

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from customs_ai.domain.schema import CanonicalField, TransportDocument
from customs_ai.extraction.enums import ExtractionStatus
from customs_ai.extraction.models import ExtractionCandidate, ExtractionIssue

ModelT = TypeVar("ModelT", bound=BaseModel)


def _fresh(model: type[ModelT], value: object) -> ModelT:
    """Revalidate detached nested models, including unsafe copies/mutations."""
    try:
        data = value.model_dump(mode="python", warnings="error") if isinstance(value, BaseModel) else value
        return model.model_validate(data)
    except (ValueError, TypeError):
        raise ValueError("Invalid nested transport extraction value.") from None


def _canonical_fields(value: object) -> Iterator[CanonicalField]:
    if isinstance(value, CanonicalField):
        yield value
    elif isinstance(value, BaseModel):
        for _, child in value:
            yield from _canonical_fields(child)
    elif isinstance(value, list):
        for child in value:
            yield from _canonical_fields(child)


class TransportExtractionResult(BaseModel):
    """One canonical B/L or AWB result; no source-policy or business decision."""

    model_config = ConfigDict(
        extra="forbid", strict=True, frozen=True, revalidate_instances="always",
        hide_input_in_errors=True,
    )

    transport_document: TransportDocument
    status: ExtractionStatus
    issues: list[ExtractionIssue] = Field(default_factory=list)
    candidates: list[ExtractionCandidate] = Field(default_factory=list)

    @field_validator("transport_document", mode="before")
    @classmethod
    def validate_transport_document(cls, value: object) -> TransportDocument:
        return _fresh(TransportDocument, value)

    @field_validator("issues", mode="before")
    @classmethod
    def validate_issues(cls, value: object) -> list[ExtractionIssue]:
        if type(value) is not list:
            raise ValueError("Issues must be a list.")
        return [_fresh(ExtractionIssue, item) for item in value]

    @field_validator("candidates", mode="before")
    @classmethod
    def validate_candidates(cls, value: object) -> list[ExtractionCandidate]:
        if type(value) is not list:
            raise ValueError("Candidates must be a list.")
        return [_fresh(ExtractionCandidate, item) for item in value]

    @model_validator(mode="after")
    def check_success(self) -> "TransportExtractionResult":
        if self.status == ExtractionStatus.EXTRACTED:
            if any(issue.is_review_required for issue in self.issues):
                raise ValueError("EXTRACTED cannot contain review-required issues.")
            values = list(_canonical_fields(self.transport_document))
            if not values or any(value.normalized_value is None for value in values):
                raise ValueError("EXTRACTED requires resolved canonical values.")
        return self
