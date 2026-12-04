"""Deterministic representations; callers retain original CanonicalField evidence."""

from datetime import date
from decimal import Decimal, localcontext
import re

from customs_ai.extraction.mapper import parse_date, parse_decimal


def normalize_identifier(value: object) -> str | None:
    if type(value) is not str or not value.strip():
        return None
    value = value.strip()
    return None if any(ord(char) < 32 for char in value) else value


def normalize_currency(value: object) -> str | None:
    text = normalize_identifier(value)
    supported = {"USD", "VND", "EUR", "CNY", "JPY", "GBP", "AUD", "CAD", "CHF", "SGD", "HKD", "KRW", "TWD", "THB", "MYR", "IDR", "PHP", "INR", "NZD"}
    # Supported vocabulary is intentionally explicit, not a guessed symbol/rate.
    return text.upper() if text and re.fullmatch(r"[A-Za-z]{3}", text) and text.upper() in supported else None


def normalize_decimal(value: object) -> Decimal | None:
    return parse_decimal(value)


def normalize_date(value: object) -> date | None:
    return parse_date(value)


def normalize_unit(value: object) -> str | None:
    text = normalize_identifier(value)
    if text is None:
        return None
    aliases = {
        "KG": "KG", "KGS": "KG", "KILOGRAM": "KG", "KILOGRAMS": "KG",
        "G": "G", "GRAM": "G", "GRAMS": "G",
        "T": "T", "TONNE": "T", "TONNES": "T",
        "PC": "PCS", "PCS": "PCS", "PIECE": "PCS", "PIECES": "PCS",
        "SET": "SET", "SETS": "SET", "CTN": "CTN", "CTNS": "CTN",
        "CARTON": "CTN", "CARTONS": "CTN", "PALLET": "PALLET", "PALLETS": "PALLET",
    }
    return aliases.get(text.upper())


def weight_in_kg(value: object, unit: object) -> Decimal | None:
    number = normalize_decimal(value)
    normalized = normalize_unit(unit)
    factors = {"KG": Decimal("1"), "G": Decimal("0.001"), "T": Decimal("1000")}
    if number is None or normalized not in factors:
        return None
    return exact_product(number, factors[normalized])


def exact_product(left: Decimal, right: Decimal) -> Decimal:
    """No ambient 28-digit rounding of business arithmetic."""
    with localcontext() as context:
        context.prec = max(28, len(left.as_tuple().digits) + len(right.as_tuple().digits) + 2)
        return left * right


def exact_sum(values) -> Decimal:
    values = list(values)
    if not values:
        return Decimal("0")
    integer_digits = max(max(value.adjusted() + 1, 0) for value in values)
    fractional_digits = max(max(-value.as_tuple().exponent, 0) for value in values)
    with localcontext() as context:
        context.prec = max(28, integer_digits + fractional_digits + len(str(len(values))) + 2)
        return sum(values, Decimal("0"))
