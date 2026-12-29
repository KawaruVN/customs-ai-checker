from io import BytesIO

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
import pytest

import customs_ai.application.co_scan as scan_service
from customs_ai.main import app
from customs_ai.repositories.source_documents import SourceDocumentRepository
from customs_ai.vision.models import ProviderTextResult


def _scan_fixture():
    pages = [Image.new("RGB", (480, 640), "white") for _ in range(2)]
    ImageDraw.Draw(pages[0]).text((50, 80), "SYNTHETIC CERTIFICATE OF ORIGIN - FORM E", fill="black")
    ImageDraw.Draw(pages[1]).text((50, 80), "OVERLEAF NOTES", fill="black")
    buffer = BytesIO()
    pages[0].save(buffer, "PDF", save_all=True, append_images=pages[1:])
    for page in pages:
        page.close()
    return buffer.getvalue()


@pytest.fixture
def scan_case(monkeypatch):
    inputs = {"rapid_reference": "0000456-AB", "change_source": None, "focused_reference": None}

    def reader(name):
        class SyntheticReader:
            def __init__(self):
                self.page = 0

            def process(self, image):
                if name == "Windows OCR" and inputs["focused_reference"] and image.height < 100:
                    return ProviderTextResult(provider=name, text=inputs["focused_reference"])
                self.page += 1
                if name == "Windows OCR" and inputs["change_source"]:
                    inputs["change_source"]()
                reference = inputs["rapid_reference"] if name == "RapidOCR" else "0000456-AB"
                text = (f"Reference No. {reference}\nCERTIFICATE OF ORIGIN\nFORM E\n"
                        "12. Certification\nNOV. 28, 2026" if self.page == 1
                        else "OVERLEAF NOTES\nSynthetic instructions for completing the form.")
                result = ProviderTextResult(provider=name, text=text, confidence=0.95)
                if self.page == 1 and name == "Windows OCR" and inputs["focused_reference"]:
                    result.structured_content = {"references": [{"words": [
                        {"text": "Reference", "bounds": [15, 10, 45, 10]},
                        {"text": "No.", "bounds": [65, 10, 15, 10]},
                        {"text": "0000456-AB", "bounds": [84, 10, 54, 10]},
                    ]}]}
                return result

            def process_line(self, image):
                assert name == "RapidOCR" and image.height < 100 and image.width > image.height
                return ProviderTextResult(provider=name, text=inputs["focused_reference"], confidence=0.96)
        return SyntheticReader

    monkeypatch.setattr(scan_service, "WindowsOcrProvider", reader("Windows OCR"))
    monkeypatch.setattr(scan_service, "RapidOcrProvider", reader("RapidOCR"))
    with TestClient(app) as client:
        shipment = client.post("/v1/shipments", json={"title": "Synthetic Form E", "mode": "SEA"}).json()["shipment_id"]
        source = _scan_fixture()
        response = client.post(f"/shipments/{shipment}/documents", files={"file": ("synthetic.pdf", source, "application/pdf")})
        assert response.status_code == 201
        yield client, shipment, response.json()["document_id"], inputs


def test_quick_co_is_opt_in_and_does_not_store_ocr(scan_case):
    client, shipment, doc, _ = scan_case
    files = {"co": ("scan.pdf", _scan_fixture(), "application/pdf")}
    first = client.post("/quick-check", files=files).json()["files"][0]
    assert first["review"] and first["scan"]
    after = client.post("/quick-check?ocr=true", files=files).json()["files"][0]
    assert after["review"] and "0000456-AB" in after["summary"]
    assert not client.get(f"/v1/shipments/{shipment}/documents/{doc}/evidence").json().get("co_scan")


def test_scan_persists_verified_evidence_and_conflicting_reread_invalidates_prior_draft(scan_case):
    client, shipment, document_id, inputs = scan_case
    base = f"/v1/shipments/{shipment}"
    endpoint = f"{base}/documents/{document_id}"
    initial = client.post(endpoint + "/co-scan")
    assert initial.status_code == 200, initial.text
    result = initial.json()
    assert result["status"] == "EXTRACTED"
    assert result["issue_date"]["normalized_value"] == "2026-11-28"
    assert result["certificate_pages"] == [1] and result["overleaf_pages"] == [2]
    assert result["evidence"]["references"][0]["normalized_value"] == "0000456-AB"
    assert client.get(endpoint + "/evidence").json()["co_scan"] == result
    candidate = client.get(base + "/draft/candidate").json()
    assert candidate["supporting_documents"] == [result["evidence"]]
    assert client.post(base + "/process").json()["candidate"]["supporting_documents"] == [result["evidence"]]
    body = {"actor": "operator", "expected_version": 0, "dossier": candidate}
    assert client.put(base + "/draft", json=body).status_code == 200
    body["expected_version"] = 1
    body["dossier"]["supporting_documents"][0]["references"][0]["normalized_value"] = "FORGED"
    assert client.put(base + "/draft", json=body).status_code == 422

    inputs["rapid_reference"] = "0000457-AB"
    reread = client.post(endpoint + "/co-scan").json()
    assert reread["snapshot_id"] != result["snapshot_id"]
    assert reread["status"] == "NEEDS_REVIEW" and reread["evidence"]["references"] == []
    assert "CO_REFERENCE_CONFLICT" in reread["issues"]
    assert client.post(base + "/checks").status_code == 422
    assert client.get(base + "/draft").json()["version"] == 1


def test_co_scan_refuses_cross_shipment_and_changed_source_without_storing_evidence(scan_case):
    client, shipment, document_id, inputs = scan_case
    other = client.post("/v1/shipments", json={"title": "Other", "mode": "AIR"}).json()["shipment_id"]
    assert client.post(f"/v1/shipments/{other}/documents/{document_id}/co-scan").status_code == 404
    source = SourceDocumentRepository().get_by_document_id(document_id)

    def change_source():
        with open(source.stored_path, "ab") as handle:
            handle.write(b"synthetic change")

    inputs["change_source"] = change_source
    endpoint = f"/v1/shipments/{shipment}/documents/{document_id}"
    assert client.post(endpoint + "/co-scan").status_code == 409
    from customs_ai.repositories.workflow import WorkflowRepository
    assert WorkflowRepository().get_co_scan(document_id) is None


def test_scanned_reference_focused_reread_reaches_persisted_dossier(scan_case):
    client, shipment, document_id, inputs = scan_case
    inputs["rapid_reference"] = inputs["focused_reference"] = "0000457-AB"
    base = f"/v1/shipments/{shipment}/documents/{document_id}"
    response = client.post(base + "/co-scan")
    assert response.status_code == 200, response.text
    scan = response.json()
    assert scan["status"] == "EXTRACTED" and scan["overleaf_pages"] == [2]
    reference, = scan["evidence"]["references"]
    assert reference["raw_value"] == "0000457-AB"
    assert reference["extraction_method"] == "cross_verified_form_e_reference_region"
    assert client.get(base + "/evidence").json()["co_scan"] == scan
