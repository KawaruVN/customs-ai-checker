"""Literal document-kind gate; transport references do not establish kind."""

from customs_ai.classification.document_purpose import DocumentPurpose, document_purpose, visible_text
from customs_ai.classification.enums import DocumentType


def exact_transport_kind(document) -> DocumentType | None:
    purpose = document_purpose(visible_text(document))
    if purpose in {DocumentPurpose.BILL_OF_LADING, DocumentPurpose.AIR_WAYBILL}:
        return DocumentType(purpose.value)
    return None
