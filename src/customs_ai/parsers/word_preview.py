"""Read visible body paragraphs and table cells from an already validated DOCX."""

from xml.etree import ElementTree
from zipfile import ZipFile

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_SKIP = {W + name for name in ("del", "moveFrom", "fldSimple", "drawing", "object", "pict")}
_LIMIT = 8 * 1024 * 1024


def _paragraph(p):
    parts = []
    for run in p.findall(W + "r"):
        if any(run.find(W + "rPr/" + W + style) is not None for style in ("vanish", "webHidden")):
            # Omitting a hidden digit could turn an identifier into another one.
            return ""
        for child in run:
            if child.tag == W + "t":
                parts.append(child.text or "")
            elif child.tag in {W + "br", W + "cr"}:
                parts.append("\n")
            elif child.tag == W + "tab":
                parts.append("\t")
    return "".join(parts).strip()


def word_blocks(path):
    """Yield source labels, never fictitious Word page numbers. No external relationships."""
    with ZipFile(path) as archive:
        info = archive.getinfo("word/document.xml")
        if info.file_size > _LIMIT or any(n.lower().endswith("vbaproject.bin") for n in archive.namelist()):
            raise ValueError("Unsupported Word payload")
        xml = archive.read(info).decode("utf-8-sig")
    if "<!DOCTYPE" in xml or "\x00" in xml:
        raise ValueError("Unsupported Word XML")
    root = ElementTree.fromstring(xml)
    body = root.find(W + "body")
    if root.tag != W + "document" or body is None:
        raise ValueError("Invalid Word document")
    # Fields may span paragraphs. Never interpret a field instruction or its cached result.
    if any(node.tag in {W+"fldChar", W+"instrText"} for node in body.iter()):
        raise ValueError("Word fields require review")
    paragraph = table = 0
    for block in body:
        if block.tag == W + "p":
            paragraph += 1
            if not any(n.tag in _SKIP for n in block.iter()):
                yield f"đoạn {paragraph}", _paragraph(block)
        elif block.tag == W + "tbl":
            table += 1
            for i, row in enumerate(block.findall(W + "tr"), 1):
                if any(n.tag in _SKIP for n in row.iter()):
                    continue
                cells = [" ".join(_paragraph(p) for p in cell.findall(W + "p"))
                         for cell in row.findall(W + "tc")]
                yield f"bảng {table}, dòng {i}", "\t".join(cells)
