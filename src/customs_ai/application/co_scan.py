"""Run local Form E OCR against a verified source snapshot."""

from hashlib import sha256
from math import ceil, floor

from customs_ai.application.parsing import DocumentParsingService
from customs_ai.application.paths import resolve_source_path
from customs_ai.config import settings
from customs_ai.extraction.co_scan import certification_box, read_co_scan, reference_recheck_box
from customs_ai.parsers.models import ParsedPdfDocument
from customs_ai.repositories.document_extractions import DocumentExtractionRepository
from customs_ai.repositories.source_documents import SourceDocumentRepository
from customs_ai.repositories.workflow import WorkflowConflict, WorkflowRepository
from customs_ai.vision.errors import VisionError
from customs_ai.vision.evaluator import TextQualityEvaluator
from customs_ai.vision.models import ProviderTextResult
from customs_ai.vision.providers.rapidocr import RapidOcrProvider
from customs_ai.vision.providers.windows_ocr import WindowsOcrProvider
from customs_ai.vision.renderer import PdfRenderer


def _read_region(snapshot, index, box, page_size, providers, renderer):
    output = []
    try:
        with renderer.render_page(snapshot, index) as page:
            sx, sy = page.width / page_size[0], page.height / page_size[1]
            x, y, right, bottom = box
            with page.crop((floor(x * sx), floor(y * sy), ceil(right * sx), ceil(bottom * sy))) as field:
                for read in (providers[0].process, providers[1].process_line):
                    try:
                        output.append(read(field))
                    except VisionError:
                        continue
    except VisionError:
        pass
    return output


def read_scanned_co(shipment_id: str, document_id: str):
    workflow = WorkflowRepository()
    workflow.get(shipment_id)
    sources = SourceDocumentRepository()
    source = sources.get_by_document_id(document_id)
    if source is None or source.shipment_id != shipment_id:
        raise LookupError()
    if (source.file_type != "pdf" or source.detected_document_type not in {None, "UNKNOWN", "OTHER", "CERTIFICATE_OF_ORIGIN"}
            or DocumentExtractionRepository().get_active(document_id) or workflow.get_evidence_result(document_id)):
        raise WorkflowConflict("C/O scan requires an uploaded PDF without a conflicting document role.")
    prior = workflow.get_co_scan(document_id)
    parsed = DocumentParsingService(sources).parse_document_readonly(document_id)
    quality = TextQualityEvaluator()
    if not isinstance(parsed, ParsedPdfDocument) or all(quality.evaluate_native_text(page.text) for page in parsed.pages):
        raise WorkflowConflict("This PDF has readable text. Use the regular document extraction action.")
    if not 1 <= parsed.page_count <= settings.vision.max_visual_pages:
        raise WorkflowConflict("C/O scan exceeds the local OCR page limit.")

    path = resolve_source_path(source.stored_path)
    with path.open("rb") as handle:
        snapshot = handle.read(source.file_size + 1)
    if len(snapshot) != source.file_size or sha256(snapshot).hexdigest() != source.file_hash:
        raise WorkflowConflict("Source bytes changed; upload a revision and reprocess.")
    result = scan_snapshot(snapshot, parsed, shipment_id)
    from customs_ai.application.workspace import _file_hash
    _file_hash(source)
    return workflow.save_co_scan(result, expected_snapshot_id=prior.snapshot_id if prior else None)


def scan_snapshot(snapshot: bytes, parsed: ParsedPdfDocument, shipment_id: str):
    """Local OCR only. The caller decides whether to retain a result."""
    if not 1 <= parsed.page_count <= settings.vision.max_visual_pages:
        raise WorkflowConflict("C/O scan exceeds the local OCR page limit.")
    quality = TextQualityEvaluator()
    renderer = PdfRenderer()
    focused_renderer = PdfRenderer(settings.vision.model_copy(update={"render_dpi": max(settings.vision.render_dpi, 400)}))
    providers = (WindowsOcrProvider(), RapidOcrProvider())
    unavailable = set()
    pages = []
    focused = {}
    certifications = {}
    render_failed = False
    for index in range(parsed.page_count):
        results = []
        try:
            image = renderer.render_page(snapshot, index)
        except VisionError:
            render_failed = True
        else:
            for provider_index, provider in enumerate(providers):
                if provider_index in unavailable:
                    continue
                try:
                    output = provider.process(image)
                    if isinstance(output, ProviderTextResult):
                        results.append(ProviderTextResult.model_validate(output.model_dump(mode="python")))
                except VisionError as exc:
                    if exc.code == "OCR_ENGINE_UNAVAILABLE":
                        unavailable.add(provider_index)
            box = reference_recheck_box(results, image.size, quality)
            date_box = certification_box(results, image.size, quality)
            page_size = image.size
            image.close()
            if box is not None:
                focused[index + 1] = _read_region(snapshot, index, box, page_size, providers, focused_renderer)
            if date_box is not None:
                certifications[index + 1] = _read_region(snapshot, index, date_box, page_size, providers, focused_renderer)
        pages.append(results)
    result = read_co_scan(parsed.document_id, shipment_id, sha256(snapshot).hexdigest(), pages, quality,
                          focused_pages=focused, certification_pages=certifications)
    if unavailable:
        result.issues.append("CO_LOCAL_OCR_ENGINE_UNAVAILABLE")
    if render_failed:
        result.issues.append("CO_PAGE_RENDER_FAILED")

    return result
