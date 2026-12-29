"""Real local API/dossier workflows; no production documents or network calls."""

from io import BytesIO
from pathlib import Path
from datetime import date
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from customs_ai.domain.dossier import DeclarationDraft
from customs_ai.application.declaration_intake import manual_field
from customs_ai.main import app
from customs_ai.repositories.source_documents import SourceDocumentRepository


def native_pdf(lines):
    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"), NameObject("/BaseFont"): NameObject("/Helvetica")})
    page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})})
    commands = ["BT /F1 10 Tf 40 750 Td"]
    for index, line in enumerate(lines):
        if index:
            commands.append("0 -16 Td")
        escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        commands.append("(" + escaped + ") Tj")
    commands.append("ET")
    stream = DecodedStreamObject()
    stream.set_data("\n".join(commands).encode("ascii"))
    page[NameObject("/Contents")] = writer._add_object(stream)
    buffer = BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


AN = ["ARRIVAL NOTICE", "AWB NO: 000009", "ACTUAL PIECES: 10", "GROSS WEIGHT: 113.00", "WEIGHT UNIT: KG", "FLIGHT NO: XX123", "ACTUAL ARRIVAL DATE: 2026-12-03"]


@pytest.fixture
def client():
    with TestClient(app) as value:
        yield value


def create(client, mode="AIR", title="Synthetic dossier"):
    response = client.post("/v1/shipments", json={"title": title, "mode": mode})
    assert response.status_code == 201, response.text
    return response.json()["shipment_id"]


def upload(client, shipment, lines=AN, filename="synthetic.pdf"):
    data = native_pdf(lines)
    response = client.post(f"/shipments/{shipment}/documents", files={"file": (filename, data, "application/pdf")})
    assert response.status_code in (200, 201), response.text
    return response.json()["document_id"], data


def save(client, shipment, dossier, version=0, actor="local-reviewer"):
    return client.put(f"/v1/shipments/{shipment}/draft", json={"expected_version": version, "actor": actor, "dossier": dossier})


def candidate(client, shipment):
    response = client.get(f"/v1/shipments/{shipment}/draft")
    assert response.status_code == 200, response.text
    return response.json()["dossier"]


@pytest.mark.parametrize("mode", ["SEA", "AIR"])
def test_create_list_and_get_shipment_keep_explicit_mode(client, mode):
    shipment = create(client, mode)
    assert client.get(f"/v1/shipments/{shipment}").json()["mode"] == mode
    assert shipment in {row["shipment_id"] for row in client.get("/v1/shipments").json()}
    assert client.get("/v1/shipments/UNKNOWN").status_code == 404


def test_invalid_mode_and_empty_title_are_rejected(client):
    assert client.post("/v1/shipments", json={"title": "Synthetic", "mode": "ROAD"}).status_code == 422
    assert client.post("/v1/shipments", json={"title": "", "mode": "AIR"}).status_code == 422


def test_excluded_source_can_be_reopened_for_review_without_changing_saved_draft(client):
    shipment = create(client)
    document_id, _ = upload(client, shipment)
    path = f"/v1/shipments/{shipment}"
    processed = client.post(path + "/process").json()["candidate"]
    processed["arrival_notices"] = []
    processed["excluded_documents"][document_id] = "Revision held aside for source review"
    saved = save(client, shipment, processed)
    assert saved.status_code == 200
    fresh = client.get(path + "/draft/candidate").json()["arrival_notices"]
    assert len(fresh) == 1 and fresh[0]["meta"]["document_id"] == document_id
    assert fresh[0]["meta"]["active_confirmed"] is False
    current = client.get(path + "/draft").json()
    assert current["version"] == 1 and document_id in current["dossier"]["excluded_documents"]


def test_optional_operator_authentication_binds_saved_draft_identity(client, monkeypatch):
    from json import dumps

    token = "synthetic-test-operator-credential-" + "7" * 32
    monkeypatch.setenv("CHECKER_OPERATOR_TOKENS", dumps({"Authenticated operator": token}))
    shipment = create(client)
    draft = candidate(client, shipment)
    draft["declaration"] = DeclarationDraft(actor="forged-declaration-name").model_dump(mode="json")
    url = f"/v1/shipments/{shipment}/draft"
    body = {"expected_version": 0, "actor": "forged-local-name", "dossier": draft}
    assert client.put(url, json=body).status_code == 403
    response = client.put(url, json=body, headers={"Authorization": "Bearer " + token})
    assert response.status_code == 200
    stored = response.json()
    assert stored["actor"] == stored["dossier"]["declaration"]["actor"] == "Authenticated operator"
    assert token not in response.text
    monkeypatch.setenv("CHECKER_OPERATOR_TOKENS", "malformed")
    assert client.put(url, json={**body, "expected_version": 1}).status_code == 403


def test_real_an_upload_with_awb_reference_is_stored_as_an_not_transport(client):
    shipment = create(client)
    doc_id, original = upload(client, shipment, filename="misleading-awb.pdf")
    response = client.post(f"/v1/shipments/{shipment}/process")
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["outcomes"][0]["kind"] == "ARRIVAL_NOTICE"
    assert result["candidate"]["transports"] == []
    an = result["candidate"]["arrival_notices"][0]
    assert an["meta"]["document_id"] == doc_id
    assert an["meta"]["active_confirmed"] is False
    assert an["gross_weight"]["normalized_value"] == "113.00"
    assert an["gross_weight"]["page"] == 1
    assert an["actual_arrival"]["normalized_value"] == "2026-12-03"
    source = SourceDocumentRepository().get_by_document_id(doc_id)
    assert Path(source.stored_path).read_bytes() == original
    documents = client.get(f"/v1/shipments/{shipment}/documents").json()
    assert len(documents) == 1 and "stored_path" not in documents[0]
    assert save(client, shipment, result["candidate"]).status_code == 200


@pytest.mark.parametrize("lines,kind,key", [
    (["COMMERCIAL INVOICE", "INVOICE NO: 000123", "INVOICE DATE: 2026-12-03", "SELLER: Synthetic Seller", "BUYER: Synthetic Buyer", "TOTAL AMOUNT: 100.00", "CURRENCY: USD"], "COMMERCIAL_INVOICE", "invoices"),
    (["PACKING LIST", "PACKING LIST NO: 000123", "TOTAL PACKAGES: 10", "GROSS WEIGHT: 113.00", "NET WEIGHT: 100.00", "SELLER: Synthetic Seller"], "PACKING_LIST", "packing_lists"),
    (["AIR WAYBILL", "AWB NO: 000009", "SHIPPER: Synthetic Shipper", "CONSIGNEE: Synthetic Consignee", "GROSS WEIGHT: 108.00", "NO. OF PIECES: 10", "FLIGHT NO: XX123"], "AIR_WAYBILL", "transports"),
])
def test_native_source_families_process_through_existing_production_services(client, lines, kind, key):
    shipment = create(client)
    upload(client, shipment, lines)
    response = client.post(f"/v1/shipments/{shipment}/process")
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["outcomes"][0].get("kind") == kind, result
    assert result["outcomes"][0].get("persisted") is True, result
    assert len(result["candidate"][key]) == 1


def test_draft_history_and_compare_and_swap_preserve_prior_versions(client):
    shipment = create(client)
    draft = candidate(client, shipment)
    draft["declaration"] = DeclarationDraft(actor="first-user", bill_number=manual_field("000009")).model_dump(mode="json")
    first = save(client, shipment, draft)
    assert first.status_code == 200 and first.json()["version"] == 1
    assert save(client, shipment, draft).status_code == 409
    draft["declaration"]["bill_number"]["normalized_value"] = "000010"
    draft["declaration"]["version"] = 2
    corrected = save(client, shipment, draft, version=1, actor="second-user")
    assert corrected.status_code == 200 and corrected.json()["version"] == 2
    history = client.get(f"/v1/shipments/{shipment}/history").json()
    assert [item["version"] for item in history["drafts"]] == [1, 2]
    assert history["drafts"][0]["payload_hash"] != history["drafts"][1]["payload_hash"]
    assert any(event["action"] == "DRAFT_CORRECTED" for event in history["events"])


def test_incomplete_dossier_checks_block_and_correction_invalidates_old_report(client):
    shipment = create(client)
    draft = candidate(client, shipment)
    assert client.post(f"/v1/shipments/{shipment}/checks").status_code == 409
    assert save(client, shipment, draft).status_code == 200
    checked = client.post(f"/v1/shipments/{shipment}/checks")
    assert checked.status_code == 200, checked.text
    assert checked.json()["report"]["readiness"] == "BLOCK"
    report_id = checked.json()["report_id"]
    fresh = client.get(f"/v1/shipments/{shipment}/report").json()
    assert fresh["stale"] is False and fresh["effective_readiness"] == "BLOCK"
    draft["declaration"] = DeclarationDraft(actor="operator").model_dump(mode="json")
    assert save(client, shipment, draft, version=1).status_code == 200
    stale = client.get(f"/v1/shipments/{shipment}/report", params={"report_id": report_id}).json()
    assert stale["stale"] is True and stale["effective_readiness"] == "BLOCK"
    exported = client.get(f"/v1/shipments/{shipment}/export")
    assert exported.status_code == 200
    assert exported.json()["stale"] is True
    assert "attachment" in exported.headers["content-disposition"]


def test_source_byte_change_invalidates_report_and_refuses_old_evidence(client):
    shipment = create(client)
    doc_id, _ = upload(client, shipment)
    processed = client.post(f"/v1/shipments/{shipment}/process").json()
    draft = processed["candidate"]
    assert save(client, shipment, draft).status_code == 200
    checked = client.post(f"/v1/shipments/{shipment}/checks")
    assert checked.status_code == 200, checked.text
    source = SourceDocumentRepository().get_by_document_id(doc_id)
    path = Path(source.stored_path)
    path.write_bytes(path.read_bytes() + b"\n% synthetic changed revision\n")
    stale = client.get(f"/v1/shipments/{shipment}/report").json()
    assert stale["stale"] is True and stale["effective_readiness"] == "BLOCK"
    assert save(client, shipment, draft, version=1).status_code == 409


def test_cross_shipment_document_evidence_cannot_be_reused(client):
    first, second = create(client), create(client)
    upload(client, first)
    draft = client.post(f"/v1/shipments/{first}/process").json()["candidate"]
    draft["scope"] = second
    response = save(client, second, draft)
    assert response.status_code == 422, response.text
    assert candidate(client, second)["arrival_notices"] == []


@pytest.mark.parametrize("mutation", ["raw", "page", "role"])
def test_claimed_extracted_corrections_require_original_value_role_and_location(client, mutation):
    shipment = create(client)
    upload(client, shipment)
    draft = client.post(f"/v1/shipments/{shipment}/process").json()["candidate"]
    an = draft["arrival_notices"][0]
    if mutation == "raw":
        an["gross_weight"]["raw_value"] = "999.00"
    elif mutation == "page":
        an["gross_weight"]["page"] = 9
    else:
        an["chargeable_weight"] = an["gross_weight"]
        an["gross_weight"] = None
    response = save(client, shipment, draft)
    assert response.status_code == 422, response.text
    assert client.get(f"/v1/shipments/{shipment}/draft").json()["version"] == 0


def test_local_ui_escapes_untrusted_titles_via_text_content_and_security_headers(client):
    payload = "<img src=x onerror=alert(1)>"
    create(client, title=payload)
    response = client.get("/")
    assert response.status_code == 200
    assert 'src="/workspace.js"' in response.text and 'href="/workspace.css"' in response.text
    script = client.get("/workspace.js")
    assert "textContent" in script.text and "innerHTML" not in script.text
    assert payload not in script.text and "text/javascript" in script.headers["content-type"]
    assert "text/css" in client.get("/workspace.css").headers["content-type"]
    assert "'unsafe-inline'" not in response.headers["content-security-policy"]
    assert payload not in response.text
    assert "object-src 'none'" in response.headers["content-security-policy"]


def test_workspace_summary_identifies_same_title_without_claiming_readiness(client):
    first, second = create(client), create(client)
    upload(client, first)
    assert save(client, second, candidate(client, second)).status_code == 200
    rows = client.get("/v1/shipments?summary=true").json()
    assert {row["shipment_id"]: (row["files"], row["version"]) for row in rows} == {
        first: (1, 0), second: (0, 1)}
    assert all("readiness" not in row for row in rows)
    assert "files" not in client.get("/v1/shipments").json()[0]


def test_manual_source_review_actor_is_bound_to_saved_correction_actor(client):
    shipment = create(client)
    upload(client, shipment)
    draft = client.post(f"/v1/shipments/{shipment}/process").json()["candidate"]
    meta = draft["arrival_notices"][0]["meta"]
    meta.update(active_confirmed=True, active_evidence="Operator checked source and scope", hierarchy="DIRECT", reviewed_by="forged-reviewer")
    response = save(client, shipment, draft, actor="actual-local-reviewer")
    assert response.status_code == 200, response.text
    stored = response.json()["dossier"]["arrival_notices"][0]["meta"]
    assert stored["reviewed_by"] == "actual-local-reviewer"
    events = client.get(f"/v1/shipments/{shipment}/history").json()["events"]
    assert any(event["actor"] == "actual-local-reviewer" and event["action"] == "DRAFT_CREATED" for event in events)


@pytest.mark.parametrize("change", ["acceptors", "policy"])
def test_current_policy_or_exception_authority_change_invalidates_old_report(client, monkeypatch, change):
    monkeypatch.delenv("CHECKER_AUTHORIZED_ACCEPTORS", raising=False)
    shipment = create(client)
    assert save(client, shipment, candidate(client, shipment)).status_code == 200
    checked = client.post(f"/v1/shipments/{shipment}/checks")
    assert checked.status_code == 200, checked.text
    assert client.get(f"/v1/shipments/{shipment}/report").json()["stale"] is False
    if change == "acceptors":
        monkeypatch.setenv("CHECKER_AUTHORIZED_ACCEPTORS", "new-authorized-operator")
    else:
        import customs_ai.rules.engine as rules
        import customs_ai.checks.engine as checks
        monkeypatch.setattr(rules, "POLICY_VERSION", "OP-AN-DECL:changed-for-regression")
        monkeypatch.setattr(checks, "POLICY_VERSION", "OP-AN-DECL:changed-for-regression")
    result = client.get(f"/v1/shipments/{shipment}/report").json()
    assert result["stale"] is True
    assert result["effective_readiness"] == "BLOCK"


def test_cross_shipment_supporting_document_cannot_be_trusted_by_client_claim(client):
    first, second = create(client), create(client)
    doc_id, _ = upload(client, first)
    source = SourceDocumentRepository().get_by_document_id(doc_id)
    draft = candidate(client, second)
    draft["supporting_documents"] = [{
        "kind": "PERMIT",
        "meta": {"document_id": doc_id, "source_hash": source.file_hash, "shipment_scope": second,
                 "active_confirmed": True, "active_evidence": "Claimed source", "hierarchy": "DIRECT", "reviewed_by": "forged"},
        "references": [manual_field("000001").model_dump(mode="json")],
    }]
    response = save(client, second, draft)
    assert response.status_code == 422, response.text


def test_local_workspace_rejects_untrusted_host_and_cross_origin_writes(client):
    assert client.get("/v1/shipments", headers={"host": "attacker.invalid"}).status_code == 400
    response = client.post("/v1/shipments", json={"title": "Synthetic", "mode": "AIR"}, headers={"origin": "https://attacker.invalid"})
    assert response.status_code == 403


def test_structured_body_limit_counts_chunked_bytes_instead_of_trusting_content_length(client):
    def chunks():
        yield b'{"title":"'
        yield b"A" * 5_000_000
        yield b"A" * 5_000_000
        yield b'","mode":"AIR"}'
    response = client.post("/v1/shipments", content=chunks(), headers={"content-type": "application/json"})
    assert response.status_code == 413


def test_an_three_candidate_conflict_survives_fresh_repository_and_evidence_api_reload(client):
    from customs_ai.repositories.workflow import WorkflowRepository
    shipment = create(client)
    doc_id, _ = upload(client, shipment, ["ARRIVAL NOTICE", "AWB NO: 000009", "GROSS WEIGHT: 113.00", "GROSS WEIGHT: 108.00", "GROSS WEIGHT: 113.00"])
    processed = client.post(f"/v1/shipments/{shipment}/process")
    assert processed.status_code == 200
    evidence = client.get(f"/v1/shipments/{shipment}/documents/{doc_id}/evidence")
    assert evidence.status_code == 200, evidence.text
    arrival = evidence.json()["arrival"]
    assert arrival["status"] == "NEEDS_REVIEW"
    assert arrival["arrival_notice"]["gross_weight"] is None
    assert any(issue["code"] == "CONFLICTING_ARRIVAL_VALUES" for issue in arrival["issues"])
    weights = [item for item in arrival["candidates"] if item["field_path"] == "gross_weight"]
    assert [item["raw_value"] for item in weights] == ["113.00", "108.00", "113.00"]
    stored = WorkflowRepository().get_evidence_result(doc_id)
    assert [item.typed_value for item in stored.candidates if item.field_path == "gross_weight"] == [Decimal("113.00"), Decimal("108.00"), Decimal("113.00")]
    assert all(type(item.typed_value) is Decimal for item in stored.candidates if item.field_path == "gross_weight")
    other = create(client)
    assert client.get(f"/v1/shipments/{other}/documents/{doc_id}/evidence").status_code == 404


def test_an_candidate_decimal_calendar_date_and_numeric_identifier_tags_roundtrip(client):
    from customs_ai.repositories.workflow import WorkflowRepository
    shipment = create(client)
    doc_id, _ = upload(client, shipment, ["ARRIVAL NOTICE", "AWB NO: 000009", "GROSS WEIGHT: 113.0000", "ETA: 2026-12-04"])
    assert client.post(f"/v1/shipments/{shipment}/process").status_code == 200
    restored = WorkflowRepository().get_evidence_result(doc_id)
    values = {item.field_path: item.typed_value for item in restored.candidates}
    assert type(values["bill_number"]) is str and values["bill_number"] == "000009"
    assert type(values["eta"]) is date and values["eta"] == date(2026, 12, 4)
    assert values["gross_weight"].as_tuple() == Decimal("113.0000").as_tuple()
    assert restored.arrival_notice.meta.extraction_id
