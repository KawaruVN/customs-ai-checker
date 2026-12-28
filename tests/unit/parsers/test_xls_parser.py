import hashlib
from struct import pack

import pytest

from customs_ai.parsers.errors import FileCorruptedError
from customs_ai.parsers.excel import XlsParser


xlrd = pytest.importorskip("xlrd")
xlwt = pytest.importorskip("xlwt")


def _build_xls(path):
    workbook = xlwt.Workbook()
    first = workbook.add_sheet("First")
    first.write(0, 0, "Legacy")
    first.write(1, 1, 42.5)
    first.write_merge(3, 3, 0, 2, "Merged")
    second = workbook.add_sheet("Second")
    second.write(0, 0, "测试")
    workbook.save(str(path))


def _cell(sheet, coordinate):
    return next(cell for cell in sheet.cells if cell.coordinate == coordinate)


def test_xls_basic_cells_sheet_order_and_merged_ranges(tmp_path):
    path = tmp_path / "legacy.xls"
    _build_xls(path)

    parsed = XlsParser().parse("DOC-XLS", path)

    assert parsed.file_type == "xls"
    assert parsed.parser_used == "xlrd"
    assert [sheet.name for sheet in parsed.sheets] == ["First", "Second"]
    assert _cell(parsed.sheets[0], "A1").raw_value == "Legacy"
    assert _cell(parsed.sheets[0], "B2").raw_value == 42.5
    assert "A4:C4" in parsed.sheets[0].merged_ranges
    assert [(c.coordinate, c.raw_value) for c in parsed.sheets[0].cells if c.row == 4] == [("A4", "Merged")]
    assert _cell(parsed.sheets[1], "A1").raw_value == "测试"


def test_corrupt_xls_is_rejected(tmp_path):
    path = tmp_path / "bad.xls"
    path.write_bytes(b"not a biff workbook")

    with pytest.raises(FileCorruptedError) as exc:
        XlsParser().parse("DOC-BAD-XLS", path)
    assert exc.value.code == "FILE_CORRUPTED"


def test_xls_source_file_remains_unchanged(tmp_path):
    path = tmp_path / "immutable.xls"
    _build_xls(path)
    before = hashlib.sha256(path.read_bytes()).hexdigest()

    XlsParser().parse("DOC-HASH-XLS", path)

    assert hashlib.sha256(path.read_bytes()).hexdigest() == before


def test_xls_numeric_formula_cache_retains_formula_provenance(tmp_path, monkeypatch):
    from customs_ai.extraction.headers import extract_invoice_headers

    formula_record = xlwt.BIFFRecords.FormulaRecord

    class CalculatedFormula(formula_record):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._rec_data = self._rec_data[:6] + pack("<d", 10.0) + self._rec_data[14:]

    monkeypatch.setattr(xlwt.BIFFRecords, "FormulaRecord", CalculatedFormula)
    workbook = xlwt.Workbook()
    first = workbook.add_sheet("Invoice")
    first.write(0, 0, "COMMERCIAL INVOICE")
    first.write(1, 0, "TOTAL AMOUNT")
    first.write(1, 1, xlwt.Formula("5+5"))
    second = workbook.add_sheet("Ordinary")
    second.write(1, 1, 10.0)
    path = tmp_path / "cached.xls"
    workbook.save(str(path))
    original = path.read_bytes()

    parsed = XlsParser().parse("SYNTHETIC-XLS", path)
    cached = _cell(parsed.sheets[0], "B2")
    assert cached.is_formula and cached.data_type == "f" and cached.displayed_value is None
    assert not _cell(parsed.sheets[1], "B2").is_formula
    result = extract_invoice_headers(parsed)
    assert result.invoice.total_amount is None
    assert any(issue.code == "UNRESOLVED_FORMULA_FIELD" for issue in result.issues)
    assert path.read_bytes() == original
