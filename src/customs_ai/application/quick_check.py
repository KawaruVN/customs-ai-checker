"""One temporary batch, user-selected readers. No saved evidence or readiness verdict."""

from collections import Counter
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from customs_ai.application.co_scan import scan_snapshot
from customs_ai.application.declaration_preview import declaration_layout, preview_declaration
from customs_ai.application.invoice_extraction import InvoiceExtractionService
from customs_ai.application.packing_extraction import PackingExtractionService
from customs_ai.application.quick_text import arrival_blocks, describe, local_readers, scan_blocks
from customs_ai.application.transport_extraction import TransportExtractionService
from customs_ai.classification.document_purpose import DocumentPurpose, document_purpose, visible_text
from customs_ai.classification.enums import DocumentType
from customs_ai.extraction.arrival import extract_arrival_notice
from customs_ai.extraction.enums import ExtractionStatus
from customs_ai.extraction.mapper import parse_decimal
from customs_ai.extraction.supporting import read_supporting_evidence
from customs_ai.extraction.transport_safety import exact_transport_kind
from customs_ai.extraction.workflow_evidence import explicit_bill_hierarchy, read_weight_unit
from customs_ai.ingestion.errors import IngestionError
from customs_ai.ingestion.validator import normalize_extension, validate_client_mime, validate_content_signature
from customs_ai.matching.core import match_items
from customs_ai.normalization.core import exact_product, exact_sum, normalize_currency, normalize_unit, weight_in_kg
from customs_ai.parsers.models import ParsedPdfDocument
from customs_ai.parsers.pdf import read_native_layout
from customs_ai.parsers.router import ParserRouter
from customs_ai.parsers.word_preview import word_blocks
from customs_ai.config import settings
from customs_ai.repositories.source_documents import SourceDocumentRepository

SLOTS = {"invoice": "Invoice", "packing": "Packing List", "bill": "Vận đơn",
         "arrival": "Thông báo hàng đến", "co": "C/O", "declaration": "Tờ khai"}
_LABELS = {"quantity": "số lượng", "item_value": "trị giá", "description": "mô tả",
           "unit": "đơn vị", "origin": "xuất xứ", "hs_code": "mã HS", "currency": "tiền tệ"}


def _value(field):
    return field.normalized_value if field is not None else None


def _source(field):
    if field is None:
        return "chưa xác định"
    where = f"trang {field.page}" if field.page else f"{field.sheet}!{field.cell}"
    return f"{field.raw_value} ({where})"


def _invoice_math(invoice, notes, checks):
    verified = 0
    incomplete = 0
    for i, item in enumerate(invoice.items, 1):
        qty, price, amount = map(_value, (item.quantity, item.unit_price, item.amount))
        if None in (qty, price, amount):
            incomplete += 1
            continue
        if exact_product(qty, price) != amount:
            notes.append(f"Invoice dòng đọc thứ {i}: {_source(item.quantity)} × {_source(item.unit_price)} "
                         f"khác {_source(item.amount)}. Kiểm tra làm tròn hoặc chiết khấu.")
        else:
            verified += 1
    if verified:
        checks.append(f"Invoice có {verified}/{len(invoice.items)} dòng khớp số lượng × đơn giá.")
    if incomplete:
        notes.append(f"Invoice có {incomplete} dòng chưa đủ số lượng, đơn giá hoặc thành tiền để kiểm tra.")
    if not invoice.items or any(_value(item.amount) is None for item in invoice.items):
        notes.append("Chưa đọc đủ thành tiền để cộng các dòng Invoice.")
        return
    total = exact_sum(_value(item.amount) for item in invoice.items)
    if total == _value(invoice.total_amount):
        checks.append(f"Tổng các dòng Invoice bằng tổng ghi trên hóa đơn {_source(invoice.total_amount)}.")
    else:
        notes.append(f"Cộng các dòng Invoice được {total}. Tổng ghi trên hóa đơn {_source(invoice.total_amount)}. "
                     "Kiểm tra phí, giảm giá và phạm vi cộng.")


def _packing(invoice, packing, notes, checks):
    refs = packing.invoice_references
    if not _value(invoice.invoice_number) or len(refs) != 1 or _value(refs[0]) != _value(invoice.invoice_number):
        notes.append(f"Chưa ghép được Invoice {_source(invoice.invoice_number)} với Packing List "
                     f"({', '.join(map(_source, refs)) or 'thiếu số tham chiếu'}). Kiểm tra đúng lô.")
        return
    checks.append(f"Số Invoice {_source(invoice.invoice_number)} trùng tham chiếu Packing List {_source(refs[0])}.")
    links = match_items(invoice.items, packing.items)
    pairs = [link for link in links if link.packing_index is not None]
    if not pairs or len(pairs) != len(invoice.items) or len(pairs) != len(packing.items):
        notes.append(f"Chỉ ghép được {len(pairs)} cặp trên {len(invoice.items)} dòng Invoice và "
                     f"{len(packing.items)} dòng Packing List. Kiểm tra mã trùng và dòng tách/gộp.")
    matched = 0
    for link in pairs:
        a, b = invoice.items[link.invoice_index], packing.items[link.packing_index]
        unit = normalize_unit(_value(a.unit))
        if (unit and unit == normalize_unit(_value(b.unit)) and _value(a.quantity) is not None
                and _value(a.quantity) == _value(b.quantity)):
            matched += 1
        else:
            notes.append(f"Mã {_value(a.item_code) or _value(a.description)} · Kiểm tra số lượng và đơn vị. "
                         f"Invoice {_source(a.quantity)} {_source(a.unit)}, Packing {_source(b.quantity)} {_source(b.unit)}.")
    if matched:
        checks.append(f"{matched} cặp dòng Invoice và Packing List khớp số lượng và đơn vị.")


def _transport(bill, arrival, notes, checks):
    doc, unit = bill
    if not _value(doc.document_number) or _value(doc.document_number) != _value(arrival.bill_number):
        notes.append(f"Chưa ghép được vận đơn {_source(doc.document_number)} với AN {_source(arrival.bill_number)}.")
        return
    checks.append(f"Số vận đơn {_source(doc.document_number)} trùng AN {_source(arrival.bill_number)}.")
    kg = weight_in_kg(_value(doc.gross_weight), _value(unit))
    other = weight_in_kg(_value(arrival.gross_weight), _value(arrival.weight_unit))
    if kg is None or other is None:
        notes.append("Chưa xác định đủ trọng lượng cả bì và đơn vị trên vận đơn và AN.")
    elif kg != other:
        notes.append(f"Lệch trọng lượng cả bì · Vận đơn {_source(doc.gross_weight)} {_source(unit)}, "
                     f"AN {_source(arrival.gross_weight)} {_source(arrival.weight_unit)}.")
    else:
        checks.append(f"Vận đơn và AN cùng ghi trọng lượng cả bì quy đổi {kg} kg.")
    package = normalize_unit(_value(doc.package_type))
    if not package or package != normalize_unit(_value(arrival.package_type)) or _value(doc.package_count) is None:
        notes.append("Kiểm tra số kiện và loại kiện trên vận đơn và AN trước khi so sánh.")
    elif _value(doc.package_count) != _value(arrival.actual_pieces):
        notes.append(f"Kiểm tra số kiện · Vận đơn {_source(doc.package_count)}, AN {_source(arrival.actual_pieces)}.")
    else:
        checks.append(f"Vận đơn và AN cùng ghi {_value(doc.package_count)} {package}.")


def _declaration(documents, invoice, notes, checks):
    try:
        result = preview_declaration(documents)
    except ValueError:
        notes.append("Không ghép được bảng kê và bản in. Kiểm tra mẫu ECUS, số dòng và phiên bản.")
        return
    items = result["items"]
    checks.append(f"Đọc được {len(items)} dòng tờ khai. Chưa xác nhận liên kết với lô.")
    for issue in result["conflicts"] + result["warnings"]:
        line, key = issue["line"], issue["field"]
        if line is None:
            notes.append("Tờ khai có nhiều loại tiền. Chưa cộng trị giá.")
            continue
        cells = items[line - 1][key]["sources"]
        detail = " / ".join(f"{s['raw']} ({s['sheet']}!{s['cell']})" for s in cells)
        notes.append(f"Tờ khai dòng {line} · Kiểm tra {_LABELS.get(key, key)}: {detail}.")
    if result["conflicts"] or result["warnings"]:
        return
    currency = normalize_currency(items[0]["currency"]["value"])
    if not currency:
        notes.append("Chưa xác định tiền tệ trên tờ khai.")
        return
    total = exact_sum(Decimal(item["item_value"]["value"]) for item in items)
    checks.append(f"Tổng trị giá các dòng tờ khai {total} {currency}.")
    if invoice:
        if currency != normalize_currency(_value(invoice.currency)) or _value(invoice.total_amount) is None:
            notes.append("Chưa đủ tổng tiền cùng loại tiền để so Invoice và tờ khai.")
        elif total != _value(invoice.total_amount):
            notes.append(f"Tờ khai cộng được {total} {currency}, Invoice ghi {_source(invoice.total_amount)} "
                         f"{currency}. Xác nhận cùng lô và phạm vi trị giá.")
        else:
            checks.append("Tổng tờ khai bằng tổng Invoice. Chưa đối chiếu từng mặt hàng giữa hai bên.")
    return total, currency


def _review_links(rows, counts, declared, notes):
    # Display tentative comparisons separately. Never use them as canonical evidence.
    def unique(role, key):
        if counts[role] != 1:
            return None
        values = [f["raw"] for row in rows if row["slot"] == role and not row.get("incomplete")
                  for f in row.get("fields", []) if f["key"] == key]
        if key == "bill":
            values = [v.replace(" ", "") if v.replace(" ", "").isdigit() else v for v in values]
        return values[0] if len(set(values)) == 1 else None

    bill, arrival = unique("bill", "bill"), unique("arrival", "bill")
    if bill and arrival:
        if bill == arrival:
            notes.append(f"Số vận đơn đọc thử trùng AN ({arrival}). Xác minh lại trên bản gốc.")
        else:
            notes.append(f"Số vận đơn đọc thử {bill} khác AN {arrival}. Kiểm tra ảnh và phiên bản.")
    if arrival and arrival == unique("invoice", "bill"):
        weights = []
        for role in ("invoice", "arrival"):
            raw = unique(role, "weight") or ""
            match = re.fullmatch(r"([\d.,]+)\s*([a-zA-Z]+)", raw)
            if match:
                weights.append(weight_in_kg(parse_decimal(match[1]), match[2]))
        if len(weights) == 2 and None not in weights and weights[0] != weights[1]:
            notes.append(f"Cần kiểm tra trọng lượng cả bì của cùng số vận đơn. Invoice đọc thử "
                         f"{unique('invoice', 'weight')}, AN {unique('arrival', 'weight')}. "
                         "Đối chiếu phạm vi đóng gói và bản gốc trước khi sửa.")
    amount = unique("invoice", "amount")
    if declared and amount:
        total, currency = declared
        parts = amount.upper().split()
        if len(parts) == 2 and parts.count(currency) == 1:
            parts.remove(currency)
            number = parse_decimal(parts[0])
            if number is not None:
                relation = "bằng" if number == total else "khác"
                notes.append(f"Trị giá đọc thử {amount} {relation} tổng tờ khai {total} {currency}. "
                             "Xác minh loại hóa đơn, cùng lô và số tiền trên bản gốc.")


def _read(role, document, data, invoice_reader, mode, ocr):
    """The slot selects a reader. Contradictory content never silently changes roles."""
    pdf = isinstance(document, ParsedPdfDocument)
    if role == "co" and pdf and invoice_reader._safe_pdf(document) is None:
        if not ocr:
            return None, "C/O scan chưa đọc. Chọn đọc thêm bằng OCR trên máy."
        scan = scan_snapshot(data, document, "preview")
        if scan.evidence and scan.evidence.references:
            return None, f"C/O scan · {_source(scan.evidence.references[0])}. Đối chiếu lại ảnh gốc."
        return None, "OCR chưa xác minh được số C/O Form E. Kiểm tra ảnh gốc."

    # This gate is transport-specific. It explicitly labels invoices/packing as unsupported.
    purpose = document_purpose(visible_text(document)) if role in {"bill", "arrival"} else None
    layout = declaration_layout(document)
    mismatch = "Nội dung không phù hợp hoặc chưa đủ dấu hiệu. Kiểm tra lại ô đã chọn."
    if role == "declaration":
        if not layout or purpose:
            return None, "Cần bảng kê hàng hoặc bản in tờ khai nhập khẩu ECUS dạng Excel."
        return document, "Bảng kê hàng" if layout == "GOODS_LIST" else "Bản in tờ khai"
    if layout or purpose == DocumentPurpose.UNSUPPORTED_OR_MIXED:
        return None, "Mẫu hỗn hợp, ngoài phạm vi hoặc đặt nhầm ô."
    if role == "bill":
        kind = exact_transport_kind(document)
        if not kind:
            return None, "Chưa xác định B/L hoặc AWB. Kiểm tra tiêu đề vận đơn."
        result = TransportExtractionService(invoice_reader.repository)._assemble(document, kind)
        bill = result.transport_document
        mode = "AIR" if kind == DocumentType.AIR_WAYBILL else "SEA"
        if explicit_bill_hierarchy(document):
            return None, "Cần xác minh phạm vi vận đơn House/Master."
        value = (bill, read_weight_unit(document, bill.gross_weight), mode)
        summary = f"{mode} · Số {_source(bill.document_number)} · Cả bì {_source(bill.gross_weight)}"
    elif role == "arrival":
        if purpose != DocumentPurpose.ARRIVAL_NOTICE:
            return None, mismatch
        result = extract_arrival_notice(document, mode=mode)
        value = result.arrival_notice
        summary = f"Vận đơn {_source(value.bill_number)} · Cả bì {_source(value.gross_weight)}"
    elif role == "co":
        evidence = read_supporting_evidence(document, source_hash=sha256(data).hexdigest(), shipment_id="preview")
        if not evidence or evidence.kind != "CERTIFICATE_OF_ORIGIN" or not evidence.references:
            return None, "Chưa đọc được số C/O. Kiểm tra tiêu đề và số tham chiếu."
        return evidence, f"Số {_source(evidence.references[0])} · Chỉ đọc tham chiếu, chưa đánh giá ưu đãi."
    else:
        classification = invoice_reader.classifier.classify(invoice_reader._classification_context(document))
        expected = DocumentType.COMMERCIAL_INVOICE if role == "invoice" else DocumentType.PACKING_LIST
        if classification.document_type not in {expected, DocumentType.UNKNOWN, DocumentType.OTHER}:
            return None, mismatch
        if role == "invoice":
            result = invoice_reader._assemble(document, read_native_layout(data, document.page_count) if pdf else None)
            value = result.invoice
            summary = (f"Số {_source(value.invoice_number)} · {len(value.items)} dòng · "
                       f"Tổng {_source(value.total_amount)} {_value(value.currency) or ''}")
        else:
            result = PackingExtractionService(invoice_reader.repository)._assemble(document)
            value = result.packing_list
            summary = f"{len(value.items)} dòng · Số kiện {_source(value.package_count)} · Cả bì {_source(value.gross_weight)}"
        if (classification.document_type != expected or classification.confidence < invoice_reader.classification_threshold
                or not any(e.target_document_type == expected for e in classification.evidence)):
            return None, f"Chưa xác minh loại chứng từ. Đọc thử theo ô đã chọn: {summary}"
    if result.status != ExtractionStatus.EXTRACTED:
        return None, f"Cần đối chiếu bản gốc, chưa dùng để so sánh. {summary}"
    return value, summary


def preview(files, *, ocr=False):
    counts = Counter(role for role, _ in files)
    notes, checks, rows = [], [], []
    seen, usable, declarations = set(), {}, []
    reader = InvoiceExtractionService(SourceDocumentRepository())
    providers = local_readers()
    available_pages = settings.vision.max_visual_pages
    for role, count in counts.items():
        if count > 1 and role not in {"declaration", "co"}:
            notes.append(f"{SLOTS[role]} có {count} tệp. Giữ một bản để đối chiếu chéo, chưa tự gộp số liệu.")
    # Read AN independently. Only the formal reader requires a single, grounded mode.
    for index, (role, upload) in enumerate(sorted(files, key=lambda pair: pair[0] == "arrival"), 1):
        name = Path(upload.filename or "").name
        row = {"slot": role, "name": name, "review": True}
        rows.append(row)
        try:
            ext = normalize_extension(name)
            validate_client_mime(upload.content_type, ext)
            data = upload.file.read()
            digest = sha256(data).digest()
            if digest in seen:
                row["summary"] = "Trùng nội dung tệp khác. Kiểm tra lại các ô."
                continue
            if role == "declaration" and ext not in {".xls", ".xlsx"}:
                row["summary"] = "Ô tờ khai nhận bảng kê hoặc bản in ECUS dạng Excel."
                continue
            with TemporaryDirectory() as folder:
                path = Path(folder) / ("input" + ext)
                path.write_bytes(data)
                validate_content_signature(path, ext)
                if ext == ".docx":
                    describe(row, word_blocks(path), "Word · Cần xác minh")
                    seen.add(digest)
                    continue
                document = ParserRouter().get_parser(ext).parse(f"preview-{index}", path)
            bill = usable.get("bill")
            pdf = isinstance(document, ParsedPdfDocument)
            if pdf and role != "co" and reader._safe_pdf(document) is None:
                if not 1 <= document.page_count <= available_pages:
                    row["summary"] = "Vượt giới hạn OCR của lượt này. Hãy tách tệp hoặc giảm số trang."
                    continue
                available_pages -= document.page_count
                describe(row, scan_blocks(document, data, providers), "OCR · Cần xác minh")
                seen.add(digest)
                continue
            if role == "arrival" and not bill:
                if document_purpose(visible_text(document)) != DocumentPurpose.ARRIVAL_NOTICE:
                    row["summary"] = "Chưa xác định được tiêu đề thông báo hàng đến. Kiểm tra lại ô AN."
                    continue
                describe(row, arrival_blocks(document), "AN · Chưa xác minh vận đơn")
                seen.add(digest)
                continue
            value, row["summary"] = _read(role, document, data, reader, bill[2] if bill else None, ocr)
            if value is None:
                if role == "arrival" and document_purpose(visible_text(document)) == DocumentPurpose.ARRIVAL_NOTICE:
                    describe(row, arrival_blocks(document), "AN · Cần xác minh nguồn và đơn vị")
                if role == "co" and not ocr and isinstance(document, ParsedPdfDocument) and reader._safe_pdf(document) is None:
                    row["scan"] = True
                continue
            seen.add(digest)
            row["review"] = False
            if role == "declaration":
                declarations.append(value)
            elif counts[role] == 1:
                usable[role] = value
        except IngestionError:
            row["summary"] = "Tệp rỗng, sai định dạng hoặc nội dung không khớp phần mở rộng."
        except Exception:
            # Keep independent documents usable. Never expose local paths or parser payloads.
            row["summary"] = "Không đọc được tệp. Kiểm tra định dạng, mật khẩu hoặc giới hạn số trang."

    invoice = usable.get("invoice")
    if invoice:
        _invoice_math(invoice, notes, checks)
        if "packing" in usable:
            _packing(invoice, usable["packing"], notes, checks)
    if "arrival" in usable and "bill" in usable:
        _transport(usable["bill"][:2], usable["arrival"], notes, checks)
    declared = None
    if declarations:
        if len(declarations) != counts["declaration"]:
            notes.append("Có tệp tờ khai chưa đọc được. Chưa đối chiếu các dòng.")
        else:
            declared = _declaration(declarations, invoice, notes, checks)
    _review_links(rows, counts, declared, notes)
    missing = [SLOTS[key] for key in ("invoice", "packing", "bill", "arrival") if not counts[key]]
    return {"scope": "PREVIEW_ONLY", "files": rows, "notes": notes, "checks": checks, "missing": missing}
