"""Exact grounded item relationships without row-position or fuzzy guesses."""

from pydantic import BaseModel, ConfigDict

from customs_ai.normalization.core import normalize_identifier, normalize_unit


class ItemMatch(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    invoice_index: int
    packing_index: int | None = None
    status: str
    method: str
    reason: str


def _value(item, name):
    field = getattr(item, name, None)
    return field.normalized_value if field is not None else None


def match_items(invoice_items, packing_items) -> list[ItemMatch]:
    candidates = []
    for item in invoice_items:
        key = normalize_identifier(_value(item, "item_code"))
        matches = [i for i, other in enumerate(packing_items)
                   if key and key == normalize_identifier(_value(other, "item_code"))]
        method = "EXACT_ITEM_CODE"
        if not key:
            description = normalize_identifier(_value(item, "description"))
            unit = normalize_unit(_value(item, "unit"))
            quantity = _value(item, "quantity")
            matches = [i for i, other in enumerate(packing_items)
                       if description and description == normalize_identifier(_value(other, "description"))
                       and unit and unit == normalize_unit(_value(other, "unit"))
                       and quantity is not None and quantity == _value(other, "quantity")]
            method = "EXACT_DESCRIPTION_QUANTITY_UNIT"
        candidates.append((matches, method))
    result = []
    for i, (matches, method) in enumerate(candidates):
        unique = len(matches) == 1 and sum(matches[0] in others for others, _ in candidates) == 1
        result.append(ItemMatch(
            invoice_index=i, packing_index=matches[0] if unique else None,
            status="MATCHED" if unique else "AMBIGUOUS" if matches else "UNMATCHED",
            method=method,
            reason="Unique exact evidence." if unique else "No unique grounded item relationship.",
        ))
    return result
