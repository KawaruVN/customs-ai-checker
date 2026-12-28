"""Local transport pipeline with exact-kind, immutable-source and atomic guards."""

import math

from customs_ai.application.packing_extraction import PackingExtractionService
from customs_ai.application.parsing import DocumentParsingService
from customs_ai.application.transport_models import TransportExtractionOutcome, TransportExtractionRequest
from customs_ai.classification.config import load_classification_config
from customs_ai.classification.deterministic import DeterministicClassifier
from customs_ai.classification.enums import DocumentType
from customs_ai.classification.models import DocumentClassificationResult
from customs_ai.domain.schema import TransportDocument
from customs_ai.extraction.enums import ExtractionStatus
from customs_ai.extraction.transport_headers import DeterministicTransportHeaderExtractor, issue
from customs_ai.extraction.transport_references import DeterministicTransportReferenceExtractor
from customs_ai.extraction.transport_models import TransportExtractionResult
from customs_ai.extraction.transport_safety import exact_transport_kind
from customs_ai.extraction.workflow_evidence import transport_visual_context
from customs_ai.ingestion.enums import ProcessingStatus
from customs_ai.ingestion.models import SourceDocument
from customs_ai.parsers.models import ParsedPdfDocument, ParsedWorkbook
from customs_ai.repositories.document_extractions import DocumentExtractionRepository, ExtractionConflictError
from customs_ai.repositories.extraction_models import ExtractionAttempt, ExtractionRecord, ExtractionReplacement, deserialize_result, serialize_result


def _empty(status, code):
    return TransportExtractionResult(transport_document=TransportDocument(), status=status, issues=[issue(code)])


class TransportExtractionService:
    """Reuse established source/PDF mechanics, with transport-only composition."""

    _fingerprint = staticmethod(PackingExtractionService._fingerprint)
    _source_unchanged = PackingExtractionService._source_unchanged
    _classification_context = staticmethod(PackingExtractionService._classification_context)
    _safe_pdf = PackingExtractionService._safe_pdf

    def __init__(self, repository, parsing_service=None, classifier=None, extraction_repository=None,
                 header_extractor=None, reference_extractor=None, vision_service=None):
        self.repository = repository
        self.parsing = parsing_service if parsing_service is not None else DocumentParsingService(repository)
        config = load_classification_config()
        self._authoritative_classifier = DeterministicClassifier(config)
        self.classifier = classifier if classifier is not None else self._authoritative_classifier
        self.classification_threshold = config.settings.threshold
        self.extractions = extraction_repository if extraction_repository is not None else DocumentExtractionRepository()
        self._pdf_policy = DeterministicTransportHeaderExtractor()
        self.headers = header_extractor if header_extractor is not None else self._pdf_policy
        self._reference_policy = DeterministicTransportReferenceExtractor()
        self.references = reference_extractor if reference_extractor is not None else self._reference_policy
        self.vision = vision_service

    def _stored_classification_safe(self, source):
        confidence = source.classification_confidence
        return (source.detected_document_type in {DocumentType.BILL_OF_LADING.value, DocumentType.AIR_WAYBILL.value}
                and type(confidence) in (float, int) and math.isfinite(confidence)
                and self.classification_threshold <= confidence <= 1
                and source.processing_status in {ProcessingStatus.CLASSIFIED, ProcessingStatus.EXTRACTED,
                    ProcessingStatus.NEEDS_REVIEW, ProcessingStatus.FAILED, ProcessingStatus.NORMALIZED})

    def _kind(self, document, source):
        context = self._classification_context(document)
        kind = exact_transport_kind(context)
        if kind is None or kind.value != source.detected_document_type:
            return None
        predicted = self.classifier.classify(context)
        predicted = DocumentClassificationResult.model_validate(predicted.model_dump(mode="python", warnings="error"))
        grounded = self._authoritative_classifier.classify(context)
        if (predicted != grounded or predicted.document_id != document.document_id
                or predicted.document_type != kind or predicted.confidence < self.classification_threshold
                or not predicted.evidence):
            return None
        return kind

    def _assemble(self, document, kind):
        headers = self.headers.extract(document)
        refs = self.references.extract(document)
        headers = TransportExtractionResult.model_validate(headers.model_dump(mode="python", warnings="error"))
        refs = TransportExtractionResult.model_validate(refs.model_dump(mode="python", warnings="error"))
        # Injected adapters are not trusted to assign field roles merely because
        # their claimed raw text occurs somewhere on the source.
        if self.headers is not self._pdf_policy and headers != self._pdf_policy.extract(document):
            raise ValueError("Ungrounded transport header output")
        if self.references is not self._reference_policy and refs != self._reference_policy.extract(document):
            raise ValueError("Ungrounded transport reference output")
        data = headers.transport_document.model_dump(mode="python")
        for name in ("container_numbers", "seal_numbers"):
            data[name] = [value.model_dump(mode="python") for value in getattr(refs.transport_document, name)]
        issues = list(headers.issues) + [i for i in refs.issues if i.code != "NO_TRANSPORT_EVIDENCE"]
        forbidden = ("vessel", "voyage") if kind == DocumentType.AIR_WAYBILL else ("flight",)
        for path in forbidden:
            if data[path] is not None:
                issues.append(issue("TRANSPORT_MODE_FIELD_MISMATCH", path))
                data[path] = None
        status = ExtractionStatus.NEEDS_REVIEW if issues else ExtractionStatus.EXTRACTED
        if ExtractionStatus.FAILED in {headers.status, refs.status}:
            status = ExtractionStatus.FAILED
        candidate_document = TransportDocument.model_validate(data)
        candidates = list(headers.candidates) + list(refs.candidates)
        if status == ExtractionStatus.EXTRACTED:
            candidates.extend(transport_visual_context(document, kind, candidate_document.gross_weight))
        return TransportExtractionResult(transport_document=candidate_document, status=status, issues=issues, candidates=candidates)

    def extract_transport_document(self, document_id, *, expected_active_extraction_id=None,
                                   expected_source_file_hash=None, expected_processing_status=None):
        try:
            request = TransportExtractionRequest(document_id=document_id,
                expected_active_extraction_id=expected_active_extraction_id,
                expected_source_file_hash=expected_source_file_hash, expected_processing_status=expected_processing_status)
        except Exception:
            return TransportExtractionOutcome(document_id=None, result=_empty(ExtractionStatus.FAILED, "INVALID_EXTRACTION_REQUEST"))
        active = None

        def refuse(code, status=ExtractionStatus.NEEDS_REVIEW):
            return TransportExtractionOutcome(document_id=request.document_id, result=_empty(status, code), active_record=active)

        try:
            stored = self.repository.get_by_document_id(request.document_id)
            if stored is None:
                return refuse("SOURCE_DOCUMENT_NOT_FOUND", ExtractionStatus.FAILED)
            source = SourceDocument.model_validate(stored.model_dump(mode="python", warnings="error"))
            if source.document_id != request.document_id or source.file_type not in {"pdf", "xlsx", "xls"}:
                return refuse("UNSUPPORTED_TRANSPORT_SOURCE")
            if not self._stored_classification_safe(source):
                return refuse("UNSAFE_TRANSPORT_CLASSIFICATION")
            if (request.expected_source_file_hash is not None and request.expected_source_file_hash != source.file_hash
                    or request.expected_processing_status is not None and request.expected_processing_status != source.processing_status):
                return refuse("STALE_EXTRACTION_SOURCE")
            observed = self.extractions.get_active(source.document_id)
            if observed is not None:
                observed = ExtractionRecord.model_validate(observed.model_dump(mode="python", warnings="error"))
                if (observed.document_id != source.document_id or not observed.is_active
                        or not isinstance(observed.result, TransportExtractionResult)):
                    return refuse("INCOMPATIBLE_ACTIVE_EXTRACTION")
                active = observed
            if active is not None and request.expected_active_extraction_id is None:
                return refuse("ACTIVE_EXTRACTION_EXISTS")
            if request.expected_active_extraction_id is not None and (active is None or active.extraction_id != request.expected_active_extraction_id):
                return refuse("STALE_ACTIVE_EXTRACTION")
            if self._fingerprint(source) != source.file_hash:
                return refuse("SOURCE_HASH_MISMATCH")
        except Exception:
            return refuse("SOURCE_PREFLIGHT_FAILED", ExtractionStatus.FAILED)
        try:
            parsed = self.parsing.parse_document_readonly(source.document_id)
            if not isinstance(parsed, (ParsedPdfDocument, ParsedWorkbook)):
                raise ValueError("Unsupported parser output")
            parsed = type(parsed).model_validate(parsed.model_dump(mode="python", warnings="error"))
            if parsed.document_id != source.document_id or parsed.file_type != source.file_type:
                raise ValueError("Invalid parser identity")
            document = self._safe_pdf(parsed) if isinstance(parsed, ParsedPdfDocument) else parsed
            if document is None:
                result = _empty(ExtractionStatus.NEEDS_REVIEW, "UNSAFE_VISUAL_DOCUMENT")
            else:
                kind = self._kind(document, source)
                if kind is None:
                    return refuse("TRANSPORT_KIND_NOT_AUTHORIZED")
                result = self._assemble(document, kind)
        except Exception:
            result = _empty(ExtractionStatus.FAILED, "TRANSPORT_EXTRACTION_FAILED")
        try:
            unchanged = self._source_unchanged(source)
        except Exception:
            unchanged = False
        if not unchanged:
            return refuse("SOURCE_CHANGED_DURING_EXTRACTION")
        try:
            validated = deserialize_result(serialize_result(result))
            if not isinstance(validated, TransportExtractionResult):
                raise ValueError("Invalid transport result")
            values = dict(document_id=source.document_id, source_file_hash=source.file_hash,
                          expected_processing_status=source.processing_status, expected_source_document=source,
                          result=validated, extraction_method="transport_extraction_service")
            record = (self.extractions.save_attempt(ExtractionAttempt(**values)) if request.expected_active_extraction_id is None
                      else self.extractions.replace_active(ExtractionReplacement(**values,
                           expected_active_extraction_id=request.expected_active_extraction_id)))
            return TransportExtractionOutcome(document_id=source.document_id, result=validated, record=record,
                                              active_record=record if record.is_active else active)
        except ExtractionConflictError:
            return refuse("EXTRACTION_PERSISTENCE_CONFLICT", ExtractionStatus.FAILED)
        except Exception:
            return refuse("EXTRACTION_PERSISTENCE_FAILED", ExtractionStatus.FAILED)


def build_transport_extraction_service(repository=None):
    from customs_ai.repositories.source_documents import SourceDocumentRepository
    from customs_ai.vision.factory import vision_service_factory
    repo = repository if repository is not None else SourceDocumentRepository()
    return TransportExtractionService(repo, vision_service=vision_service_factory(repo))
