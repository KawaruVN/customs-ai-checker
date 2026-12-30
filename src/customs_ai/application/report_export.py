"""Export a saved report without executing spreadsheet content from sources."""

from collections import Counter
from io import BytesIO
import json

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell


def _text(value):
    if value is None:
        return ""
    if not isinstance(value, str):
        value = json.dumps(value, ensure_ascii=False, separators=(", ", ": "))
    text = "".join(
        character if character in "\t\n\r" or 0x20 <= ord(character) <= 0xD7FF
        or 0xE000 <= ord(character) <= 0xFFFD or ord(character) >= 0x10000 else "\ufffd"
        for character in value
    )
    suffix = " [truncated in Excel. See JSON export.]"
    if len(text) > 32767:
        text = text[:32767 - len(suffix)] + suffix
    return text


def _append(sheet, values):
    cells = []
    for value in values:
        cell = WriteOnlyCell(sheet, value=_text(value))
        # Raw document text, IDs, and high-precision decimals stay text, including
        # values that look like formulas or exceed Excel's numeric precision.
        cell.data_type = "s"
        cells.append(cell)
    sheet.append(cells)


def build_report_xlsx(saved, *, filenames):
    report = saved["report"]
    book = Workbook(write_only=True)
    summary = book.create_sheet("Tổng quan")
    checks = book.create_sheet("Kiểm tra")
    evidence = book.create_sheet("Bằng chứng")
    for sheet in (summary, checks, evidence):
        sheet.freeze_panes = "A2"
    _append(summary, ("Trường", "Giá trị"))
    for label, value in (
        ("Báo cáo", saved["report_id"]),
        ("Bản lưu hồ sơ", saved["draft_version"]),
        ("Thời điểm kiểm tra UTC", report["created_at"]),
        ("Tình trạng báo cáo", "CŨ — CẦN KIỂM TRA LẠI" if saved["stale"] else "HIỆN HÀNH"),
        ("Sẵn sàng hiện tại", saved["effective_readiness"]),
        ("Tuân thủ khi kiểm tra", report["declaration_compliance"]),
        ("Đối soát khi kiểm tra", report["document_reconciliation"]),
        ("Chính sách", report["policy_version"]),
        ("Phiên bản bộ quy tắc", report["registry_version"]),
    ):
        _append(summary, (label, value))
    for status, count in sorted(Counter(row["status"] for row in report["checks"]).items()):
        _append(summary, (status, count))
    for note in report.get("limitations", []):
        _append(summary, ("Giới hạn", note))

    _append(checks, ("Phát hiện", "Trường", "Quy tắc", "Nhóm", "Kết quả", "Trọng yếu",
                     "Giá trị khai", "Nguồn bắt buộc", "Giá trị bắt buộc", "Sai lệch",
                     "Ngoại lệ", "Lý do", "Việc cần làm", "Tính toán"))
    _append(evidence, ("Phát hiện", "Tên tệp", "Mã chứng từ", "Mã bản trích xuất", "Trường",
                       "Dữ liệu gốc", "Giá trị", "Xuất xứ", "Trang", "Sheet", "Ô",
                       "SHA-256 nguồn", "Người xác nhận"))
    for row in report["checks"]:
        _append(checks, (row["finding_key"], row["field_id"], row["rule_id"], row["lane"],
                         row["status"], row["critical"], row["declaration_value"], row["required_source"],
                         row["required_value"], row["discrepancy_state"], row["accepted_exception_id"],
                         row["reason"], row["next_action"], row.get("calculation")))
        for source in row["source_values"]:
            _append(evidence, (row["finding_key"], filenames.get(source["document_id"]), source["document_id"],
                               source["extraction_id"], source["field_path"], source["raw_value"], source["value"],
                               source["origin"], source["page"], source["sheet"], source["cell"],
                               source["source_hash"], source["reviewed_by"]))
    buffer = BytesIO()
    book.save(buffer)
    return buffer.getvalue()
