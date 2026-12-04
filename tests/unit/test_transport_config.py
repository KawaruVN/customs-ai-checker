"""TASK-008A configuration contracts, without document interpretation."""

from types import MappingProxyType

import pytest
from pydantic import ValidationError
import yaml

from customs_ai.domain.schema import Party, TransportDocument
from customs_ai.extraction.config import load_invoice_extraction_config, normalize_alias
from customs_ai.extraction.packing_config import load_packing_extraction_config
from customs_ai.extraction.transport_config import (
    APPROVED_TRANSPORT_HEADER_PATHS,
    APPROVED_TRANSPORT_REFERENCE_LIST_PATHS,
    DEFAULT_TRANSPORT_EXTRACTION_CONFIG_PATH,
    TransportExtractionConfig,
    load_transport_extraction_config,
)


HEADER_PATHS = {
    "document_number",
    "shipper.name", "shipper.tax_id", "shipper.address",
    "consignee.name", "consignee.tax_id", "consignee.address",
    "notify_party.name", "notify_party.tax_id", "notify_party.address",
    "vessel", "voyage", "flight",
    "port_of_loading", "port_of_discharge", "place_of_receipt", "place_of_delivery",
    "etd", "eta", "package_count", "package_type", "gross_weight", "volume",
    "freight_term",
}
REFERENCE_PATHS = {"container_numbers", "seal_numbers"}


def payload():
    """Return mutable caller input, independent of the model's frozen containers."""
    config = load_transport_extraction_config()
    return {
        "headers": {path: list(aliases) for path, aliases in config.headers.items()},
        "reference_lists": {
            path: list(aliases) for path, aliases in config.reference_lists.items()
        },
        "boundary_labels": list(config.boundary_labels),
    }


def normalized(aliases):
    return {normalize_alias(alias) for alias in aliases}


def write_yaml(tmp_path, text):
    path = tmp_path / "synthetic-transport.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def test_exact_24_headers_and_two_reference_lists_match_approved_canonical_paths():
    config = load_transport_extraction_config()
    assert set(config.headers) == HEADER_PATHS == APPROVED_TRANSPORT_HEADER_PATHS
    assert set(config.reference_lists) == REFERENCE_PATHS == APPROVED_TRANSPORT_REFERENCE_LIST_PATHS
    assert len(config.headers) == 24 and len(config.reference_lists) == 2
    for path in HEADER_PATHS | REFERENCE_PATHS:
        parent, *children = path.split(".")
        assert parent in TransportDocument.model_fields
        if children:
            assert children[0] in Party.model_fields
    assert {f"{role}.tax_id" for role in ("shipper", "consignee", "notify_party")} <= HEADER_PATHS
    assert not any(path.startswith("arrival") for path in config.headers)


def test_each_approved_field_has_english_vietnamese_and_chinese_vocabulary():
    config = load_transport_extraction_config()
    for path, aliases in {**config.headers, **config.reference_lists}.items():
        assert any(alias.isascii() and any(char.isalpha() for char in alias) for alias in aliases), path
        assert any(
            any("\u00c0" <= char <= "\u024f" or "\u1e00" <= char <= "\u1eff" for char in alias)
            for alias in aliases
        ), path
        assert any(any("\u3400" <= char <= "\u9fff" for char in alias) for alias in aliases), path


@pytest.mark.parametrize("context,path,simplified,traditional", [
    ("headers", "shipper.name", "发货人", "發貨人"),
    ("headers", "consignee.name", "收货人", "收貨人"),
    ("reference_lists", "container_numbers", "集装箱号", "集裝箱號"),
    ("reference_lists", "seal_numbers", "封条号", "封條號"),
])
def test_representative_simplified_and_traditional_chinese_labels(context, path, simplified, traditional):
    aliases = getattr(load_transport_extraction_config(), context)[path]
    assert simplified in aliases and traditional in aliases


def test_default_loading_is_cwd_independent(monkeypatch, tmp_path):
    expected = load_transport_extraction_config().model_dump(mode="json")
    assert DEFAULT_TRANSPORT_EXTRACTION_CONFIG_PATH.is_absolute()
    monkeypatch.chdir(tmp_path)
    assert load_transport_extraction_config().model_dump(mode="json") == expected


def test_explicit_path_loads_utf8_and_relative_path_uses_explicit_cwd(monkeypatch, tmp_path):
    data = payload()
    path = write_yaml(tmp_path, yaml.safe_dump(data, allow_unicode=True))
    assert load_transport_extraction_config(path).model_dump(mode="json") == data
    monkeypatch.chdir(tmp_path)
    assert load_transport_extraction_config(path.name).model_dump(mode="json") == data


@pytest.mark.parametrize("context", ["headers", "reference_lists"])
def test_missing_or_unknown_path_is_rejected_in_each_context(context):
    data = payload()
    del data[context][next(iter(data[context]))]
    with pytest.raises(ValidationError):
        TransportExtractionConfig.model_validate(data)
    data = payload()
    data[context]["arrival_notice.actual_pieces"] = ["SYNTHETIC UNAPPROVED FIELD"]
    with pytest.raises(ValidationError):
        TransportExtractionConfig.model_validate(data)


@pytest.mark.parametrize("key", ["headers", "reference_lists", "boundary_labels"])
def test_all_root_keys_are_required_and_unknown_root_keys_are_rejected(key):
    data = payload()
    del data[key]
    with pytest.raises(ValidationError):
        TransportExtractionConfig.model_validate(data)
    data = payload()
    data["items"] = {}
    with pytest.raises(ValidationError):
        TransportExtractionConfig.model_validate(data)


@pytest.mark.parametrize("value", [None, [], "headers", 1, True])
def test_root_is_a_mapping_without_scalar_or_sequence_coercion(value):
    with pytest.raises(ValidationError):
        TransportExtractionConfig.model_validate(value)


@pytest.mark.parametrize("context", ["headers", "reference_lists"])
@pytest.mark.parametrize("value", [None, [], "aliases", 1, True, [("document_number", ["BILL"])]] )
def test_alias_contexts_reject_nonmapping_shapes(context, value):
    data = payload()
    data[context] = value
    with pytest.raises(ValidationError):
        TransportExtractionConfig.model_validate(data)


@pytest.mark.parametrize("aliases", [[], [""], [" \t\n"], [None], [1], [True], [b"BILL"], "BILL", None, {"BILL"}, {"alias": "BILL"}])
def test_empty_blank_nonstring_or_nonsupported_alias_containers_fail(aliases):
    data = payload()
    data["headers"]["document_number"] = aliases
    with pytest.raises(ValidationError):
        TransportExtractionConfig.model_validate(data)


@pytest.mark.parametrize("aliases", [[], [""], [" \t\n"], [None], [1], [True], "CARGO", None, {"CARGO"}])
def test_boundary_labels_are_nonempty_string_aliases(aliases):
    data = payload()
    data["boundary_labels"] = aliases
    with pytest.raises(ValidationError):
        TransportExtractionConfig.model_validate(data)


@pytest.mark.parametrize("context,path", [
    ("headers", "document_number"),
    ("headers", "shipper.tax_id"),
    ("reference_lists", "container_numbers"),
])
def test_duplicate_aliases_are_rejected_after_case_and_whitespace_normalization(context, path):
    data = payload()
    alias = data[context][path][0]
    data[context][path].append(" \t" + alias.lower().replace(" ", "  ") + "\n")
    with pytest.raises(ValidationError):
        TransportExtractionConfig.model_validate(data)


@pytest.mark.parametrize("first_context,first,second_context,second", [
    ("headers", "shipper.name", "headers", "consignee.name"),
    ("headers", "shipper.tax_id", "headers", "notify_party.tax_id"),
    ("headers", "gross_weight", "headers", "volume"),
    ("headers", "document_number", "reference_lists", "container_numbers"),
    ("reference_lists", "container_numbers", "reference_lists", "seal_numbers"),
])
def test_conflicting_aliases_cannot_cross_field_or_header_reference_boundaries(first_context, first, second_context, second):
    data = payload()
    data[second_context][second].append("  " + data[first_context][first][0].lower() + "  ")
    with pytest.raises(ValidationError):
        TransportExtractionConfig.model_validate(data)


def test_boundary_duplicates_and_positive_alias_collisions_are_rejected():
    data = payload()
    data["boundary_labels"].append("  " + data["boundary_labels"][0].lower() + "  ")
    with pytest.raises(ValidationError):
        TransportExtractionConfig.model_validate(data)
    for context, path in [("headers", "shipper.name"), ("reference_lists", "seal_numbers")]:
        data = payload()
        data["boundary_labels"].append(data[context][path][0])
        with pytest.raises(ValidationError):
            TransportExtractionConfig.model_validate(data)


def test_specific_prefixes_remain_distinct_and_punctuation_is_not_silently_folded():
    import customs_ai.extraction.transport_config as transport_config

    assert transport_config.normalize_alias is normalize_alias
    data = payload()
    data["headers"]["shipper.name"].extend(["SYNTHETIC PARTY", "SYNTHETIC PARTY:", "SYNTHETIC PARTY："])
    data["headers"]["shipper.address"].append("SYNTHETIC PARTY ADDRESS")
    data["boundary_labels"].append("SYNTHETIC PARTY CARGO")
    config = TransportExtractionConfig.model_validate(data)
    assert "SYNTHETIC PARTY" in config.headers["shipper.name"]
    assert "SYNTHETIC PARTY ADDRESS" in config.headers["shipper.address"]
    assert normalize_alias("G.W.") != normalize_alias("GW")
    assert normalize_alias("PARTY:") != normalize_alias("PARTY：")


@pytest.mark.parametrize("key", [1, True, None])
def test_nonstring_path_keys_are_not_coerced(key):
    data = payload()
    data["headers"][key] = ["SYNTHETIC KEY"]
    with pytest.raises(ValidationError):
        TransportExtractionConfig.model_validate(data)


@pytest.mark.parametrize("text", ["headers: [", "", "null", "[]", "synthetic scalar", "12", "true", "---\n{}\n---\n{}", "!!python/name:os.system ''", "headers: &cycle {document_number: *cycle}"])
def test_malformed_unsafe_or_nonmapping_yaml_fails_explicitly(tmp_path, text):
    with pytest.raises(ValueError):
        load_transport_extraction_config(write_yaml(tmp_path, text))


@pytest.mark.parametrize("level", ["root", "headers", "reference_lists"])
def test_duplicate_yaml_keys_do_not_silently_overwrite_even_identical_valid_values(tmp_path, level):
    data = payload()
    text = yaml.safe_dump(data, allow_unicode=True, sort_keys=False)
    if level == "root":
        text += "\nheaders:\n" + "\n".join("  " + line for line in yaml.safe_dump(data["headers"], allow_unicode=True).splitlines()) + "\n"
    else:
        path = next(iter(data[level]))
        duplicate = yaml.safe_dump({path: data[level][path]}, allow_unicode=True)
        text = text.replace(level + ":\n", level + ":\n" + "\n".join("  " + line for line in duplicate.splitlines()) + "\n", 1)
    # A normal safe_load would accept this full configuration; strict loading must refuse it.
    assert yaml.safe_load(text) == data
    with pytest.raises(ValueError):
        load_transport_extraction_config(write_yaml(tmp_path, text))


def test_yaml_merge_keys_are_not_a_silent_alias_override(tmp_path):
    data = payload()
    text = yaml.safe_dump(data, allow_unicode=True, sort_keys=False)
    text = text.replace("headers:\n", 'headers:\n  <<: {document_number: ["SYNTHETIC MERGED LABEL"]}\n', 1)
    assert yaml.safe_load(text) == data
    with pytest.raises(ValueError):
        load_transport_extraction_config(write_yaml(tmp_path, text))


def test_yaml_python_tags_cannot_execute_code(tmp_path, monkeypatch):
    import os

    calls = []
    monkeypatch.setattr(os, "system", lambda value: calls.append(value))
    with pytest.raises(ValueError):
        load_transport_extraction_config(write_yaml(tmp_path, "!!python/object/apply:os.system ['forbidden']"))
    assert calls == []


def test_non_utf8_yaml_and_missing_file_have_explicit_failures(tmp_path):
    path = tmp_path / "invalid-encoding.yaml"
    path.write_bytes(b"\xff\xfe\xff")
    with pytest.raises((ValueError, UnicodeError)):
        load_transport_extraction_config(path)
    with pytest.raises(FileNotFoundError):
        load_transport_extraction_config(tmp_path / "not-present.yaml")


def test_configuration_is_deeply_immutable_and_not_aliased_to_caller_input():
    data = payload()
    config = TransportExtractionConfig.model_validate(data)
    expected = config.model_dump(mode="json")
    data["headers"]["document_number"].append("CALLER MUTATION")
    data["reference_lists"]["seal_numbers"].clear()
    data["boundary_labels"].append("CALLER BOUNDARY MUTATION")
    assert config.model_dump(mode="json") == expected
    assert isinstance(config.headers, MappingProxyType)
    assert isinstance(config.reference_lists, MappingProxyType)
    assert isinstance(config.boundary_labels, tuple)
    assert all(isinstance(aliases, tuple) for aliases in config.headers.values())
    with pytest.raises((ValidationError, AttributeError, TypeError)):
        config.headers = {}
    with pytest.raises(TypeError):
        config.headers["document_number"] = ("MUTATED",)
    with pytest.raises(TypeError):
        config.reference_lists["seal_numbers"] = ("MUTATED",)
    with pytest.raises(TypeError):
        config.headers["document_number"][0] = "MUTATED"
    with pytest.raises(TypeError):
        config.boundary_labels[0] = "MUTATED"


def test_model_input_tuples_are_frozen_and_serialization_is_plain_and_revalidatable():
    data = payload()
    data["headers"] = {path: tuple(aliases) for path, aliases in data["headers"].items()}
    data["reference_lists"] = {path: tuple(aliases) for path, aliases in data["reference_lists"].items()}
    data["boundary_labels"] = tuple(data["boundary_labels"])
    config = TransportExtractionConfig.model_validate(data)
    plain = config.model_dump(mode="python")
    assert type(plain["headers"]) is dict
    assert type(plain["headers"]["document_number"]) is list
    assert type(plain["boundary_labels"]) is list
    assert TransportExtractionConfig.model_validate(plain) == config
    assert TransportExtractionConfig.model_validate(config) == config
    assert TransportExtractionConfig.model_validate_json(config.model_dump_json()) == config
    assert TransportExtractionConfig.model_json_schema()["additionalProperties"] is False


def test_unsafe_model_copy_is_revalidated_instead_of_trusted():
    config = load_transport_extraction_config()
    bad_headers = dict(config.headers)
    bad_headers["document_number"] = ("SYNTHETIC", " synthetic ")
    forged = config.model_copy(update={"headers": bad_headers})
    with pytest.raises(ValidationError):
        TransportExtractionConfig.model_validate(forged)


def test_separate_loads_and_mutable_dumps_do_not_share_state():
    first = load_transport_extraction_config()
    second = load_transport_extraction_config()
    expected = second.model_dump(mode="json")
    detached = first.model_dump(mode="python")
    detached["headers"]["document_number"].clear()
    detached["reference_lists"]["seal_numbers"].append("SYNTHETIC MUTATION")
    detached["boundary_labels"].clear()
    assert first.model_dump(mode="json") == expected
    assert second.model_dump(mode="json") == expected


def test_default_roles_weights_counts_and_an_scope_remain_separate():
    config = load_transport_extraction_config()
    headers = config.headers
    positive = set().union(*(normalized(aliases) for aliases in [*headers.values(), *config.reference_lists.values()]))
    assert {"ARRIVAL NOTICE", "NOTICE OF ARRIVAL", "THÔNG BÁO HÀNG ĐẾN", "到货通知", "到貨通知"}.isdisjoint(positive)
    party = set().union(*(normalized(aliases) for path, aliases in headers.items() if "." in path))
    assert {"SELLER", "BUYER", "IMPORTER", "EXPORTER", "卖方", "买方", "进口商", "出口商"}.isdisjoint(party)
    assert {"QUANTITY", "QTY", "数量"}.isdisjoint(normalized(headers["package_count"]))
    assert {"NET WEIGHT", "CHARGEABLE WEIGHT", "净重", "计费重量"}.isdisjoint(normalized(headers["gross_weight"]))
    assert {"ACTUAL ARRIVAL DATE", "ACTUAL TIME OF ARRIVAL"}.isdisjoint(normalized(headers["eta"]))
    assert normalized(headers["shipper.name"]).isdisjoint(normalized(headers["consignee.name"]))
    assert normalized(headers["consignee.name"]).isdisjoint(normalized(headers["notify_party.name"]))


def test_boundary_labels_separate_cargo_party_and_reference_contexts():
    config = load_transport_extraction_config()
    boundaries = normalized(config.boundary_labels)
    assert "DESCRIPTION OF GOODS" in boundaries
    assert "NET WEIGHT" in boundaries
    assert "CHARGEABLE WEIGHT" in boundaries
    positives = set().union(*(normalized(aliases) for aliases in [*config.headers.values(), *config.reference_lists.values()]))
    assert positives.isdisjoint(boundaries)
    assert len(boundaries) == len(config.boundary_labels)


def test_loading_transport_does_not_call_or_mutate_invoice_and_packing_loaders(monkeypatch):
    import customs_ai.extraction.config as invoice_config
    import customs_ai.extraction.packing_config as packing_config

    invoice_before = load_invoice_extraction_config().model_dump()
    packing_before = load_packing_extraction_config().model_dump()
    def unexpected(*args, **kwargs):
        raise AssertionError("Other document-family loaders must not be called.")
    with monkeypatch.context() as patch:
        patch.setattr(invoice_config, "load_invoice_extraction_config", unexpected)
        patch.setattr(packing_config, "load_packing_extraction_config", unexpected)
        assert load_transport_extraction_config().headers["document_number"]
    assert load_invoice_extraction_config().model_dump() == invoice_before
    assert load_packing_extraction_config().model_dump() == packing_before
