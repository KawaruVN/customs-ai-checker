"""Immutable B/L/AWB alias vocabulary, without document interpretation.

Header and reference labels share a search namespace; exact normalized collisions
also conflict with boundary labels. Prefix overlaps remain intentional: later
extractors must establish document context and match the longest specific label.
This configuration neither classifies a document nor resolves source authority.
"""

from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType

from pydantic import BaseModel, ConfigDict, field_serializer, field_validator, model_validator
import yaml

from customs_ai.extraction.config import normalize_alias

APPROVED_TRANSPORT_HEADER_PATHS = frozenset({
    "document_number",
    "shipper.name", "shipper.tax_id", "shipper.address",
    "consignee.name", "consignee.tax_id", "consignee.address",
    "notify_party.name", "notify_party.tax_id", "notify_party.address",
    "vessel", "voyage", "flight",
    "port_of_loading", "port_of_discharge", "place_of_receipt", "place_of_delivery",
    "etd", "eta", "package_count", "package_type", "gross_weight", "volume", "freight_term",
})
APPROVED_TRANSPORT_REFERENCE_LIST_PATHS = frozenset({"container_numbers", "seal_numbers"})
DEFAULT_TRANSPORT_EXTRACTION_CONFIG_PATH = (
    Path(__file__).resolve().parents[3] / "config" / "transport_extraction.yaml"
)


def _alias_tuple(value: object) -> tuple[str, ...]:
    if type(value) not in (list, tuple) or not value:
        raise ValueError("Aliases must be a nonempty list or tuple of strings.")
    if any(type(alias) is not str or not normalize_alias(alias) for alias in value):
        raise ValueError("Aliases must contain nonblank strings only.")
    return tuple(value)


class TransportExtractionConfig(BaseModel):
    """Exact approved paths with detached, deeply immutable alias containers.

    Python callers may supply lists or tuples; YAML uses ordinary sequences.
    Serialization emits detached plain dictionaries/lists, suitable for validation.
    A custom alias's semantic meaning is not provable by this structural loader;
    supported document kind and literal field-role grounding belong to later tasks.
    """

    model_config = ConfigDict(
        extra="forbid", strict=True, frozen=True,
        revalidate_instances="always", hide_input_in_errors=True,
    )

    headers: Mapping[str, tuple[str, ...]]
    reference_lists: Mapping[str, tuple[str, ...]]
    boundary_labels: tuple[str, ...]

    @field_validator("headers", "reference_lists", mode="before")
    @classmethod
    def validate_alias_map(cls, value):
        # The immutable representation is accepted when revalidating an instance.
        if type(value) not in (dict, MappingProxyType):
            raise ValueError("Alias context must be a mapping.")
        if any(type(path) is not str for path in value):
            raise ValueError("Alias paths must be strings.")
        return {path: _alias_tuple(aliases) for path, aliases in value.items()}

    @field_validator("headers", "reference_lists", mode="after")
    @classmethod
    def freeze_alias_map(cls, value):
        return MappingProxyType(dict(value))

    @field_validator("boundary_labels", mode="before")
    @classmethod
    def validate_boundaries(cls, value):
        return _alias_tuple(value)

    @field_serializer("headers", "reference_lists")
    def serialize_alias_map(self, value):
        return {path: list(aliases) for path, aliases in value.items()}

    @field_serializer("boundary_labels")
    def serialize_boundaries(self, value):
        return list(value)

    @model_validator(mode="after")
    def validate_paths_and_collisions(self):
        seen: set[str] = set()
        for context, paths in (
            ("headers", APPROVED_TRANSPORT_HEADER_PATHS),
            ("reference_lists", APPROVED_TRANSPORT_REFERENCE_LIST_PATHS),
        ):
            configured = getattr(self, context)
            if configured.keys() - paths:
                raise ValueError(f"Unknown {context} field path(s).")
            if paths - configured.keys():
                raise ValueError(f"Missing required {context} field path(s).")
            for aliases in configured.values():
                for alias in aliases:
                    normalized = normalize_alias(alias)
                    if normalized in seen:
                        raise ValueError("Duplicate normalized alias in transport label namespace.")
                    seen.add(normalized)
        for alias in self.boundary_labels:
            normalized = normalize_alias(alias)
            if normalized in seen:
                raise ValueError("Duplicate normalized alias in transport label namespace.")
            seen.add(normalized)
        return self


class _UniqueKeySafeLoader(yaml.SafeLoader):
    """Safe constructors, unique string keys, no implicit merge-key expansion."""

    def construct_mapping(self, node, deep=False):
        mapping = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            if type(key) is not str or key in mapping:
                raise ValueError("YAML mapping keys must be unique strings.")
            mapping[key] = self.construct_object(value_node, deep=deep)
        return mapping


def load_transport_extraction_config(
    config_path: Path | str | None = None,
) -> TransportExtractionConfig:
    """Default is CWD-independent; an explicit relative path is relative to CWD."""
    path = (
        DEFAULT_TRANSPORT_EXTRACTION_CONFIG_PATH
        if config_path is None else Path(config_path).resolve()
    )
    try:
        with path.open("r", encoding="utf-8") as handle:
            data = yaml.load(handle, Loader=_UniqueKeySafeLoader)
    except FileNotFoundError:
        raise FileNotFoundError("Transport extraction config file not found.") from None
    except (yaml.YAMLError, UnicodeError, ValueError, TypeError, RecursionError):
        raise ValueError("Invalid transport extraction YAML.") from None
    if type(data) is not dict:
        raise ValueError("Transport extraction config must be a YAML mapping.")
    return TransportExtractionConfig.model_validate(data)
