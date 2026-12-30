from io import BytesIO

from openpyxl import load_workbook

from customs_ai.application.report_export import build_report_xlsx


def test_excel_export_writes_untrusted_values_as_text_and_preserves_identifiers():
    source = {
        "document_id": "DOC", "extraction_id": "EX", "field_path": "reference", "page": None,
        "sheet": "Source", "cell": "B1", "raw_value": "=1+1", "value": "000012",
        "origin": "EXTRACTED", "source_hash": "a" * 64, "reviewed_by": None,
    }
    check = {
        "finding_key": "synthetic:1", "field_id": "DF-01", "rule_id": "OP-GATE", "lane": "A",
        "status": "ERROR", "critical": True, "declaration_value": "000012", "required_source": "DOC",
        "required_value": "000013", "discrepancy_state": "OPEN", "accepted_exception_id": None,
        "reason": "Difference", "next_action": "Inspect", "source_values": [source],
    }
    saved = {
        "report_id": "R", "draft_version": 1, "stale": False, "effective_readiness": "BLOCK",
        "report": {"created_at": "2026-12-04T00:00:00Z", "declaration_compliance": "BLOCK",
                   "document_reconciliation": "OPEN", "policy_version": "1",
                   "registry_version": "1", "checks": [check]},
    }
    book = load_workbook(BytesIO(build_report_xlsx(saved, filenames={"DOC": "=2+2.xlsx"})), read_only=True)
    sheet = book["Bằng chứng"]
    assert sheet["F2"].value == "=1+1" and sheet["F2"].data_type == "s"
    assert sheet["B2"].value == "=2+2.xlsx" and sheet["B2"].data_type == "s"
    assert sheet["G2"].value == "000012"
    book.close()
