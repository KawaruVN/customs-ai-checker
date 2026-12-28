"""Review-only previews for Vietnamese goods lists and printed import declarations."""

from collections import defaultdict
from decimal import Decimal
import re

from customs_ai.classification.text_utils import normalize_text
from customs_ai.extraction.mapper import parse_decimal
from customs_ai.parsers.models import ParsedWorkbook
from customs_ai.parsers.workbook_safety import is_formula, sheet_grid


_COLUMNS = {
    "line_reference": "STT", "description": "Tên hàng (mô tả chi tiết)", "hs_code": "Mã HS",
    "origin": "Xuất xứ", "quantity": "Lượng", "unit": "Đơn vị tính",
    "item_value": "Trị giá hóa đơn", "currency": "Mã tiền đơn giá",
}
_LABELS = {normalize_text(label): key for key, label in _COLUMNS.items()}
_PRINT_TITLE = re.compile(r"tờ khai hàng hóa nhập khẩu(?: \([^)]*\))?")
_LINE = re.compile(r"<([0-9]{1,5})>")


def declaration_layout(document):
    if not isinstance(document, ParsedWorkbook):
        return None
    for sheet in document.sheets:
        if sheet.state != "visible":
            continue
        labels = {normalize_text(cell.raw_value) for cell in sheet.cells
                  if isinstance(cell.raw_value, str) and not is_formula(cell)}
        if _LABELS.keys() <= labels:
            return "GOODS_LIST"
        if "số tờ khai" in labels and any(_PRINT_TITLE.fullmatch(label) for label in labels):
            return "PRINTED_DECLARATION"
    return None


def _number(value):
    if type(value) is float:
        value = Decimal(str(value))
    return parse_decimal(value)


def _read_sheet(sheet, layout):
    grid, _, hidden = sheet_grid(sheet)
    if hidden or sheet.hidden_rows or any(is_formula(cell) or cell.data_type in {"error", "e"} for cell in sheet.cells):
        raise ValueError("Review hidden, formula or error cells before import.")
    rows = defaultdict(dict)
    for (row, column), cell in grid.items():
        if cell.raw_value is not None and str(cell.raw_value).strip():
            rows[row][column] = cell

    def label(row, col):
        cell = grid.get((row, col))
        return normalize_text(str(cell.raw_value)) if cell else ""

    if layout == "GOODS_LIST":
        header = min(rows)
        columns = {}
        for col in rows[header]:
            key = _LABELS.get(label(header, col))
            if key:
                if key in columns:
                    raise ValueError("Duplicate header.")
                columns[key] = col
        if columns.keys() != _COLUMNS.keys():
            raise ValueError("Unsupported goods list.")
        for row in sorted(rows):
            if row > header:
                yield {key: rows[row].get(col) for key, col in columns.items()}
        return

    counts = [grid.get((row, col + 8)) for row, col in grid if label(row, col) == "tổng số dòng hàng của tờ khai"]
    numbers = [grid.get((row, col + 2)) for row, col in grid if label(row, col) == "số tờ khai"]
    if (not numbers or any(c is None or c.raw_value is None or not str(c.raw_value).strip() for c in numbers)
            or len({str(c.raw_value).strip() for c in numbers}) != 1):
        raise ValueError("Missing or mixed declaration identities.")
    starts = [(row, col) for row, col in sorted(grid) if _LINE.fullmatch(label(row, col))]
    if len(counts) != 1 or counts[0] is None or _number(counts[0].raw_value) != len(starts):
        raise ValueError("Printed item count mismatch.")
    for row, col in starts:
        # Offsets are relative to an explicit <NN> line marker and independently checked labels.
        anchors = [(1, 0, "mã số hàng hóa"), (2, 0, "mô tả hàng hóa"), (5, 16, "số lượng (1)"),
                   (7, 0, "trị giá hóa đơn"), (7, 16, "đơn giá hóa đơn"), (12, 16, "nước xuất xứ")]
        if any(label(row + dr, col + dc) != text for dr, dc, text in anchors):
            raise ValueError("Unrecognized printed item layout.")
        positions = {"line_reference": (0, 0), "hs_code": (1, 4), "description": (2, 4),
                     "quantity": (5, 19), "unit": (5, 28), "item_value": (7, 6),
                     "currency": (7, 26), "origin": (12, 21)}
        yield {key: grid.get((row + dr, col + dc)) for key, (dr, dc) in positions.items()}


def preview_declaration(documents):
    """Compare the declared ordinals, retaining original identifiers and raw cells."""
    sources = {}
    observations = defaultdict(list)
    line_sets = []
    for document in documents:
        layout = declaration_layout(document)
        if not layout or layout in sources:
            raise ValueError("Choose one workbook per supported layout.")
        sources[layout] = document.document_id
        seen = set()
        visible = [sheet for sheet in document.sheets if sheet.state == "visible" and sheet.cells]
        if len(visible) != 1:
            raise ValueError("Expected one visible declaration sheet.")
        sheet, = visible
        for cells in _read_sheet(sheet, layout):
            if any(cell is None or cell.raw_value is None for cell in cells.values()):
                raise ValueError("Incomplete declaration line.")
            raw_line = str(cells["line_reference"].raw_value).strip()
            if layout == "PRINTED_DECLARATION":
                raw_line = _LINE.fullmatch(raw_line).group(1)
            if not re.fullmatch(r"[0-9]{1,5}", raw_line) or int(raw_line) <= 0 or int(raw_line) in seen:
                raise ValueError("Invalid or duplicate line.")
            ordinal = int(raw_line)
            seen.add(ordinal)
            for key, cell in cells.items():
                raw = cell.raw_value
                value = str(raw).strip()
                if key == "line_reference":
                    value = raw_line
                elif key in {"quantity", "item_value"}:
                    value = _number(raw)
                elif type(raw) is not str:
                    raise ValueError("Expected literal text.")
                ambiguous = (value is None and layout == "PRINTED_DECLARATION"
                             and re.fullmatch(r"[0-9]{1,3}[.,][0-9]{3}", str(raw).strip()))
                if not ambiguous and not value and value != 0:
                    raise ValueError("Missing or ambiguous declaration value.")
                observations[ordinal, key].append({
                    "layout": layout, "sheet": sheet.name, "cell": cell.coordinate, "raw": str(raw),
                    "value": str(value) if value is not None else None,
                    "numeric_cell": type(raw) in (int, float, Decimal),
                })
        if not seen or seen != set(range(1, len(seen) + 1)):
            raise ValueError("Non-contiguous declaration lines.")
        line_sets.append(seen)
    if not line_sets or any(lines != line_sets[0] for lines in line_sets):
        raise ValueError("Inconsistent declaration line sets.")

    items = []
    conflicts = []
    warnings = []
    currencies = set()
    for ordinal in sorted(line_sets[0]):
        fields = {}
        for key in _COLUMNS:
            entries = observations[ordinal, key]
            values = {item["value"] for item in entries if item["value"] is not None}
            if key in {"quantity", "item_value"}:
                values = {Decimal(text) for text in values}
                for item in entries:
                    if item["value"] is not None:
                        continue
                    # Never infer the separator. Only offer an independent native numeric
                    # cell for explicit review if it fits one of the two interpretations.
                    raw = item["raw"].strip().replace(",", ".")
                    possible = {Decimal(raw), Decimal(raw.replace(".", ""))}
                    if not any(entry["numeric_cell"] for entry in entries) or not values <= possible:
                        conflicts.append({"line": ordinal, "field": key})
                    else:
                        warnings.append({"line": ordinal, "field": key})
            if key != "line_reference" and len(values) > 1:
                conflicts.append({"line": ordinal, "field": key})
            if key == "currency":
                currencies.update(values)
            preferred = next((item for item in entries if item["layout"] == "GOODS_LIST"), entries[0])
            fields[key] = {"value": preferred["value"], "sources": entries}
        items.append(fields)
    if len(currencies) != 1:
        conflicts.append({"line": None, "field": "currency"})
    return {"documents": sources, "items": items, "conflicts": conflicts, "warnings": warnings}
