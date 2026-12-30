"""Transport extraction application outcomes, with existing history records."""

from pydantic import BaseModel, ConfigDict, StrictStr, field_validator, model_validator

from customs_ai.application.packing_models import PackingExtractionRequest
from customs_ai.extraction.transport_models import TransportExtractionResult
from customs_ai.repositories.extraction_models import ExtractionRecord


class TransportExtractionRequest(PackingExtractionRequest):
    """Same guarded request mechanics; no Packing business data is inherited."""


class TransportExtractionOutcome(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    document_id: StrictStr | None
    result: TransportExtractionResult
    record: ExtractionRecord | None = None
    active_record: ExtractionRecord | None = None

    @field_validator("result", mode="before")
    @classmethod
    def fresh_result(cls, value):
        return TransportExtractionResult.model_validate(value.model_dump(mode="python", warnings="error")
            if isinstance(value, BaseModel) else value)

    @model_validator(mode="after")
    def consistency(self):
        for record in (self.record, self.active_record):
            if record is not None and (record.document_id != self.document_id or not isinstance(record.result, TransportExtractionResult)):
                raise ValueError("Incompatible transport outcome record.")
        if self.record is not None and self.record.result != self.result:
            raise ValueError("Committed transport result differs from outcome.")
        if self.active_record is not None and not self.active_record.is_active:
            raise ValueError("Invalid active transport record.")
        return self

    @property
    def persisted(self):
        return self.record is not None
