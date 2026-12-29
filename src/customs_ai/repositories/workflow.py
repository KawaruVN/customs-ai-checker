"""Additive local dossier history; existing extraction envelopes remain untouched."""

from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
import re
from uuid import uuid4

from customs_ai.repositories.database import get_connection, init_db


_CO_SCAN_CONTRACT = "co-scan-evidence/1"


class WorkflowConflict(ValueError):
    pass


def _now():
    return datetime.now(timezone.utc).isoformat()


def _id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", value):
        raise ValueError("Invalid shipment identifier.")
    return value


class WorkflowRepository:
    def __init__(self):
        init_db()
        with closing(get_connection()) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS workflow_shipments (shipment_id TEXT PRIMARY KEY, title TEXT NOT NULL, mode TEXT NOT NULL CHECK(mode IN ('SEA','AIR')), created_at TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS workflow_drafts (shipment_id TEXT NOT NULL REFERENCES workflow_shipments(shipment_id), version INTEGER NOT NULL CHECK(version>0), payload_json TEXT NOT NULL, payload_hash TEXT NOT NULL, actor TEXT NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY(shipment_id,version))")
            db.execute("CREATE TABLE IF NOT EXISTS workflow_reports (report_id TEXT PRIMARY KEY, shipment_id TEXT NOT NULL REFERENCES workflow_shipments(shipment_id), draft_version INTEGER NOT NULL, source_fingerprint TEXT NOT NULL, payload_json TEXT NOT NULL, created_at TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS workflow_events (event_id TEXT PRIMARY KEY, shipment_id TEXT NOT NULL REFERENCES workflow_shipments(shipment_id), action TEXT NOT NULL, actor TEXT NOT NULL, reference TEXT NOT NULL, created_at TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS workflow_evidence (document_id TEXT NOT NULL REFERENCES source_documents(document_id), version INTEGER NOT NULL, source_hash TEXT NOT NULL, contract_version TEXT NOT NULL, payload_json TEXT NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY(document_id,version))")
            db.execute("CREATE TABLE IF NOT EXISTS workflow_exception_authorizations (authorization_id TEXT PRIMARY KEY, shipment_id TEXT NOT NULL REFERENCES workflow_shipments(shipment_id), input_hash TEXT NOT NULL, exception_json TEXT NOT NULL, accepted_by TEXT NOT NULL, created_at TEXT NOT NULL)")

    @staticmethod
    def _event(db, shipment_id, action, actor, reference):
        db.execute("INSERT INTO workflow_events VALUES (?,?,?,?,?,?)", (str(uuid4()), shipment_id, action, actor, str(reference), _now()))

    def create(self, title, mode):
        if mode not in {"SEA", "AIR"} or not isinstance(title, str) or not 1 <= len(title.strip()) <= 200:
            raise ValueError("Invalid shipment details.")
        shipment_id = "SHP-" + uuid4().hex
        with closing(get_connection()) as db, db:
            db.execute("INSERT INTO workflow_shipments VALUES (?,?,?,?)", (shipment_id, title.strip(), mode, _now()))
            self._event(db, shipment_id, "SHIPMENT_CREATED", "local-operator", shipment_id)
        return self.get(shipment_id)

    def get(self, shipment_id):
        with closing(get_connection()) as db:
            row = db.execute("SELECT * FROM workflow_shipments WHERE shipment_id=?", (_id(shipment_id),)).fetchone()
        if row is None:
            raise LookupError("Shipment not found.")
        return dict(row)

    def list(self, *, summary=False):
        with closing(get_connection()) as db:
            if summary:
                # Only physical counts and versions. Readiness requires a fresh source check.
                return [dict(row) for row in db.execute("""
                    SELECT s.*, COALESCE(d.files, 0) AS files,
                           COALESCE((SELECT MAX(version) FROM workflow_drafts
                                     WHERE shipment_id=s.shipment_id), 0) AS version
                    FROM workflow_shipments s LEFT JOIN (
                        SELECT shipment_id, COUNT(*) AS files FROM source_documents GROUP BY shipment_id
                    ) d ON d.shipment_id=s.shipment_id
                    ORDER BY s.created_at DESC LIMIT 1000
                """)]
            return [dict(row) for row in db.execute("SELECT * FROM workflow_shipments ORDER BY created_at DESC LIMIT 1000")]

    def documents(self, shipment_id):
        self.get(shipment_id)
        with closing(get_connection()) as db:
            return [dict(row) for row in db.execute("SELECT * FROM source_documents WHERE shipment_id=? ORDER BY upload_time", (shipment_id,))]

    def get_draft(self, shipment_id):
        self.get(shipment_id)
        with closing(get_connection()) as db:
            row = db.execute("SELECT * FROM workflow_drafts WHERE shipment_id=? ORDER BY version DESC LIMIT 1", (shipment_id,)).fetchone()
        if row is None:
            return None
        result = dict(row)
        result["dossier"] = json.loads(result.pop("payload_json"))
        return result

    def draft_history(self, shipment_id):
        self.get(shipment_id)
        with closing(get_connection()) as db:
            return [dict(row) for row in db.execute("SELECT version,payload_hash,actor,created_at FROM workflow_drafts WHERE shipment_id=? ORDER BY version", (shipment_id,))]

    def save_draft(self, shipment_id, dossier, expected_version, actor):
        shipment = self.get(shipment_id)
        if not isinstance(actor, str) or not actor.strip() or len(actor) > 200:
            raise ValueError("Correction actor is required.")
        if type(expected_version) is not int or expected_version < 0:
            raise ValueError("Invalid expected version.")
        if dossier.mode != shipment["mode"]:
            raise ValueError("Dossier mode differs from shipment.")
        payload = dossier.model_dump_json()
        if len(payload.encode("utf-8")) > 10_000_000:
            raise ValueError("Dossier exceeds local storage limit.")
        with closing(get_connection()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute("SELECT COALESCE(MAX(version),0) FROM workflow_drafts WHERE shipment_id=?", (shipment_id,)).fetchone()[0]
            if current != expected_version:
                raise WorkflowConflict("Draft changed; reload before saving.")
            version = current + 1
            db.execute("INSERT INTO workflow_drafts VALUES (?,?,?,?,?,?)", (shipment_id, version, payload, sha256(payload.encode()).hexdigest(), actor, _now()))
            self._event(db, shipment_id, "DRAFT_CREATED" if current == 0 else "DRAFT_CORRECTED", actor, version)
        return self.get_draft(shipment_id)

    def save_evidence(self, document_id, source_hash, payload):
        # A dossier evidence contract version is not an extraction-envelope version.
        from customs_ai.extraction.arrival import ArrivalExtractionResult
        from customs_ai.extraction.enums import ExtractionStatus
        from customs_ai.repositories.extraction_models import _encode_value
        if not isinstance(payload, ArrivalExtractionResult):
            payload = ArrivalExtractionResult(arrival_notice=payload,
                status=ExtractionStatus.NEEDS_REVIEW if payload.meta.requires_review else ExtractionStatus.EXTRACTED)
        payload = type(payload).model_validate(payload.model_dump(mode="python"))
        payload.arrival_notice.meta.extraction_id = "AN-" + uuid4().hex
        payload.arrival_notice.meta.source_hash = source_hash
        text = json.dumps({"contract": "arrival-evidence/1", "result": payload.model_dump(mode="json"),
                           "candidate_values": [_encode_value(c.typed_value) for c in payload.candidates]}, ensure_ascii=False)
        with closing(get_connection()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            source = db.execute("SELECT shipment_id,file_hash FROM source_documents WHERE document_id=?", (document_id,)).fetchone()
            if source is None or source["file_hash"] != source_hash:
                raise WorkflowConflict("Evidence source changed.")
            scan = db.execute("SELECT payload_json FROM workflow_evidence WHERE document_id=? AND contract_version=? ORDER BY version DESC LIMIT 1",
                              (document_id, _CO_SCAN_CONTRACT)).fetchone()
            if scan is not None and json.loads(scan["payload_json"]).get("evidence") is not None:
                raise WorkflowConflict("Arrival evidence conflicts with a current C/O scan.")
            version = db.execute("SELECT COALESCE(MAX(version),0)+1 FROM workflow_evidence WHERE document_id=?", (document_id,)).fetchone()[0]
            db.execute("INSERT INTO workflow_evidence VALUES (?,?,?,?,?,?)", (document_id, version, source_hash, "dossier-evidence-1", text, _now()))
            self._event(db, source["shipment_id"], "ARRIVAL_EVIDENCE_EXTRACTED", "local-extractor", document_id)

    def get_evidence(self, document_id):
        result = self.get_evidence_result(document_id)
        return result.arrival_notice.model_dump(mode="json") if result else None

    def get_evidence_result(self, document_id):
        from customs_ai.extraction.arrival import ArrivalExtractionResult
        from customs_ai.domain.dossier import ArrivalNotice
        from customs_ai.extraction.enums import ExtractionStatus
        from customs_ai.repositories.extraction_models import _decode_value, _unique_object, _reject_constant
        with closing(get_connection()) as db:
            row = db.execute("SELECT * FROM workflow_evidence WHERE document_id=? AND contract_version<>? ORDER BY version DESC LIMIT 1",
                             (document_id, _CO_SCAN_CONTRACT)).fetchone()
        if not row:
            return None
        data = json.loads(row["payload_json"], object_pairs_hook=_unique_object, parse_constant=_reject_constant)
        if "contract" not in data:
            return ArrivalExtractionResult(arrival_notice=ArrivalNotice.model_validate(data), status=ExtractionStatus.NEEDS_REVIEW)
        if set(data) != {"contract", "result", "candidate_values"} or data["contract"] != "arrival-evidence/1":
            raise ValueError("Unsupported Arrival evidence contract.")
        if len(data["result"]["candidates"]) != len(data["candidate_values"]):
            raise ValueError("Invalid Arrival candidate serialization.")
        for candidate, tag in zip(data["result"]["candidates"], data["candidate_values"]):
            candidate["typed_value"] = _decode_value(tag)
        result = ArrivalExtractionResult.model_validate(data["result"])
        if result.arrival_notice.meta.document_id != document_id or result.arrival_notice.meta.source_hash != row["source_hash"]:
            raise ValueError("Arrival evidence source differs from its stored identity.")
        return result

    def get_co_scan(self, document_id):
        from customs_ai.extraction.co_scan import CoScanResult

        with closing(get_connection()) as db:
            row = db.execute("SELECT * FROM workflow_evidence WHERE document_id=? AND contract_version=? ORDER BY version DESC LIMIT 1",
                             (document_id, _CO_SCAN_CONTRACT)).fetchone()
        if row is None:
            return None
        result = CoScanResult.model_validate_json(row["payload_json"])
        if (result.document_id != document_id or result.source_hash != row["source_hash"] or not result.snapshot_id
                or result.evidence and (result.evidence.kind != "CERTIFICATE_OF_ORIGIN"
                    or result.evidence.meta.document_id != document_id
                    or result.evidence.meta.source_hash != result.source_hash
                    or result.evidence.meta.shipment_scope != result.shipment_id
                    or result.evidence.meta.extraction_id != result.snapshot_id)):
            raise ValueError("C/O scan evidence differs from its stored identity.")
        return result

    def save_co_scan(self, result, *, expected_snapshot_id):
        from customs_ai.extraction.co_scan import CoScanResult

        result = CoScanResult.model_validate(result.model_dump(mode="python"))
        result.snapshot_id = "CO-" + uuid4().hex
        if result.evidence:
            result.evidence.meta.extraction_id = result.snapshot_id
        payload = result.model_dump_json()
        with closing(get_connection()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            source = db.execute("SELECT shipment_id,file_hash,detected_document_type FROM source_documents WHERE document_id=?",
                                (result.document_id,)).fetchone()
            prior = db.execute("SELECT payload_json FROM workflow_evidence WHERE document_id=? AND contract_version=? ORDER BY version DESC LIMIT 1",
                               (result.document_id, _CO_SCAN_CONTRACT)).fetchone()
            latest = CoScanResult.model_validate_json(prior["payload_json"]).snapshot_id if prior else None
            if latest != expected_snapshot_id:
                raise WorkflowConflict("C/O scan changed while reading; reload current evidence.")
            other = db.execute("SELECT 1 FROM workflow_evidence WHERE document_id=? AND contract_version<>? LIMIT 1",
                               (result.document_id, _CO_SCAN_CONTRACT)).fetchone()
            extraction = db.execute("SELECT 1 FROM document_extractions WHERE document_id=? AND is_active=1",
                                    (result.document_id,)).fetchone()
            if (source is None or source["shipment_id"] != result.shipment_id or source["file_hash"] != result.source_hash
                    or source["detected_document_type"] not in {None, "UNKNOWN", "OTHER", "CERTIFICATE_OF_ORIGIN"}
                    or other or extraction):
                raise WorkflowConflict("C/O source or evidence role changed while reading.")
            version = db.execute("SELECT COALESCE(MAX(version),0)+1 FROM workflow_evidence WHERE document_id=?",
                                 (result.document_id,)).fetchone()[0]
            db.execute("INSERT INTO workflow_evidence VALUES (?,?,?,?,?,?)",
                       (result.document_id, version, result.source_hash, _CO_SCAN_CONTRACT, payload, _now()))
            self._event(db, result.shipment_id, "CO_SCAN_READ", "local-extractor", result.document_id)
        return result

    def save_report(self, shipment_id, draft_version, fingerprint, report):
        payload = report.model_dump_json()
        with closing(get_connection()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute("SELECT MAX(version) FROM workflow_drafts WHERE shipment_id=?", (shipment_id,)).fetchone()[0]
            if current != draft_version:
                raise WorkflowConflict("Draft changed while checking.")
            report_id = str(uuid4())
            db.execute("INSERT INTO workflow_reports VALUES (?,?,?,?,?,?)", (report_id, shipment_id, draft_version, fingerprint, payload, _now()))
            self._event(db, shipment_id, "CHECKS_EXECUTED", "local-checker", report_id)
        return report_id

    def report(self, shipment_id, report_id=None):
        self.get(shipment_id)
        with closing(get_connection()) as db:
            if report_id:
                row = db.execute("SELECT * FROM workflow_reports WHERE shipment_id=? AND report_id=?", (shipment_id, report_id)).fetchone()
            else:
                row = db.execute("SELECT * FROM workflow_reports WHERE shipment_id=? ORDER BY created_at DESC LIMIT 1", (shipment_id,)).fetchone()
        if row is None:
            return None
        result = dict(row)
        result["report"] = json.loads(result.pop("payload_json"))
        return result

    def events(self, shipment_id):
        self.get(shipment_id)
        with closing(get_connection()) as db:
            return [dict(row) for row in db.execute("SELECT * FROM workflow_events WHERE shipment_id=? ORDER BY created_at,event_id", (shipment_id,))]

    def authorizations(self, shipment_id):
        with closing(get_connection()) as db:
            return [dict(row) for row in db.execute("SELECT * FROM workflow_exception_authorizations WHERE shipment_id=? ORDER BY created_at,authorization_id", (shipment_id,))]

    def attest_exception(self, shipment_id, expected_version, dossier, exception):
        """Caller must authenticate the reviewer before entering this transaction."""
        payload = dossier.model_dump_json()
        with closing(get_connection()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute("SELECT MAX(version) FROM workflow_drafts WHERE shipment_id=?", (shipment_id,)).fetchone()[0]
            if current != expected_version:
                raise WorkflowConflict("Draft changed before exception acceptance.")
            version = current + 1
            db.execute("INSERT INTO workflow_drafts VALUES (?,?,?,?,?,?)", (shipment_id, version, payload, sha256(payload.encode()).hexdigest(), exception.accepted_by, _now()))
            db.execute("INSERT INTO workflow_exception_authorizations VALUES (?,?,?,?,?,?)", (str(uuid4()), shipment_id, exception.input_hash, exception.model_dump_json(), exception.accepted_by, _now()))
            self._event(db, shipment_id, "EXCEPTION_ACCEPTED", exception.accepted_by, exception.exception_id)
        return self.get_draft(shipment_id)
