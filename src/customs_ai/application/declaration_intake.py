"""Structured/manual declaration intake. No source-policy decisions or DB IO."""

from copy import deepcopy
from datetime import date
from decimal import Decimal

from pydantic import BaseModel

from customs_ai.domain.dossier import DeclarationDraft
from customs_ai.domain.enums import ValueOrigin
from customs_ai.domain.schema import CanonicalField
from customs_ai.extraction.mapper import parse_date, parse_decimal


def manual_field(value, *, kind: str = "str") -> CanonicalField:
    """Construct an honest manual field without forged document provenance."""
    if value is None:
        raise ValueError("Missing manual value must remain None.")
    if kind == "decimal":
        typed = parse_decimal(value)
        if typed is None:
            raise ValueError("Ambiguous or invalid manual Decimal.")
        field_type = Decimal
    elif kind == "date":
        typed = parse_date(value)
        if typed is None:
            raise ValueError("Ambiguous or invalid manual date.")
        field_type = date
    elif kind == "str" and type(value) is str and value.strip():
        typed, field_type = value, str
    else:
        raise ValueError("Invalid manual value type.")
    return CanonicalField[field_type](raw_value=str(value), normalized_value=typed, origin=ValueOrigin.MANUAL)


def parse_declaration_draft(payload: dict | DeclarationDraft) -> DeclarationDraft:
    """Validate a detached draft; no automatic edits to supplied values."""
    data = payload.model_dump(mode="python", warnings="error") if isinstance(payload, BaseModel) else deepcopy(payload)
    return DeclarationDraft.model_validate(data)


def revise_declaration_draft(previous: DeclarationDraft, payload: dict, *, actor: str) -> DeclarationDraft:
    """Return the next full snapshot; caller persists history and guards CAS."""
    prior = parse_declaration_draft(previous)
    data = deepcopy(payload)
    data["draft_id"] = prior.draft_id
    data["version"] = prior.version + 1
    data["actor"] = actor
    return parse_declaration_draft(data)
