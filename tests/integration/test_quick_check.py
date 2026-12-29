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


def word(body, *, macro=False):
    from zipfile import ZipFile
    data = BytesIO()
    xml = ('<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
           f'<w:body>{body}</w:body></w:document>')
    with ZipFile(data, "w") as z:
        z.writestr("word/document.xml", xml)
        if macro:
            z.writestr("word/vbaProject.bin", "test")
    return "input.docx", data.getvalue()


def test_word_paragraph_and_table_preview_without_persistence(client):
    body = ('<w:p><w:r><w:t>Invoice No: 00</w:t></w:r><w:r><w:t>11</w:t></w:r></w:p>'
            '<w:tbl><w:tr><w:tc><w:p><w:r><w:t>Total amount</w:t></w:r></w:p></w:tc>'
            '<w:tc><w:p><w:r><w:t>0.00 USD</w:t></w:r></w:p></w:tc></w:tr></w:tbl>'
            '<w:p><w:r><w:rPr><w:vanish/></w:rPr><w:t>Invoice No: HIDDEN</w:t></w:r></w:p>'
            '<w:del><w:p><w:r><w:t>Invoice No: DELETED</w:t></w:r></w:p></w:del>')
    response = client.post("/quick-check", files={"invoice": word(body)})
    row, = response.json()["files"]
    assert row["review"] and "0011" in row["summary"] and "0.00 USD" in row["summary"]
    assert row["fields"][1]["source"] == "bảng 1, dòng 1"
    assert "HIDDEN" not in response.text and "DELETED" not in response.text
    assert not response.json()["checks"] and not client.get("/v1/shipments?summary=true").json()


@pytest.mark.parametrize("file", [word("<w:p/>", macro=True), ("fake.docx", b"bad"),
                                  word("<w:p><w:r><w:instrText>TEST</w:instrText></w:r></w:p>")])
def test_word_bad_payload_isolated(client, file):
    result = client.post("/quick-check", files={"invoice": file}).json()
    assert result["files"][0]["review"] and "excerpts" not in result["files"][0]


def _blank_pdf(width=2400, count=1):
    from pypdf import PdfWriter
    writer = PdfWriter()
    for _ in range(count):
        writer.add_blank_page(width=width, height=1712)
    data = BytesIO()
    writer.write(data)
    return "scan.pdf", data.getvalue()


def test_scan_and_independent_bilingual_arrival_are_not_trusted(client, monkeypatch):
    from customs_ai.vision.models import ProviderTextResult

    class Local:
        def process(self, image):
            assert max(image.size) <= 3000
            if image.width < 3000:
                lines = ["PROFORMA INVOICE", "AWB No: 0001234", "Total Invoice Amount:", "200.00 USD",
                         "Total Gross Weight: 0.50 kg"]
                boxes = [[0, 0, 80, 10], [0, 20, 110, 10], [0, 40, 100, 10], [130, 41, 80, 10], [0, 60, 150, 10]]
                return ProviderTextResult(provider="local", text="\n".join(lines),
                    structured_content={"lines": [{"text": t, "bounds": b} for t, b in zip(lines, boxes)]})
            return ProviderTextResult(provider="local", text="AWB No.\nAWB No: 000 123 4\nWAYBILL 00 01234")

    monkeypatch.setattr("customs_ai.application.quick_check.local_readers", lambda: [Local()])
    arrival = security["workspace"].native_pdf(
        ["ARRIVAL NOTICE", "Airway bill : 0001234", "Gross Weight: 1.20kg", "Total piece: 1", "Arrival date: 01/02/2026"])
    files = [("arrival", ("an.pdf", arrival)), ("bill", _blank_pdf()), ("invoice", _blank_pdf(600)),
             ("declaration", ("g.xls", declaration["goods"](200)))]
    result = client.post("/quick-check", files=files).json()
    rows = {f["slot"]: f for f in result["files"]}
    assert all(rows[key]["review"] for key in ("invoice", "bill", "arrival"))
    assert "200.00 USD" in rows["invoice"]["summary"] and "OCR trang 1" in rows["invoice"]["summary"]
    assert "01/02/2026" in rows["arrival"]["summary"] and "1.20kg" in rows["arrival"]["summary"]
    assert any("trùng AN" in s for s in result["notes"])
    assert any("0.50 kg" in s and "1.20kg" in s for s in result["notes"])
    assert any("200.00 USD" in s and "tờ khai" in s for s in result["notes"])
    assert all("AN" not in s for s in result["checks"])
    assert "readiness" not in result


def test_an_alone_keeps_zeros_and_omits_billing_weight(client):
    source = security["workspace"].native_pdf(
        ["ARRIVAL NOTICE", "AWB NO: 00001234", "ACTUAL PIECES: 0", "CHARGEABLE WEIGHT: 123 KG"])
    row, = client.post("/quick-check", files={"arrival": ("an.pdf", source)}).json()["files"]
    assert row["review"] and [(f["key"], f["raw"]) for f in row["fields"]] == [("bill", "00001234"), ("pieces", "0")]


def test_ocr_engine_failure_and_page_limit(client, monkeypatch):
    from customs_ai.vision.errors import OcrFailedError

    class Broken:
        def process(self, image):
            raise OcrFailedError()
    monkeypatch.setattr("customs_ai.application.quick_check.local_readers", lambda: [Broken()])
    monkeypatch.setattr(settings.vision, "max_visual_pages", 1)
    files = [("packing", _blank_pdf(count=2)), ("bill", _blank_pdf())]
    result = client.post("/quick-check", files=files).json()
    assert "giới hạn" in result["files"][0]["summary"]
    assert result["files"][1]["incomplete"] and "OCR trang 1" in result["files"][1]["summary"]
    assert not result["checks"]
