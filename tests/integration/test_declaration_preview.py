"""Native synthetic spreadsheets, reviewed separately from source evidence."""
from decimal import Decimal
from io import BytesIO

from fastapi.testclient import TestClient
from openpyxl import Workbook
import pytest

from customs_ai.ingestion.validator import SUPPORTED_EXTENSIONS
from customs_ai.main import app
from customs_ai.repositories.source_documents import SourceDocumentRepository


def goods(value=1200, *, duplicate=False):
    xlwt = pytest.importorskip("xlwt")
    book = xlwt.Workbook()
    sheet = book.add_sheet("Lines")
    labels = ["STT", "Tên hàng (mô tả chi tiết)", "Mã HS", "Xuất xứ", "Lượng", "Đơn vị tính",
              "Trị giá hóa đơn", "Mã tiền đơn giá"]
    row = ["01", "Item ABC", "00001234", "CN", 0, "PCS", value, "USD"]
    for index, cells in enumerate([labels, row] + ([row] if duplicate else [])):
        for column, cell in enumerate(cells):
            sheet.write(index, column, cell)
    buf = BytesIO()
    book.save(buf)
    return buf.getvalue()


def printed(value="1.200", *, hidden=False, count=1, second_number="000010"):
    book = Workbook()
    sheet = book.active
    data = {"A1": "Tờ khai hàng hóa nhập khẩu", "C2": "Số tờ khai", "E2": "000010",
            "C3": "Số tờ khai", "E3": second_number,
            "X5": "Tổng số dòng hàng của tờ khai", "AF5": count, "C8": "<01>",
            "C9": "Mã số hàng hóa", "G9": "00001234", "C10": "Mô tả hàng hóa", "G10": "Item ABC",
            "S13": "Số lượng (1)", "V13": 0, "AE13": "PCS", "C15": "Trị giá hóa đơn",
            "I15": value, "S15": "Đơn giá hóa đơn", "AC15": "USD", "S20": "Nước xuất xứ", "X20": "CN"}
    for key, raw in data.items():
        sheet[key] = raw
    if hidden:
        sheet.column_dimensions.group("H", "J", hidden=True)
    buf = BytesIO()
    book.save(buf)
    return buf.getvalue()


@pytest.fixture
def case():
    with TestClient(app) as client:
        sid = client.post("/v1/shipments", json={"title": "Synthetic", "mode": "AIR"}).json()["shipment_id"]
        base = "/v1/shipments/" + sid

        def upload(content, ext=".xlsx"):
            response = client.post(f"/shipments/{sid}/documents",
                                   files={"file": ("sheet" + ext, content, SUPPORTED_EXTENSIONS[ext])})
            assert response.status_code == 201
            return response.json()["document_id"]

        yield client, base, upload


def test_preview_preserves_zero_identifiers_coordinates_and_never_writes_draft(case):
    client, base, upload = case
    ids = [upload(printed()), upload(goods(), ".xls")]
    process = client.post(base + "/process").json()
    assert {row["kind"] for row in process["outcomes"]} == {"GOODS_LIST", "PRINTED_DECLARATION"}
    assert all(row["status"] == "NEEDS_REVIEW" for row in process["outcomes"])
    result = client.post(base + "/declaration-preview", json={"document_ids": ids})
    assert result.status_code == 200 and result.headers["cache-control"] == "no-store"
    data = result.json()
    assert data["warnings"] == [{"line": 1, "field": "item_value"}] and not data["conflicts"]
    item, = data["items"]
    assert Decimal(item["quantity"]["value"]) == 0 and item["hs_code"]["value"] == "00001234"
    assert item["line_reference"]["value"] == "01"
    assert Decimal(item["item_value"]["value"]) == 1200
    assert [(s["sheet"], s["cell"], s["raw"]) for s in item["item_value"]["sources"]] == [
        ("Sheet", "I15", "1.200"), ("Lines", "G2", "1200.0")]
    assert client.get(base + "/draft").json()["version"] == 0


@pytest.mark.parametrize("other", [None, 52, "1200"])
def test_ambiguous_print_requires_consistent_native_number(case, other):
    client, base, upload = case
    ids = [upload(printed())]
    if other is not None:
        ids.append(upload(goods(other), ".xls"))
    data = client.post(base + "/declaration-preview", json={"document_ids": ids}).json()
    assert data["conflicts"] == [{"line": 1, "field": "item_value"}]


@pytest.mark.parametrize("options", [{"value": "=2*600"}, {"count": 2}, {"hidden": True}, {"second_number": "000011"}])
def test_reject_unsafe_or_incomplete_printed_form(case, options):
    client, base, upload = case
    file_id = upload(printed(**options))
    assert client.post(base + "/declaration-preview", json={"document_ids": [file_id]}).status_code == 422


def test_reject_duplicate_lines_mixed_shipments_and_changed_bytes(case):
    from customs_ai.application.paths import resolve_source_path
    client, base, upload = case
    url = base + "/declaration-preview"
    invalid = upload(goods(duplicate=True), ".xls")
    assert client.post(url, json={"document_ids": [invalid]}).status_code == 422
    file_id = upload(printed("1200"))
    body = {"document_ids": [file_id]}
    other = client.post("/v1/shipments", json={"title": "Other", "mode": "SEA"}).json()["shipment_id"]
    assert client.post(f"/v1/shipments/{other}/declaration-preview", json=body).status_code == 404
    assert client.post(url, json={"document_ids": [file_id, file_id]}).status_code == 422
    source = SourceDocumentRepository().get_by_document_id(file_id)
    resolve_source_path(source.stored_path).write_bytes(b"changed")
    assert client.post(url, json=body).status_code == 409


def test_changed_draft_cannot_be_checked_or_exported_as_another_version(case):
    client, base, _ = case
    draft = client.get(base + "/draft").json()
    result = client.put(base + "/draft", json={"actor": "tester", "expected_version": 0, "dossier": draft["dossier"]})
    assert result.status_code == 200
    assert client.post(base + "/checks?expected_version=1").status_code == 200
    assert client.post(base + "/checks?expected_version=2").status_code == 409
    for suffix in ("/report", "/export", "/export.xlsx"):
        assert client.get(base + suffix + "?expected_version=2").status_code == 409
