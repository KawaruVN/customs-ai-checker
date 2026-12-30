"""Versioned deterministic operators; no eval, inferred law or model decisions."""

from decimal import Decimal
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
import yaml

from customs_ai.normalization.core import exact_sum

POLICY_VERSION = "OP-AN-DECL:1"
DEFAULT_RULE_REGISTRY_PATH = Path(__file__).resolve().parents[3] / "config" / "rule_registry.yaml"


class RuleDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    rule_id: str = Field(min_length=1)
    version: str = Field(min_length=1)
    category: Literal["DATA_VALIDATION", "CROSS_DOCUMENT", "INTERNAL_POLICY", "LEGAL"]
    operator: Literal["EXACT", "DECIMAL_EQUAL", "SUM_EQUALS"]
    source: str = Field(min_length=1)
    tolerance: Decimal = Field(default=Decimal("0"), ge=0, allow_inf_nan=False)

    @field_validator("rule_id", "version", "source")
    @classmethod
    def meaningful_identity(cls, value):
        if not value.strip() or value != value.strip():
            raise ValueError("Rule identity/version/source must be nonblank and unpadded.")
        return value

    @model_validator(mode="after")
    def legal_authority(self):
        if self.category == "LEGAL" and not self.source.startswith("https://"):
            raise ValueError("Legal rules require a verified official source reference.")
        return self


class RuleRegistry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    registry_version: str = Field(min_length=1)
    rules: tuple[RuleDefinition, ...]

    @field_validator("rules", mode="before")
    @classmethod
    def rules_sequence(cls, value):
        if type(value) not in (list, tuple) or not value:
            raise ValueError("Registry rules must be a nonempty sequence.")
        return tuple(value)

    @model_validator(mode="after")
    def operational_boundary(self):
        required = {"DV-INVOICE-TOTAL": "SUM_EQUALS", "DV-ITEM-AMOUNT": "DECIMAL_EQUAL"}
        ids = [rule.rule_id for rule in self.rules]
        if len(ids) != len(set(ids)) or set(ids) != set(required):
            raise ValueError("Registry must contain exactly the supported unique validation rules.")
        if not self.registry_version.strip():
            raise ValueError("Registry version must be nonblank.")
        for rule in self.rules:
            if rule.category != "DATA_VALIDATION" or rule.operator != required[rule.rule_id]:
                raise ValueError("Registry cannot replace operational source policy or required coverage.")
        return self

    def rule(self, rule_id: str) -> RuleDefinition:
        return next(rule for rule in self.rules if rule.rule_id == rule_id)


class _UniqueKeySafeLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        mapping = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            if type(key) is not str or key in mapping:
                raise ValueError("Registry mapping keys must be unique strings.")
            mapping[key] = self.construct_object(value_node, deep=deep)
        return mapping


def load_rule_registry(path: Path | str | None = None) -> RuleRegistry:
    path = DEFAULT_RULE_REGISTRY_PATH if path is None else Path(path).resolve()
    try:
        with path.open("r", encoding="utf-8") as handle:
            data = yaml.load(handle, Loader=_UniqueKeySafeLoader)
        if type(data) is not dict:
            raise ValueError("Registry must be a mapping.")
        return RuleRegistry.model_validate(data)
    except (OSError, UnicodeError, yaml.YAMLError, ValueError, TypeError, RecursionError):
        raise ValueError("Invalid or unavailable validation rule registry.") from None


def evaluate_rule(rule: RuleDefinition, left, right, *, verified_legal_sources: frozenset[str] = frozenset()) -> str:
    rule = RuleDefinition.model_validate(rule.model_dump(mode="python", warnings="error"))
    if rule.category == "LEGAL" and rule.source not in verified_legal_sources:
        return "NOT_CHECKED"
    if left is None or right is None:
        return "NOT_CHECKED"
    if rule.operator == "EXACT":
        return "PASS" if type(left) is type(right) and left == right else "ERROR"
    values = left if rule.operator == "SUM_EQUALS" else [left]
    if not isinstance(values, (list, tuple)) or not values:
        return "NOT_CHECKED"
    if any(type(value) is not Decimal or not value.is_finite() for value in [*values, right]):
        return "NOT_CHECKED"
    return "PASS" if exact_sum([exact_sum(values), right.copy_negate()]).copy_abs() <= rule.tolerance else "ERROR"
