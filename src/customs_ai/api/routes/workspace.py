"""Internal local-use workflow API; no public authentication is claimed."""

from pathlib import Path
import os
import hmac
import json
from datetime import datetime, timezone
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Header, Request
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from customs_ai.application.workspace import draft_candidate, process_documents, source_fingerprint, verify_dossier_sources
from customs_ai.domain.dossier import AcceptedException, DossierInput
from customs_ai.repositories.workflow import WorkflowConflict, WorkflowRepository

router = APIRouter(tags=["local-workspace"])


@router.post("/quick-check")
async def quick_check(request: Request, ocr: bool = False):
    from customs_ai.application.quick_check import SLOTS, preview
    from customs_ai.config import settings

    async with request.form(max_files=20, max_fields=0) as form:
        files = form.multi_items()
        if not files or any(role not in SLOTS or not isinstance(file, UploadFile) for role, file in files):
            raise HTTPException(400, "Hãy chọn tệp theo đúng ô chứng từ.")
        if sum(file.size or 0 for _, file in files) > settings.max_upload_size_mb * 1024 * 1024:
            raise HTTPException(413, "Tổng dung lượng vượt giới hạn tải lên.")
        report = await run_in_threadpool(preview, files, ocr=ocr)
        return JSONResponse(report, headers={"Cache-Control": "no-store"})


class ShipmentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=200)
    mode: Literal["SEA", "AIR"]


class DeclarationPreview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document_ids: list[str] = Field(min_length=1, max_length=2)


class DraftSave(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: int = Field(ge=0)
    actor: str = Field(min_length=1, max_length=200)
    dossier: DossierInput


class ExceptionAccept(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: int = Field(ge=1)
    exception_id: str = Field(min_length=1, max_length=200)


class ExceptionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    report_id: str = Field(min_length=1, max_length=200)
    finding_key: str = Field(min_length=1, max_length=200)
    actor: str = Field(min_length=1, max_length=200)
    reason: str = Field(min_length=1, max_length=2000)
    evidence: str = Field(min_length=1, max_length=2000)


def _tokens(environment_key):
    try:
        value = json.loads(os.environ.get(environment_key, "{}"))
    except ValueError:
        return {}
    if type(value) is not dict:
        return {}
    return {actor: token for actor, token in value.items() if type(actor) is str and actor.strip()
            and type(token) is str and len(token) >= 32}


def _reviewer_tokens():
    return _tokens("CHECKER_REVIEWER_TOKENS")


def _authenticated_actor(authorization, tokens):
    token = authorization[7:] if authorization and authorization.startswith("Bearer ") else ""
    matching = [name for name, expected in tokens.items()
                if token and hmac.compare_digest(token.encode("utf-8"), expected.encode("utf-8"))]
    if len(matching) != 1:
        raise HTTPException(403, "A uniquely configured credential is required.")
    return matching[0]


def _authenticated_reviewer(authorization):
    return _authenticated_actor(authorization, _reviewer_tokens())


def _draft_actor(authorization, supplied_actor):
    # When configured, malformed or empty settings deny protected writes.
    if "CHECKER_OPERATOR_TOKENS" not in os.environ:
        return supplied_actor
    tokens = _tokens("CHECKER_OPERATOR_TOKENS")
    return _authenticated_actor(authorization, tokens)


def _call(operation):
    try:
        return operation()
    except HTTPException:
        raise
    except WorkflowConflict as exc:
        raise HTTPException(409, str(exc)) from None
    except LookupError:
        raise HTTPException(404, "Shipment or evidence not found.") from None
    except (ValueError, TypeError):
        raise HTTPException(422, "Invalid input, source provenance, or draft state.") from None
    except Exception:
        raise HTTPException(500, "Local workflow operation failed; prior committed data is preserved.") from None


@router.get("/", response_class=HTMLResponse)
def workspace_ui():
    return HTMLResponse((Path(__file__).resolve().parents[2] / "static" / "workspace.html").read_text(encoding="utf-8"),
                        headers={"Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'; object-src 'none'; frame-ancestors 'none'",
                                 "Cache-Control": "no-store"})


@router.get("/workspace.css", include_in_schema=False)
def workspace_styles():
    return Response((Path(__file__).resolve().parents[2] / "static" / "workspace.css").read_bytes(),
                    media_type="text/css", headers={"Cache-Control": "no-cache"})


@router.get("/workspace.js", include_in_schema=False)
def workspace_script():
    return Response((Path(__file__).resolve().parents[2] / "static" / "workspace.js").read_bytes(),
                    media_type="text/javascript", headers={"Cache-Control": "no-cache"})


@router.post("/v1/shipments", status_code=201)
def create_shipment(body: ShipmentCreate):
    return _call(lambda: WorkflowRepository().create(body.title, body.mode))


@router.get("/v1/shipments")
def list_shipments(summary: bool = False):
    return _call(lambda: WorkflowRepository().list(summary=summary))


@router.get("/v1/shipments/{shipment_id}")
def get_shipment(shipment_id: str):
    return _call(lambda: WorkflowRepository().get(shipment_id))


@router.get("/v1/shipments/{shipment_id}/documents")
def get_documents(shipment_id: str):
    def operation():
        return [{key: value for key, value in row.items() if key != "stored_path"} for row in WorkflowRepository().documents(shipment_id)]
    return _call(operation)


@router.get("/v1/shipments/{shipment_id}/documents/{document_id}/evidence")
def document_evidence(shipment_id: str, document_id: str):
    def operation():
        from customs_ai.application.parsing import DocumentParsingService
        from customs_ai.application.workspace import _file_hash, current_co_scan
        from customs_ai.extraction.supporting import read_supporting_evidence
        from customs_ai.parsers.errors import ParserError
        from customs_ai.repositories.document_extractions import DocumentExtractionRepository
        from customs_ai.repositories.source_documents import SourceDocumentRepository
        source = SourceDocumentRepository().get_by_document_id(document_id)
        if source is None or source.shipment_id != shipment_id:
            raise LookupError()
        workflow = WorkflowRepository()
        arrival = workflow.get_evidence_result(document_id)
        active = DocumentExtractionRepository().get_active(document_id)
        supporting = None
        scan = None
        if arrival is None and active is None:
            try:
                scan = current_co_scan(workflow, source)
                if scan is not None and scan.evidence is not None:
                    supporting = scan.evidence
                else:
                    parsed = DocumentParsingService(SourceDocumentRepository()).parse_document_readonly(document_id)
                    supporting = read_supporting_evidence(parsed, source_hash=_file_hash(source), shipment_id=shipment_id)
            except ParserError:
                pass
        return {"document_id": document_id, "arrival": arrival.model_dump(mode="json") if arrival else None,
                "extraction": active.model_dump(mode="json") if active else None,
                "supporting": supporting.model_dump(mode="json") if supporting else None,
                "co_scan": scan.model_dump(mode="json") if scan else None}
    return _call(operation)


@router.post("/v1/shipments/{shipment_id}/documents/{document_id}/co-scan")
def scan_co(shipment_id: str, document_id: str):
    from customs_ai.application.co_scan import read_scanned_co

    return _call(lambda: read_scanned_co(shipment_id, document_id))


@router.post("/v1/shipments/{shipment_id}/declaration-preview")
def declaration_preview(shipment_id: str, body: DeclarationPreview):
    def operation():
        from customs_ai.application.declaration_preview import preview_declaration
        from customs_ai.application.parsing import DocumentParsingService
        from customs_ai.application.workspace import _file_hash
        from customs_ai.parsers.errors import ParserError
        from customs_ai.repositories.source_documents import SourceDocumentRepository

        repo = SourceDocumentRepository()
        parser = DocumentParsingService(repo)
        documents = []
        if len(set(body.document_ids)) != len(body.document_ids):
            raise HTTPException(422, "Chọn mỗi tệp một lần.")
        try:
            for doc_id in body.document_ids:
                source = repo.get_by_document_id(doc_id)
                if source is None or source.shipment_id != shipment_id:
                    raise LookupError()
                if source.file_type not in {"xls", "xlsx"}:
                    raise ValueError()
                _file_hash(source)
                documents.append(parser.parse_document_readonly(doc_id))
                _file_hash(source)
            return JSONResponse(preview_declaration(documents), headers={"Cache-Control": "no-store"})
        except WorkflowConflict:
            raise
        except (ParserError, ValueError):
            raise HTTPException(422, "Kiểm tra mẫu bảng kê và tờ khai, số dòng, ô thiếu, ẩn hoặc chứa công thức.") from None
    return _call(operation)


@router.post("/v1/shipments/{shipment_id}/process")
def process(shipment_id: str):
    return _call(lambda: process_documents(shipment_id))


@router.get("/v1/shipments/{shipment_id}/draft")
def get_draft(shipment_id: str):
    def operation():
        saved = WorkflowRepository().get_draft(shipment_id)
        return saved or {"version": 0, "dossier": draft_candidate(shipment_id).model_dump(mode="json")}
    return _call(operation)


@router.get("/v1/shipments/{shipment_id}/draft/candidate")
def get_source_candidate(shipment_id: str):
    return _call(lambda: draft_candidate(shipment_id).model_dump(mode="json"))


@router.put("/v1/shipments/{shipment_id}/draft")
def save_draft(shipment_id: str, body: DraftSave, authorization: str | None = Header(default=None)):
    def operation():
        corrections = verify_dossier_sources(shipment_id, body.dossier)
        actor = _authenticated_reviewer(authorization) if corrections else _draft_actor(authorization, body.actor)
        if body.dossier.declaration is not None and (corrections or "CHECKER_OPERATOR_TOKENS" in os.environ):
            body.dossier.declaration.actor = actor
        if body.dossier.context_catalog_evidence:
            body.dossier.context_catalog_reviewed_by = actor
        if body.dossier.location_catalog_evidence:
            body.dossier.location_catalog_reviewed_by = actor
        for record in [*body.dossier.invoices, *body.dossier.packing_lists, *body.dossier.transports,
                       *body.dossier.arrival_notices, *body.dossier.supporting_documents]:
            if record.meta.active_confirmed:
                record.meta.reviewed_by = actor
        return WorkflowRepository().save_draft(shipment_id, body.dossier, body.expected_version, actor)
    return _call(operation)


@router.get("/v1/shipments/{shipment_id}/history")
def history(shipment_id: str):
    return _call(lambda: {"drafts": WorkflowRepository().draft_history(shipment_id), "events": WorkflowRepository().events(shipment_id)})


@router.post("/v1/shipments/{shipment_id}/checks")
def check(shipment_id: str, expected_version: int | None = None):
    def operation():
        from customs_ai.checks.engine import run_checks
        repo = WorkflowRepository()
        draft = repo.get_draft(shipment_id)
        if not draft:
            raise WorkflowConflict("Save a declaration dossier before checking.")
        if expected_version is not None and draft["version"] != expected_version:
            raise WorkflowConflict("Bản nháp đã thay đổi. Hãy đọc lại bản đã lưu.")
        dossier = DossierInput.model_validate(draft["dossier"])
        before = source_fingerprint(shipment_id)
        corrections = verify_dossier_sources(shipment_id, dossier, project_originals=True)
        # Client-supplied reviewer names/flags never establish authority.
        trusted_actors = frozenset(_reviewer_tokens())
        receipts = {row["exception_json"] for row in repo.authorizations(shipment_id) if row["accepted_by"] in trusted_actors}
        verified = DossierInput.model_validate(dossier.model_dump(mode="python"))
        for exception in verified.exceptions:
            if exception.model_dump_json() not in receipts:
                exception.authority_confirmed = False
        report = run_checks(verified, authorized_acceptors=trusted_actors, source_corrections=corrections)
        if before != source_fingerprint(shipment_id):
            raise WorkflowConflict("Source changed while checking; rerun.")
        report_id = repo.save_report(shipment_id, draft["version"], before, report)
        return {"report_id": report_id, "draft_version": draft["version"], "stale": False, "report": report.model_dump(mode="json")}
    return _call(operation)


@router.post("/v1/shipments/{shipment_id}/exceptions/request")
def request_exception(shipment_id: str, body: ExceptionRequest, authorization: str | None = Header(default=None)):
    def operation():
        from customs_ai.checks.engine import source_snapshot_hash

        actor = _draft_actor(authorization, body.actor.strip())
        repo = WorkflowRepository()
        draft = repo.get_draft(shipment_id)
        report = repo.report(shipment_id, body.report_id)
        if report is None:
            raise LookupError()
        if (draft is None or draft["version"] != report["draft_version"]
                or source_fingerprint(shipment_id) != report["source_fingerprint"]):
            raise WorkflowConflict("Run a current check before requesting an exception.")
        finding = next((row for row in report["report"]["checks"] if row["finding_key"] == body.finding_key), None)
        if finding is None or not finding.get("exception_values") or finding["accepted_exception_id"]:
            raise ValueError("This finding does not allow an exception request.")
        dossier = DossierInput.model_validate(draft["dossier"])
        if verify_dossier_sources(shipment_id, dossier):
            raise WorkflowConflict("Resolve proposed source corrections before requesting an exception.")
        exception = AcceptedException(
            exception_id=str(uuid4()), finding_key=body.finding_key, field_ids=[finding["field_id"]],
            document_ids=sorted({source["document_id"] for source in finding["source_values"]}),
            differing_values=finding["exception_values"], reason=body.reason.strip(), evidence=[body.evidence.strip()],
            accepted_by="pending-review", accepted_at=datetime.now(timezone.utc),
            policy_version=report["report"]["policy_version"], input_hash=source_snapshot_hash(dossier),
        )
        dossier.exceptions.append(exception)
        return repo.save_draft(shipment_id, dossier, draft["version"], actor)
    return _call(operation)


@router.post("/v1/shipments/{shipment_id}/exceptions/accept")
def accept_exception(shipment_id: str, body: ExceptionAccept, authorization: str | None = Header(default=None)):
    actor = _authenticated_reviewer(authorization)
    def operation():
        from customs_ai.checks.engine import source_snapshot_hash
        from customs_ai.rules.engine import POLICY_VERSION
        repo = WorkflowRepository()
        saved = repo.get_draft(shipment_id)
        if saved is None or saved["version"] != body.expected_version:
            raise WorkflowConflict("Draft changed; reload before accepting an exception.")
        dossier = DossierInput.model_validate(saved["dossier"])
        if verify_dossier_sources(shipment_id, dossier):
            raise WorkflowConflict("Resolve proposed source corrections before accepting an exception.")
        matching = [item for item in dossier.exceptions if item.exception_id == body.exception_id]
        if len(matching) != 1:
            raise ValueError("Exception request must be uniquely identified.")
        exception = matching[0]
        if exception.input_hash != source_snapshot_hash(dossier) or exception.policy_version != POLICY_VERSION:
            raise WorkflowConflict("Exception does not apply to the current inputs and policy.")
        exception.accepted_by = actor
        exception.accepted_at = datetime.now(timezone.utc)
        exception.authority_confirmed = True
        from customs_ai.checks.engine import run_checks
        validation = run_checks(dossier, authorized_acceptors=frozenset({actor}))
        if not any(finding.accepted_exception_id == exception.exception_id for finding in validation.checks):
            raise ValueError("This finding/value/identity gate cannot be accepted as the requested exception.")
        return repo.attest_exception(shipment_id, body.expected_version, dossier, exception)
    return _call(operation)


@router.get("/v1/shipments/{shipment_id}/report")
def report(shipment_id: str, report_id: str | None = None, expected_version: int | None = None):
    def operation():
        repo = WorkflowRepository()
        saved = repo.report(shipment_id, report_id)
        if saved and expected_version is not None and saved["draft_version"] != expected_version:
            raise WorkflowConflict("Báo cáo khác phiên bản. Đọc lại bản đã lưu và chạy kiểm tra.")
        if saved is None:
            raise LookupError()
        draft = repo.get_draft(shipment_id)
        try:
            stale = draft is None or draft["version"] != saved["draft_version"] or source_fingerprint(shipment_id) != saved["source_fingerprint"]
        except Exception:
            stale = True
        saved["stale"] = stale
        saved["effective_readiness"] = "BLOCK" if stale else saved["report"]["readiness"]
        return saved
    return _call(operation)


@router.get("/v1/shipments/{shipment_id}/export")
def export_report(shipment_id: str, expected_version: int | None = None):
    data = report(shipment_id, expected_version=expected_version)
    return JSONResponse(data, headers={"Content-Disposition": 'attachment; filename="customs-check-report.json"'})


@router.get("/v1/shipments/{shipment_id}/export.xlsx")
def export_report_xlsx(shipment_id: str, report_id: str | None = None, expected_version: int | None = None):
    from customs_ai.application.report_export import build_report_xlsx

    def operation():
        saved = report(shipment_id, report_id, expected_version)
        filenames = {row["document_id"]: row["original_filename"]
                     for row in WorkflowRepository().documents(shipment_id)}
        return Response(build_report_xlsx(saved, filenames=filenames),
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": 'attachment; filename="customs-check-report.xlsx"',
                                 "Cache-Control": "no-store"})

    return _call(operation)
