"""Review-only observations from scans, Word or a standalone arrival notice.

No canonical fields are synthesized. Keep literal values, conflicts and positions
separate from verified evidence even when identifiers happen to agree.
"""
import re

from customs_ai.parsers.workbook_safety import is_formula, sheet_grid
from customs_ai.vision.errors import VisionError
from customs_ai.vision.evaluator import TextQualityEvaluator
from customs_ai.vision.providers.rapidocr import RapidOcrProvider
from customs_ai.vision.providers.windows_ocr import WindowsOcrProvider
from customs_ai.vision.renderer import PdfRenderer

_BILL = r"(?:[HM]?AWB|[HM]?B/L|Air\s?way\s?bill|Bill of Lading|Waybill)(?:\s*(?:No\.?|Number|#))?|Số vận đơn"
_LABELS = {
    "bill": ("Vận đơn", _BILL),
    "number": ("Số hóa đơn", r"(?:Invoice|Inv)\s*(?:No\.?|Number|#)|Số hóa đơn"),
    "date": ("Ngày hóa đơn", r"Invoice Date|Ngày hóa đơn"),
    "amount": ("Trị giá", r"Total Invoice Amount|Invoice Total|Total Amount|Grand Total|Tổng trị giá"),
    "pieces": ("Số kiện", r"Total Pieces?|Actual Pieces|No\.? of Pieces|Total Packages|Số kiện(?: thực tế)?"),
    "weight": ("Cả bì", r"(?:Total )?Gross Weight|Trọng lượng (?:gộp|cả bì)"),
    "arrival": ("Ngày đến", r"(?:Actual )?Arrival Date|Ngày đến(?: thực tế)?"),
    "eta": ("Dự kiến đến", r"ETA|Estimated Arrival Date|Ngày đến dự kiến"),
    "flight": ("Chuyến bay", r"Flight(?: No\.?| Number)?|Số chuyến bay"),
    "vessel": ("Tên tàu", r"Vessel(?: Name)?|Tên tàu"),
    "voyage": ("Chuyến tàu", r"Voyage(?: No\.?)?|Số chuyến tàu"),
    "co": ("Số C/O", r"Reference No\.?|Certificate No\.?|Số C/O"),
}
_KEYS = {
    "invoice": ("number", "date", "amount", "bill", "weight"),
    "packing": ("number", "pieces", "weight"),
    "bill": ("bill", "pieces", "weight", "flight", "vessel", "voyage"),
    "arrival": ("bill", "pieces", "weight", "arrival", "eta", "flight", "vessel", "voyage"),
    "co": ("co",),
}
_PATTERNS = {key: re.compile(rf"(?:{label})(?:\s*[:：]\s*|\s+)(.+)", re.I)
             for key, (_, label) in _LABELS.items()}
_BARE = re.compile("(?:" + "|".join(label for _, label in _LABELS.values()) + r")\s*[:：]?", re.I)


def _positioned_lines(result):
    """Pair a standalone label with the nearest box to its right on the same baseline."""
    boxes = result.structured_content.get("lines") if isinstance(result.structured_content, dict) else None
    if not boxes or len(boxes) > 1500:
        return result.text
    lines = []
    for box in boxes:
        text = box["text"].strip()
        if _BARE.fullmatch(text):
            x, y, width, height = box["bounds"]
            nearby = []
            for other in boxes:
                left, top, _, h = other["bounds"]
                gap = left - x - width
                if 0 <= gap <= 15 * height and abs(top + h/2 - y - height/2) <= min(height, h) * .55:
                    nearby.append((gap, other["text"].strip()))
            if nearby:
                _, value = min(nearby)
                if not _BARE.fullmatch(value) and not value.endswith(":"):
                    text += " " + value
        lines.append(text)
    return "\n".join(lines)


def scan_blocks(document, data, providers):
    quality = TextQualityEvaluator()
    renderer = PdfRenderer()
    for page in document.pages:
        if quality.evaluate_native_text(page.text):
            yield f"trang {page.page}", page.text
            continue
        text = ""
        try:
            with renderer.render_page(data, page.page - 1, max_side=3000) as image:
                for provider in providers:
                    try:
                        result = provider.process(image)
                    except VisionError:
                        continue
                    if quality.evaluate_provider_result(result.text, result.confidence):
                        text = _positioned_lines(result)
                        break
        except VisionError:
            pass
        yield f"OCR trang {page.page}", text


def local_readers():
    return WindowsOcrProvider(), RapidOcrProvider()


def _literal(key, raw):
    if key in {"bill", "number", "co"}:
        if raw.upper().rstrip(".") in {"NO", "NUMBER", "DATE", "AMOUNT", "VALUE", "TOTAL"}:
            return False
        return re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9./_-]{1,60}|[0-9][0-9 ]{4,30}", raw)
    if key in {"date", "arrival", "eta"}:
        return re.fullmatch(r"\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}", raw)
    if key == "amount":
        return re.fullmatch(r"(?:[A-Z]{3}\s*)?[0-9][\d., ]*(?:\s*[A-Z]{3})?", raw, re.I)
    if key == "weight":
        return re.fullmatch(r"\d[\d.,]*\s*(?:kg[s]?|g|t|lb[s]?)?", raw, re.I)
    if key == "pieces":
        return re.fullmatch(r"\d+\s*(?:kiện|pcs|pieces?|ctns?|packages?)?", raw, re.I)
    return 0 < len(raw) <= 60 and not raw.startswith("=")


def arrival_blocks(document):
    if document.file_type == "pdf":
        for page in document.pages:
            yield f"trang {page.page}", page.text
        return
    for sheet in document.sheets:
        if sheet.state != "visible":
            continue
        grid, merges, hidden = sheet_grid(sheet)
        for (r, c), cell in grid.items():
            if r in sheet.hidden_rows or c in hidden or is_formula(cell) or not isinstance(cell.raw_value, str):
                continue
            if any(l <= c <= right and top <= r <= bottom for l, top, right, bottom in merges):
                continue
            text = cell.raw_value.strip()
            other = grid.get((r, c + 1))
            if (_BARE.fullmatch(text) and other and c + 1 not in hidden and not is_formula(other)
                    and other.raw_value is not None
                    and not any(l <= c+1 <= right and top <= r <= bottom for l, top, right, bottom in merges)):
                yield f"{sheet.name}!{other.coordinate}", f"{text} {other.raw_value}"
            elif any(_PATTERNS[key].fullmatch(text) for key in _KEYS["arrival"]):
                yield f"{sheet.name}!{cell.coordinate}", text


def describe(row, blocks, origin):
    """Small, bounded local excerpts for checking OCR and unrecognized templates."""
    fields, excerpts, missing = [], [], []
    remaining = 24000
    observed = set()
    proforma = False
    for location, text in blocks:
        if not text.strip():
            if location.startswith("OCR"):
                missing.append(location)
            continue
        if remaining > 0 and len(excerpts) < 100:
            excerpts.append({"source": location, "text": text[:remaining]})
            remaining -= len(text)
        for line in text.splitlines():
            line = " ".join(line.split())
            if not line or len(line) > 180:
                continue
            if re.fullmatch("PRO[ -]?FORMA INVOICE", line, re.I):
                proforma = True
            for key in _KEYS[row["slot"]]:
                m = _PATTERNS[key].fullmatch(line)
                if not m:
                    continue
                raw = m[1].strip()
                token = raw
                if key == "bill" and raw.replace(" ", "").isdigit():
                    token = raw.replace(" ", "")
                if key == "pieces":
                    token = re.sub(r"\s*kiện$", "", raw, flags=re.I)
                if not _literal(key, raw) or (key, token) in observed:
                    continue
                observed.add((key, token))
                if len(fields) < 40:
                    fields.append({"key": key, "label": _LABELS[key][0], "raw": raw, "source": location})
    row.update(fields=fields, excerpts=excerpts, incomplete=bool(missing) or len(observed) > len(fields))
    prefix = "Proforma Invoice · " if proforma else ""
    summary = " · ".join(f"{f['label']} {f['raw']} ({f['source']})" for f in fields[:8])
    if not summary:
        summary = ("Đã đọc chữ nhưng chưa nhận ra nhãn. Mở phần văn bản để kiểm tra." if excerpts
                   else "Chưa đọc được chữ. Kiểm tra ảnh gốc hoặc định dạng tệp.")
    if missing:
        summary += " Chưa đọc được: " + ", ".join(missing) + "."
    if len(observed) > len(fields):
        summary += " Quá nhiều giá trị. Chưa đối chiếu tệp này."
    row["heading"] = prefix + origin
    row["summary"] = f"{row['heading']} · {summary}"
