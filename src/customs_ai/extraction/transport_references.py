"""Independently grounded container/seal lists; no positional pairing."""

import re

from customs_ai.domain.enums import ValueOrigin
from customs_ai.domain.schema import CanonicalField, TransportDocument
from customs_ai.extraction.packing_headers import _Observation
from customs_ai.extraction.models import ExtractionCandidate
from customs_ai.extraction.transport_headers import DeterministicTransportHeaderExtractor, issue
from customs_ai.parsers.models import ParsedWorkbook


def iso6346_valid(token):
    text = re.sub(r"[ -]", "", token).upper()
    if not re.fullmatch(r"[A-Z]{3}[UJZ]\d{7}", text):
        return False
    total = 0
    for index, char in enumerate(text[:10]):
        value = int(char) if char.isdigit() else ord(char) - 55 + (ord(char) - 56) // 10
        total += value * (2 ** index)
    return total % 11 % 10 == int(text[-1])


class DeterministicTransportReferenceExtractor(DeterministicTransportHeaderExtractor):
    reference_only = True

    def _observe(self, path, raw, value, doc_id, observations, issues, *, page=None, sheet=None,
                 cell=None, confidence=None, blocked=False):
        if blocked or not isinstance(value, str) or raw.lstrip().startswith("=") or not raw.strip():
            observations.append(_Observation(ExtractionCandidate(field_path=path, raw_value=raw,
                source_document_id=doc_id, page=page, sheet=sheet, cell=cell,
                typed_value=value, extraction_method="deterministic_transport_reference"), None, True))
            issues.append(issue("UNSAFE_REFERENCE_VALUE", path))
            return
        parts = re.split(r"[,;/|、，；\n]+", raw)
        if len(parts) == 1 and path == "container_numbers":
            matches = list(re.finditer(r"[A-Za-z]{3}[UJZujz][ -]?\d{6}[ -]?\d", raw))
            if len(matches) > 1 and not re.sub(r"\s+", "", re.sub(r"[A-Za-z]{3}[UJZujz][ -]?\d{6}[ -]?\d", "", raw)):
                parts = [m.group() for m in matches]
        for part in parts:
            if not part.strip():
                continue
            text = part.strip()
            standard = path == "container_numbers" and re.fullmatch(r"[A-Za-z]{3}[UJZujz][ -]?\d{6}[ -]?\d", text)
            normalized = re.sub(r"[ -]", "", text) if standard else text
            bad = (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._ -]*", text)
                   or (standard and not iso6346_valid(text))
                   or (not standard and " " in text)
                   or self._match(text)[0] is not None)
            observations.append(_Observation(ExtractionCandidate(field_path=path, raw_value=part,
                source_document_id=doc_id, page=page, sheet=sheet, cell=cell,
                typed_value=None if bad else normalized, extraction_method="deterministic_transport_reference"),
                None if bad else normalized, bool(bad)))
            if bad:
                issues.append(issue("INVALID_CONTAINER_CHECK_DIGIT" if standard else "AMBIGUOUS_REFERENCE", path))

    def _workbook(self, document, observations, issues):
        # Adjacent label/value and inline evidence use the approved engine. A
        # labelled vertical reference column is handled independently below.
        super()._workbook(document, observations, issues)
        vertical = []
        for sheet in document.sheets:
            grid, ranges, hidden = self._sheet_grid(sheet)
            if sheet.state != "visible":
                continue
            for label_cell in sheet.cells:
                if (label_cell.row in sheet.hidden_rows or label_cell.column in hidden
                        or self._formula(label_cell) or not isinstance(label_cell.raw_value, str)
                        or any(l <= label_cell.column <= r and t <= label_cell.row <= b and
                               (any(t <= row <= b for row in sheet.hidden_rows)
                                or any(l <= col <= r for col in hidden)) for l, t, r, b in ranges)):
                    continue
                spans = self._spans(label_cell.raw_value)
                if len(spans) != 1 or spans[0][0].path is None or spans[0][1].strip():
                    continue
                path = spans[0][0].path
                right = grid.get((label_cell.row, self._right_column(label_cell, ranges)))
                if right is not None and right.raw_value is not None and not (
                        isinstance(right.raw_value, str) and self._spans(right.raw_value)):
                    continue
                for row in range(label_cell.row + 1, max((c.row for c in sheet.cells), default=label_cell.row) + 1):
                    target = grid.get((row, label_cell.column))
                    if target is None or target.raw_value is None:
                        break
                    if isinstance(target.raw_value, str) and self._spans(target.raw_value):
                        break
                    blocked = (row in sheet.hidden_rows or target.column in hidden or self._formula(target)
                               or target.data_type.lower() in {"e", "error"}
                               or any(l <= target.column <= r and t <= row <= b for l, t, r, b in ranges))
                    self._observe(path, str(target.raw_value), target.raw_value, document.document_id,
                                  vertical, issues, sheet=sheet.name, cell=target.coordinate, blocked=blocked)
        if vertical:
            observations.extend(vertical)
            # Column labels are supported only for this established reference
            # table; retained unrelated safety issues remain sticky.
            supported = {o.candidate.field_path for o in vertical}
            issues[:] = [i for i in issues if not (i.code in {"AMBIGUOUS_COLUMN_LABELS", "MISSING_LABEL_VALUE", "UNSUPPORTED_ITEM_CONTEXT"}
                                                   and (i.field_path is None or i.field_path in supported))]

    def _resolve_transport(self, observations, issues):
        fields = {"container_numbers": [], "seal_numbers": []}
        seen = {path: set() for path in fields}
        for observation in observations:
            path = observation.candidate.field_path
            if observation.blocked or observation.value in seen[path]:
                continue
            seen[path].add(observation.value)
            fields[path].append(CanonicalField(origin=ValueOrigin.EXTRACTED, normalized_value=observation.value,
                **observation.candidate.model_dump(exclude={"field_path", "typed_value"})))
        return TransportDocument(**fields)


def extract_transport_references(document, config=None):
    return DeterministicTransportReferenceExtractor(config).extract(document)
