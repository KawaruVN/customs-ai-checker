"""The six slots are user intent, never a trusted classification or a saved dossier."""
from io import BytesIO
import runpy
from pathlib import Path

from fastapi.testclient import TestClient
from openpyxl import load_workbook
import pytest

from customs_ai.main import app
from customs_ai.config import settings

security = runpy.run_path(str(Path(__file__).with_name("test_v1_security.py")))
declaration = runpy.run_path(str(Path(__file__).with_name("test_declaration_preview.py")))


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def batch(client):
    *_, files = security["native_dossier"](client, transport_gross="999")
    return list(zip(("invoice", "packing", "bill", "arrival"),
                    zip(("1.xlsx", "2.xlsx", "3.pdf", "4.pdf"), files.values())))


def edit(file, **cells):
    name, data = file
    book = load_workbook(BytesIO(data))
    for key, value in cells.items():
        book.active[key] = value
    buf = BytesIO()
    book.save(buf)
    return name, buf.getvalue()


def test_slot_comparison_without_draft_or_save(client, batch):
    before = client.get("/v1/shipments?summary=true").json()
    response = client.post("/quick-check", files=batch[::-1])
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    result = response.json()
    assert result["scope"] == "PREVIEW_ONLY" and "readiness" not in result
    assert not any(r["review"] for r in result["files"]), result
    assert any("000INV" in s and "B2" in s and "B3" in s for s in result["checks"])
    assert any("1 cặp" in s for s in result["checks"])
    assert any("999" in s and "113.00" in s and "trang 1" in s for s in result["notes"]), result
    assert not result["missing"]
    assert before == client.get("/v1/shipments?summary=true").json()


def test_zero_and_arithmetic_are_grounded(client, batch):
    invoice = edit(batch[0][1], D11="0")
    result = client.post("/quick-check", files=[("invoice", invoice), batch[1]]).json()
    assert any("D11" in n and "G11" in n and "0" in n for n in result["notes"]), result
    assert any("D11" in n and "C10" in n for n in result["notes"])
    assert "Thông báo hàng đến" in result["missing"]


def test_wrong_slots_duplicates_corrupt_file_and_batch_isolation(client, batch):
    files = [("packing", batch[0][1]), ("bill", batch[3][1]), ("invoice", ("bad.xlsx", b"bad"))]
    result = client.post("/quick-check", files=files).json()
    assert all(r["review"] for r in result["files"]) and not result["checks"]
    result = client.post("/quick-check", files=[batch[0], batch[0], batch[1]]).json()
    assert "Trùng" in result["files"][1]["summary"]
    assert result["notes"] and not result["checks"]
    alone = client.post("/quick-check", files=[batch[1]]).json()
    assert "Invoice" in alone["missing"] and not alone["checks"]


def test_no_cross_check_on_unlinked_reference_or_formula(client, batch):
    for file in (edit(batch[1][1], B3="INV"), edit(batch[1][1], C10="=1+1")):
        report = client.post("/quick-check", files=[batch[0], ("packing", file)]).json()
        assert not any("cặp" in s for s in report["checks"])
        assert report["notes"] or report["files"][1]["review"]


def test_declaration_pair_ambiguous_number_keeps_both_coordinates(client):
    files = [("declaration", ("g.xls", declaration["goods"]())),
             ("declaration", ("p.xlsx", declaration["printed"]()))]
    report = client.post("/quick-check", files=files).json()
    assert any("I15" in n and "G2" in n and "1.200" in n for n in report["notes"]), report
    assert not any("Tổng trị giá" in n for n in report["checks"])


def test_slot_boundary(client, monkeypatch):
    assert client.post("/quick-check", files={"other": ("a.pdf", b"x")}).status_code == 400
    assert client.post("/quick-check", headers={"Origin": "https://example.com"}).status_code == 403
    monkeypatch.setattr(settings, "max_upload_size_mb", 1)
    assert client.post("/quick-check", files={"bill": ("a.pdf", bytes(1024**2+1))}).status_code == 413
    assert client.post("/quick-check", files={"bill": ("a.pdf", bytes(2*1024**2))}).status_code == 413
