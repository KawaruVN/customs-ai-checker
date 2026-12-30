from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

from customs_ai.checks.engine import dossier_fingerprint, run_checks, source_snapshot_hash
from customs_ai.domain.dossier import (
    AcceptedException, ArrivalNotice, DeclarationDraft, DeclaredItemIdentifiers, DocumentMeta, DossierInput, canonical_fields,
    InvoiceEvidence, PackingEvidence, TransportEvidence,
)
from customs_ai.domain.enums import ValueOrigin
from customs_ai.domain.schema import CanonicalField, CustomsDeclaration, CustomsDeclarationItem, Invoice, InvoiceItem, PackingItem, PackingList, Party, TransportDocument
from customs_ai.matching.core import match_items
from customs_ai.normalization.core import normalize_identifier, normalize_currency, normalize_decimal, normalize_unit, weight_in_kg
from customs_ai.rules.engine import RuleDefinition, evaluate_rule


def source(value, doc):
    return CanonicalField(normalized_value=value, raw_value=str(value), origin=ValueOrigin.EXTRACTED, source_document_id=doc, page=1)


def manual(value):
    return CanonicalField(normalized_value=value, origin=ValueOrigin.MANUAL)


def meta(doc):
    return DocumentMeta(document_id=doc, extraction_id="EX-" + doc, source_hash="a" * 64,
                        shipment_scope="LOT-1", hierarchy="DIRECT", active_confirmed=True,
                        active_evidence="Confirmed source revision by local operator")


def case(mode="AIR"):
    iv = lambda v: source(v, "INV")
    pl = lambda v: source(v, "PL")
    bl = lambda v: source(v, "BILL")
    notice = lambda v: source(v, "AN")
    invoice = Invoice(invoice_number=iv("000INV"), invoice_date=iv(date(2026, 1, 2)),
                      seller=Party(tax_id=iv("000456")),
                      buyer=Party(tax_id=iv("000123")), currency=iv("USD"), incoterm=iv("CIF"),
                      total_amount=iv(Decimal("10.00")), items=[InvoiceItem(
                          item_number=iv("1"), item_code=iv("000P"), description=iv("Pump"),
                          origin=iv("VN"), quantity=iv(Decimal("2")), unit=iv("PCS"),
                          unit_price=iv(Decimal("5.00")), amount=iv(Decimal("10.00")))])
    packing = PackingList(invoice_references=[pl("000INV")], package_count=pl(Decimal("2")),
        package_type=pl("PCS"), gross_weight=pl(Decimal("113")), items=[PackingItem(
        item_code=pl("000P"), description=pl("Pump"), quantity=pl(Decimal("2")), unit=pl("PCS"))])
    transport = TransportDocument(document_number=bl("000BILL"), consignee=Party(tax_id=bl("000123")),
                                  shipper=Party(tax_id=bl("000456")),
                                  package_count=bl(Decimal("2")), package_type=bl("PCS"),
                                  gross_weight=bl(Decimal("113")), eta=bl(date(2026, 1, 4)))
    arrival = ArrivalNotice(meta=meta("AN"), mode=mode, bill_number=notice("000BILL"),
                            actual_pieces=notice(Decimal("2")), package_type=notice("PCS"),
                            gross_weight=notice(Decimal("113")), weight_unit=notice("KG"),
                            eta=notice(date(2026, 1, 4)), actual_arrival=notice(date(2026, 1, 5)),
                            notify_party=Party(tax_id=notice("000123")))
    draft = DeclarationDraft(actor="Local Owner", value_basis="INVOICE_TOTAL",
                             canonical=CustomsDeclaration(declaration_type=manual("E13"), customs_office=manual("CUSTOMS-1"),
                                 importer=Party(tax_id=manual("000123")), exporter=Party(tax_id=manual("000456")),
                                 invoice_references=[manual("000INV")], currency=manual("USD"), delivery_term=manual("CIF"),
                                 total_value=manual(Decimal("10.00")), items=[CustomsDeclarationItem(
                                     line_reference=manual("1"), description=manual("Pump"), origin=manual("VN"),
                                     quantity=manual(Decimal("2")), unit=manual("PCS"), item_value=manual(Decimal("10.00")), hs_code=manual("00123456"))]),
                             invoice_dates={"000INV": manual(date(2026, 1, 2))}, bill_number=manual("000BILL"),
                             actual_pieces=manual(Decimal("2")), gross_weight=manual(Decimal("113")),
                             weight_unit=manual("KG"), package_type=manual("PCS"),
                             eta=manual(date(2026, 1, 4)), actual_arrival=manual(date(2026, 1, 5)))
    if mode == "AIR":
        transport.flight = bl("VN001")
        arrival.flight = notice("VN001")
        draft.flight = manual("VN001")
    else:
        transport.vessel = bl("Synthetic Vessel"); transport.voyage = bl("0001E")
        transport.port_of_loading = bl("AN PLACE A")
        transport.container_numbers = [bl("ABCU0000010")]
        arrival.vessel = notice("Synthetic Vessel"); arrival.voyage = notice("0001E")
        arrival.containers = [notice("ABCU0000010")]; arrival.loading_place = notice("AN PLACE A")
        draft.vessel = manual("Synthetic Vessel"); draft.voyage = manual("0001E")
        draft.containers = [manual("ABCU0000010")]; draft.loading_place_code = manual("EXACT-A")
    return DossierInput(mode=mode, scope="LOT-1", invoices=[InvoiceEvidence(meta=meta("INV"), invoice=invoice)],
                        packing_lists=[PackingEvidence(meta=meta("PL"), packing_list=packing, weight_unit=pl("KG"))],
                        transports=[TransportEvidence(meta=meta("BILL"), transport_document=transport, weight_unit=bl("KG"))],
                        arrival_notices=[arrival], declaration=draft,
                        location_catalog={"AN PLACE A": "EXACT-A", "BILL PLACE B": "EXACT-B"}, location_catalog_version="synthetic-exact-field:1",
                        location_catalog_evidence="Synthetic catalog expressly for declaration loading-place indicator",
                        location_field_definition="SEA_DECLARATION_LOADING_PLACE", location_catalog_reviewed_by="Local Owner",
                        declaration_type_catalog={"E13": "Synthetic procedure context, not legal advice"},
                        customs_office_catalog={"CUSTOMS-1": "Synthetic customs office"},
                        context_catalog_version="synthetic-context:1", context_catalog_evidence="Explicit reviewed synthetic test catalog",
                        context_catalog_reviewed_by="Local Owner",
                        relation_evidence="Documented role relationships confirmed by local Owner",
                        conditional_requirements={"certificate_of_origin": False, "permits": False, "specialized_inspection": False},
                        applicability_evidence={"certificate_of_origin": "Explicit synthetic goods policy", "permits": "Explicit synthetic goods policy", "specialized_inspection": "Explicit synthetic goods policy"},
                        included_costs={"freight": True, "insurance": True}, valuation_evidence="Invoice expressly includes both costs")


def findings(report, field, lane):
    return [f for f in report.checks if f.field_id == field and f.lane == lane]


@pytest.mark.parametrize("field,wrong,fid", [
    ("quantity", Decimal("3"), "DF-21"), ("unit", "SET", "DF-21"),
    ("description", "Other", "DF-22"), ("origin", "CN", "DF-22"),
])
def test_declaration_mismatch_does_not_claim_document_disagreement(field, wrong, fid):
    dossier = case()
    setattr(dossier.declaration.canonical.items[0], field, manual(wrong))
    report = run_checks(dossier)
    assert report.declaration_compliance == report.readiness == "BLOCK"
    assert report.document_reconciliation == "RECONCILED"
    assert findings(report, fid, "A")[0].status == "PASS"
    assert findings(report, fid, "B")[0].status == "ERROR"


def test_disagreeing_items_never_supply_a_winning_quantity():
    dossier = case()
    dossier.packing_lists[0].packing_list.items[0].quantity = source(Decimal("9"), "PL")
    report = run_checks(dossier)
    assert report.document_reconciliation == "OPEN" and report.readiness == "BLOCK"
    assert findings(report, "DF-21", "A")[0].status == "ERROR"
    check = findings(report, "DF-21", "B")[0]
    assert check.status == "NOT_CHECKED" and check.required_value is None


def _many_lines():
    dossier = case()
    invoice = dossier.invoices[0].invoice
    packed = dossier.packing_lists[0].packing_list
    declared = dossier.declaration.canonical
    for index in range(2, 46):
        item = invoice.items[0].model_copy(deep=True)
        item.item_number = source(str(index), "INV")
        item.item_code = source(f"P{index}", "INV")
        invoice.items.append(item)
        row = packed.items[0].model_copy(deep=True)
        row.item_code = source(f"P{index}", "PL")
        packed.items.append(row)
        line = declared.items[0].model_copy(deep=True)
        line.line_reference = manual(str(index))
        declared.items.append(line)
    invoice.total_amount = source(Decimal("450"), "INV")
    declared.total_value = manual(Decimal("450"))
    packed.items.reverse()
    declared.items.reverse()
    return dossier


@pytest.mark.parametrize("missing", ["declaration", "packing", "unmatched"])
def test_incomplete_lot_still_reports_known_packing_discrepancy(missing):
    dossier = _many_lines()
    packed = dossier.packing_lists[0].packing_list
    packed.items[33].quantity = source(Decimal("9"), "PL")
    if missing == "declaration":
        dossier.declaration.canonical.items.pop(0)
    elif missing == "packing":
        packed.items.pop(0)
    else:
        packed.items[0].item_code = source("UNKNOWN", "PL")
    report = run_checks(dossier)
    assert report.readiness == "BLOCK" and report.document_reconciliation == "OPEN"
    checks = findings(report, "DF-21", "A")
    assert any(f.status == "NOT_CHECKED" for f in checks)
    conflict, = [f for f in checks if f.status == "ERROR"]
    assert conflict.calculation["line_reference"] == "12"
    assert {s.value for s in conflict.source_values if s.field_path.endswith(".quantity")} == {2, 9}


def test_single_wrong_line_has_local_evidence_despite_different_source_order():
    dossier = _many_lines()
    dossier.declaration.canonical.items[33].quantity = manual(Decimal("9"))
    report = run_checks(dossier)
    checks = findings(report, "DF-21", "B")
    assert len(checks) == 45 and sum(c.status == "PASS" for c in checks) == 44
    wrong, = [c for c in checks if c.status == "ERROR"]
    assert wrong.calculation["line_reference"] == "12"
    assert wrong.declaration_value["quantity"] == 9 and wrong.required_value["quantity"] == 2
    assert {(v.document_id, v.field_path, v.page) for v in wrong.source_values if v.field_path.endswith(".quantity")} == {
        ("INV", "items[11].quantity", 1), ("PL", "items[33].quantity", 1)}


@pytest.mark.parametrize("mode", ["SEA", "AIR"])
def test_complete_consistent_supported_dossier_is_ready_with_full_coverage(mode):
    dossier = case(mode)
    before = dossier.model_dump_json()
    report = run_checks(dossier)
    assert report.readiness == "READY", [(f.field_id, f.status, f.reason) for f in report.checks if f.status not in ("PASS", "NOT_APPLICABLE")]
    assert report.declaration_compliance == "PASS" and report.document_reconciliation == "RECONCILED"
    assert {f"DF-{i:02}" for i in range(1, 27)} <= set(report.coverage)
    assert dossier.model_dump_json() == before


@pytest.mark.parametrize("declared,expected", [("108", "ERROR"), ("113", "PASS")])
def test_air_awb108_an113_retains_discrepancy_and_required_source(declared, expected):
    dossier = case()
    dossier.transports[0].transport_document.gross_weight.normalized_value = Decimal("108")
    dossier.declaration.gross_weight.normalized_value = Decimal(declared)
    report = run_checks(dossier)
    assert findings(report, "DF-04", "B")[0].status == expected
    assert findings(report, "DF-04", "B")[0].required_source == "AN"
    assert findings(report, "DF-04", "A")[0].discrepancy_state == "OPEN"
    assert report.readiness == "BLOCK"


def test_separate_weigh_ticket_not_required_and_chargeable_cannot_replace_gross():
    dossier = case()
    assert run_checks(dossier).readiness == "READY"
    dossier.arrival_notices[0].chargeable_weight = source(Decimal("113"), "AN")
    dossier.arrival_notices[0].gross_weight = None
    report = run_checks(dossier)
    assert findings(report, "DF-04", "B")[0].status == "NOT_CHECKED"
    assert report.readiness == "BLOCK"


def test_sea_loading_place_follows_an_exact_field_catalog_not_bill():
    dossier = case("SEA")
    dossier.transports[0].transport_document.port_of_loading = source("BILL PLACE B", "BILL")
    dossier.declaration.loading_place_code.normalized_value = "EXACT-B"
    report = run_checks(dossier)
    assert findings(report, "DF-02", "B")[0].status == "ERROR"
    assert findings(report, "DF-02", "B")[0].required_value == "EXACT-A"
    dossier.location_catalog_version = None
    assert findings(run_checks(dossier), "DF-02", "B")[0].status == "NOT_CHECKED"


@pytest.mark.parametrize("change", ["missing", "scope", "hierarchy", "revision", "unit", "review"])
def test_an_identity_scope_revision_and_unit_fail_closed_without_bill_fallback(change):
    dossier = case()
    an = dossier.arrival_notices[0]
    if change == "missing": dossier.arrival_notices.clear()
    elif change == "scope": an.meta.shipment_scope = "OTHER-LOT"
    elif change == "hierarchy": an.meta.hierarchy = "MASTER"
    elif change == "revision": an.meta.active_confirmed = False
    elif change == "unit": an.weight_unit = None
    else: an.meta.requires_review = True
    report = run_checks(dossier)
    assert report.readiness == "BLOCK"
    assert findings(report, "DF-04", "B")[0].status == "NOT_CHECKED"


def test_sea_totals_conflict_has_no_winning_source_or_average():
    dossier = case("SEA")
    dossier.transports[0].transport_document.gross_weight.normalized_value = Decimal("108")
    report = run_checks(dossier)
    source_check = findings(report, "DF-06", "B")[0]
    assert source_check.status == "NOT_CHECKED" and source_check.required_source is None and source_check.required_value is None
    assert findings(report, "DF-06", "A")[0].status == "ERROR"
    assert report.readiness == "BLOCK"


def test_legitimate_role_difference_needs_named_trusted_exception_not_forced_equality():
    dossier = case()
    dossier.invoices[0].invoice.buyer.tax_id.normalized_value = "DIFFERENT-BUYER"
    initial = run_checks(dossier)
    f = next(f for f in initial.checks if f.finding_key == "party-relationships")
    exception = AcceptedException(exception_id="EXCEPTION-1", finding_key=f.finding_key, field_ids=["DF-11"],
        document_ids=[s.document_id for s in f.source_values], differing_values={**{s.document_id + ":" + s.field_path: str(s.value) for s in f.source_values}, "declaration": str(f.declaration_value)},
        reason="Buyer and importer are distinct evidenced roles", evidence=["ROLE-AUTHORITY-1"], accepted_by="Owner",
        accepted_at=datetime.now(timezone.utc), policy_version=initial.policy_version, input_hash=source_snapshot_hash(dossier), authority_confirmed=True)
    dossier.exceptions.append(exception)
    assert run_checks(dossier).readiness == "BLOCK"  # client flag alone cannot authorize
    accepted = run_checks(dossier, authorized_acceptors=frozenset({"Owner"}))
    assert accepted.document_reconciliation == "OPEN_ACCEPTED" and accepted.readiness == "READY"
    assert next(f for f in accepted.checks if f.finding_key == "party-relationships").discrepancy_state == "OPEN"


@pytest.mark.parametrize("fault", [None, "wrong-line-reference", "wrong-packing-relation", "second-party-mismatch"])
def test_multi_invoice_requires_scoped_line_references_and_reconciles_all_roles(fault):
    dossier = case()
    second = dossier.invoices[0].model_copy(deep=True)
    second.meta = meta("INV-2")
    for field in canonical_fields(second):
        field.source_document_id = "INV-2"
    second.invoice.invoice_number = source("000INV-2", "INV-2")
    second.invoice.items[0].item_code = source("000Q", "INV-2")
    dossier.invoices.append(second)

    packing = dossier.packing_lists[0].packing_list
    packing.invoice_references.append(source("000INV-2", "PL"))
    packing.items.append(packing.items[0].model_copy(deep=True))
    packing.items[-1].item_code = source("000Q", "PL")
    declaration = dossier.declaration
    declaration.invoice_dates["000INV-2"] = manual(date(2026, 1, 2))
    declaration.canonical.invoice_references.append(manual("000INV-2"))
    first_line = declaration.canonical.items[0]
    first_line.line_reference = manual("000INV:1")
    second_line = first_line.model_copy(deep=True)
    second_line.line_reference = manual("000INV-2:1")
    declaration.canonical.items.append(second_line)
    declaration.canonical.total_value = manual(Decimal("20.00"))

    if fault == "wrong-line-reference":
        second_line.line_reference = manual("1")
    elif fault == "wrong-packing-relation":
        packing.invoice_references.pop()
    elif fault == "second-party-mismatch":
        second.invoice.seller.tax_id = source("DIFFERENT-SELLER", "INV-2")
    report = run_checks(dossier)
    if fault is None:
        assert report.readiness == "READY", [(f.field_id, f.status) for f in report.checks if f.status in ("ERROR", "NOT_CHECKED")]
    else:
        assert report.readiness == "BLOCK"
        if fault == "second-party-mismatch":
            finding = findings(report, "DF-12", "A")[0]
            assert finding.status == "ERROR"
            assert {item.document_id for item in finding.source_values} == {"INV", "INV-2", "BILL"}
        else:
            assert findings(report, "DF-21", "A")[0].status == "NOT_CHECKED"


def test_critical_not_checked_blocks_and_changed_data_invalidates_old_result():
    dossier = case()
    before = run_checks(dossier)
    dossier.declaration.invoice_dates.clear()
    after = run_checks(dossier)
    assert after.input_hash != before.input_hash and after.readiness == "BLOCK"
    assert findings(after, "DF-14", "B")[0].status == "NOT_CHECKED"
    dossier.declaration.version += 1
    assert dossier_fingerprint(dossier) != after.input_hash


def test_eta_cannot_supply_actual_arrival_and_unknown_conditional_applicability_blocks():
    dossier = case()
    dossier.arrival_notices[0].actual_arrival = None
    assert run_checks(dossier).readiness == "BLOCK"
    dossier = case()
    dossier.conditional_requirements.clear()
    report = run_checks(dossier)
    assert report.readiness == "BLOCK"
    assert all(f.status == "NOT_CHECKED" for f in report.checks if f.field_id == "DF-24")


def test_insured_value_not_premium_and_already_included_cost_cannot_be_added_twice():
    dossier = case()
    dossier.declaration.canonical.insurance = manual(Decimal("1000"))
    assert findings(run_checks(dossier), "DF-19", "B")[0].status == "ERROR"
    dossier.included_costs["insurance"] = False
    dossier.declaration.value_basis = "INVOICE_PLUS_ADJUSTMENTS"
    dossier.invoices[0].invoice.insurance = source(Decimal("1000"), "INV")
    assert findings(run_checks(dossier), "DF-19", "B")[0].status == "NOT_CHECKED"


def test_identifiers_units_decimal_normalization_and_matching_are_conservative():
    assert normalize_identifier(" 000Ab ") == "000Ab"
    assert normalize_identifier(123) is None
    assert normalize_currency(" usd ") == "USD"
    assert normalize_decimal("1,200") is None
    assert normalize_unit("SETS") != normalize_unit("PCS")
    assert weight_in_kg(Decimal("113000"), "G") == Decimal("113")
    assert weight_in_kg(Decimal("113"), None) is None
    dossier = case()
    invoice = dossier.invoices[0].invoice.items
    packing = dossier.packing_lists[0].packing_list.items
    assert match_items(invoice, packing)[0].status == "MATCHED"
    packing.append(packing[0].model_copy(deep=True))
    assert match_items(invoice, packing)[0].status == "AMBIGUOUS"


def test_rule_execution_does_not_eval_code_or_claim_unverified_legal_authority():
    rule = RuleDefinition(rule_id="SYNTHETIC", version="1", category="DATA_VALIDATION", operator="SUM_EQUALS", source="synthetic evidence")
    assert evaluate_rule(rule, [Decimal("2"), Decimal("3")], Decimal("5")) == "PASS"
    assert evaluate_rule(rule, [Decimal("NaN")], Decimal("5")) == "NOT_CHECKED"
    legal = RuleDefinition(rule_id="UNVERIFIED", version="1", category="LEGAL", operator="EXACT", source="https://example.invalid/unverified")
    assert evaluate_rule(legal, "x", "x") == "NOT_CHECKED"
    with pytest.raises(ValueError):
        RuleDefinition(rule_id="BAD", version="1", category="INTERNAL_POLICY", operator="eval", source="none")


def test_reviewed_manual_transport_unit_with_exact_source_is_eligible():
    dossier = case()
    dossier.transports[0].weight_unit = manual("KG")
    dossier.transports[0].weight_unit.source_document_id = "BILL"
    dossier.transports[0].meta.reviewed_by = "Local Owner"
    assert run_checks(dossier).readiness == "READY"


@pytest.mark.parametrize("defect", ["missing_actor", "missing_source", "inferred"])
def test_manual_source_fact_without_audit_actor_or_lineage_is_not_trusted(defect):
    dossier = case()
    record = dossier.transports[0]
    record.weight_unit = manual("KG")
    record.weight_unit.source_document_id = "BILL"
    record.meta.reviewed_by = "Local Owner"
    if defect == "missing_actor":
        record.meta.reviewed_by = None
    elif defect == "missing_source":
        record.weight_unit.source_document_id = None
    else:
        record.weight_unit.origin = ValueOrigin.INFERRED
    assert run_checks(dossier).readiness == "BLOCK"


def test_actual_arrival_flag_needs_explicit_applicability_evidence():
    dossier = case()
    dossier.require_actual_arrival = False
    dossier.arrival_notices[0].actual_arrival = None
    dossier.declaration.actual_arrival = None
    assert run_checks(dossier).readiness == "BLOCK"
    dossier.applicability_evidence["actual_arrival"] = "Checking future-arrival draft before actual event; ETA only in this confirmed workflow"
    assert run_checks(dossier).readiness == "READY"


@pytest.mark.parametrize("field,number", [("actual_pieces", "-1"), ("actual_pieces", "1.5"), ("gross_weight", "-113")])
def test_matching_negative_weights_counts_and_fractional_pieces_never_ready(field, number):
    dossier = case()
    setattr(dossier.arrival_notices[0], field, source(Decimal(number), "AN"))
    setattr(dossier.declaration, field, manual(Decimal(number)))
    setattr(dossier.transports[0].transport_document, "package_count" if field == "actual_pieces" else field, source(Decimal(number), "BILL"))
    report = run_checks(dossier)
    assert report.readiness == "BLOCK"
    assert next(f for f in report.checks if f.field_id == "NUMERIC-GATES").status == "ERROR"


def test_zero_quantities_and_zero_weight_remain_valid_physical_numbers():
    dossier = case()
    for record, field in [(dossier.arrival_notices[0], "actual_pieces"), (dossier.arrival_notices[0], "gross_weight"),
                          (dossier.transports[0].transport_document, "package_count"), (dossier.transports[0].transport_document, "gross_weight"),
                          (dossier.packing_lists[0].packing_list, "package_count"), (dossier.packing_lists[0].packing_list, "gross_weight"),
                          (dossier.declaration, "actual_pieces"), (dossier.declaration, "gross_weight")]:
        getattr(record, field).normalized_value = Decimal("0.00")
    assert run_checks(dossier).readiness == "READY"


@pytest.mark.parametrize("mode, weight_id", [("AIR", "DF-04"), ("SEA", "DF-06")])
def test_packing_gross_needs_units_and_converts_exactly(mode, weight_id):
    dossier = case(mode)
    packing = dossier.packing_lists[0]
    packing.weight_unit = source("G", "PL")
    packing.packing_list.gross_weight = source(Decimal("113000"), "PL")
    assert run_checks(dossier).readiness == "READY"
    packing.weight_unit = None
    report = run_checks(dossier)
    assert report.readiness == "BLOCK"
    assert next(f for f in report.checks if f.finding_key == f"{weight_id}:packing-totals").status == "NOT_CHECKED"


@pytest.mark.parametrize("mode", ["AIR", "SEA"])
def test_net_weight_above_original_gross_blocks(mode):
    dossier = case(mode)
    dossier.arrival_notices[0].net_weight = source(Decimal("5000"), "AN")
    report = run_checks(dossier)
    assert report.readiness == "BLOCK"
    assert next(f for f in report.checks if f.finding_key == "net-gross:AN").status == "ERROR"


def test_net_weight_reconciliation_uses_net_fields_and_each_documents_explicit_unit():
    dossier = case()
    dossier.arrival_notices[0].net_weight = source(Decimal("100"), "AN")
    packing = dossier.packing_lists[0]
    packing.weight_unit = source("G", "PL")
    packing.packing_list.gross_weight = source(Decimal("113000"), "PL")
    packing.packing_list.net_weight = source(Decimal("100000"), "PL")
    assert run_checks(dossier).readiness == "READY"
    packing.packing_list.net_weight = source(Decimal("99999"), "PL")
    report = run_checks(dossier)
    assert report.readiness == "BLOCK"
    finding = next(f for f in report.checks if f.field_id == "WEIGHT-NET-RECONCILIATION")
    assert finding.status == "ERROR"
    assert {s.raw_value for s in finding.source_values if s.field_path == "net_weight"} == {"100", "99999"}


def test_supplied_model_identity_keeps_leading_zeros_and_checks_the_exact_invoice_line():
    dossier = case()
    dossier.invoices[0].invoice.items[0].model = source("0007", "INV")
    identifiers = DeclaredItemIdentifiers(item_code=manual("000P"), model=manual("0007"))
    dossier.declaration.item_identifiers = {"1": identifiers}
    assert run_checks(dossier).readiness == "READY"
    identifiers.model = manual("7")
    report = run_checks(dossier)
    assert report.readiness == "BLOCK"
    finding = next(f for f in report.checks if f.finding_key == "declared-item:0:model")
    assert finding.status == "ERROR" and finding.required_value == "0007"
    assert finding.source_values[0].field_path == "items[0].model"


@pytest.mark.parametrize("field, key", [
    ("transport reference", "declared-bill-references"),
    ("SEA loading-place name", "declared-loading-place-name"),
    ("invoice date reference", "unexpected-invoice-date-reference"),
])
def test_conflicting_secondary_declaration_fields_cannot_be_ignored(field, key):
    dossier = case("SEA")
    if field == "transport reference":
        dossier.declaration.canonical.transport_references = [manual("WRONG-BILL")]
    elif field == "SEA loading-place name":
        dossier.declaration.loading_place_name = manual("BILL PLACE B")
    else:
        dossier.declaration.invoice_dates["UNRELATED-INV"] = manual(date(2026, 1, 2))
    report = run_checks(dossier)
    assert report.readiness == "BLOCK"
    assert next(f for f in report.checks if f.finding_key == key).status == "ERROR"


def test_offsetting_totals_in_two_invoices_cannot_cancel_document_errors():
    dossier = case()
    first = dossier.invoices[0]
    second = first.model_copy(deep=True)
    second.meta.document_id = "INV-2"
    second.meta.extraction_id = "EX-INV-2"
    from customs_ai.domain.dossier import canonical_fields
    for field in canonical_fields(second):
        field.source_document_id = "INV-2"
    second.invoice.invoice_number.normalized_value = "000INV-2"
    first.invoice.total_amount.normalized_value = Decimal("9")
    second.invoice.total_amount.normalized_value = Decimal("11")
    dossier.invoices.append(second)
    report = run_checks(dossier)
    arithmetic = [f for f in report.checks if f.finding_key.startswith("invoice-arithmetic:")]
    assert len(arithmetic) == 2 and all(f.status == "ERROR" for f in arithmetic)
    assert report.readiness == "BLOCK"


def test_duplicate_declaration_line_references_and_extra_packing_items_block():
    dossier = case()
    dossier.declaration.canonical.items.append(dossier.declaration.canonical.items[0].model_copy(deep=True))
    dossier.invoices[0].invoice.items.append(dossier.invoices[0].invoice.items[0].model_copy(deep=True))
    dossier.packing_lists[0].packing_list.items.append(dossier.packing_lists[0].packing_list.items[0].model_copy(deep=True))
    assert run_checks(dossier).readiness == "BLOCK"
    dossier = case()
    additional = dossier.packing_lists[0].packing_list.items[0].model_copy(deep=True)
    additional.item_code.normalized_value = "UNDECLARED-EXTRA"
    dossier.packing_lists[0].packing_list.items.append(additional)
    assert findings(run_checks(dossier), "DF-21", "A")[0].status == "NOT_CHECKED"


def test_sea_correct_declaration_keeps_bill_loading_place_conflict_open():
    dossier = case("SEA")
    dossier.transports[0].transport_document.port_of_loading.normalized_value = "BILL PLACE B"
    report = run_checks(dossier)
    assert findings(report, "DF-02", "B")[0].status == "PASS"
    assert findings(report, "DF-02", "A")[0].discrepancy_state == "OPEN"
    assert report.readiness == "BLOCK"


@pytest.mark.parametrize("defect", ["blank_catalog", "blank_valuation", "blank_relationship", "blank_tax_ids", "unresolved_invoice_reference", "unknown_currency"])
def test_blank_unknown_or_unresolved_critical_data_cannot_pass(defect):
    dossier = case("SEA" if defect == "blank_catalog" else "AIR")
    if defect == "blank_catalog":
        dossier.location_catalog["AN PLACE A"] = ""
        dossier.declaration.loading_place_code.normalized_value = ""
        with pytest.raises(ValueError):
            run_checks(dossier)  # strict revalidation rejects malformed catalog before evaluation
        return
    elif defect == "blank_valuation":
        dossier.valuation_evidence = "   "
    elif defect == "blank_relationship":
        dossier.relation_evidence = "   "
    elif defect == "blank_tax_ids":
        dossier.declaration.canonical.importer.tax_id.normalized_value = "   "
    elif defect == "unresolved_invoice_reference":
        dossier.declaration.canonical.invoice_references[0].normalized_value = None
    else:
        dossier.invoices[0].invoice.currency.normalized_value = "ZZZ"
        dossier.declaration.canonical.currency.normalized_value = "ZZZ"
    assert run_checks(dossier).readiness == "BLOCK"


def test_supplied_tax_fields_are_explicit_unsupported_critical_coverage():
    dossier = case()
    dossier.declaration.canonical.items[0].tax_fields.append(manual("VAT=10%"))
    report = run_checks(dossier)
    assert report.coverage["DF-26-TAX"] == "NOT_CHECKED" and report.readiness == "BLOCK"


def test_required_permit_reference_must_match_actual_source_evidence():
    from customs_ai.domain.dossier import SupportingEvidence
    dossier = case()
    dossier.conditional_requirements["permits"] = True
    dossier.supporting_documents.append(SupportingEvidence(meta=meta("PERMIT"), kind="PERMIT", references=[source("PERMIT-0001", "PERMIT")]))
    dossier.declaration.canonical.items[0].permit_references = [manual("WRONG-0001")]
    assert run_checks(dossier).readiness == "BLOCK"
    dossier.declaration.canonical.items[0].permit_references = [manual("PERMIT-0001")]
    assert run_checks(dossier).readiness == "READY"


def test_decimal_arithmetic_does_not_silently_round_large_precise_values():
    from customs_ai.normalization.core import exact_product, exact_sum
    large = Decimal("123456789012345678901234567890.12345678")
    assert exact_product(large, Decimal("1")) == large
    assert exact_sum([large, Decimal("0.00000001")]) == Decimal("123456789012345678901234567890.12345679")
    dossier = case()
    invoice = dossier.invoices[0].invoice
    invoice.items[0].quantity.normalized_value = Decimal("1")
    invoice.items[0].unit_price.normalized_value = large
    invoice.items[0].amount.normalized_value = large
    invoice.total_amount.normalized_value = large
    dossier.packing_lists[0].packing_list.items[0].quantity.normalized_value = Decimal("1")
    dossier.declaration.canonical.items[0].quantity.normalized_value = Decimal("1")
    dossier.declaration.canonical.items[0].item_value.normalized_value = large
    dossier.declaration.canonical.total_value.normalized_value = large
    report = run_checks(dossier)
    assert report.readiness == "READY"


def test_versioned_registry_is_used_and_default_path_is_cwd_independent(monkeypatch, tmp_path):
    from customs_ai.rules.engine import load_rule_registry
    registry = load_rule_registry()
    assert registry.registry_version == "data-validation:1"
    assert registry.rule("DV-INVOICE-TOTAL").operator == "SUM_EQUALS"
    monkeypatch.chdir(tmp_path)
    assert load_rule_registry() == registry
    report = run_checks(case())
    assert report.registry_version == registry.registry_version
    assert next(f for f in report.checks if f.finding_key == "invoice-arithmetic:INV").rule_id == "DV-INVOICE-TOTAL"


@pytest.mark.parametrize("defect", ["duplicate_rule", "unknown_root", "wrong_operator", "source_policy_override", "blank_version"])
def test_registry_cannot_silently_replace_required_rules_or_operational_policy(defect, tmp_path):
    import yaml
    from customs_ai.rules.engine import load_rule_registry
    data = load_rule_registry().model_dump(mode="json")
    if defect == "duplicate_rule":
        data["rules"].append(data["rules"][0])
    elif defect == "unknown_root":
        data["missing_AN_fallback"] = "BILL"
    elif defect == "wrong_operator":
        data["rules"][0]["operator"] = "EXACT"
    elif defect == "source_policy_override":
        data["rules"][0]["category"] = "INTERNAL_POLICY"
    else:
        data["rules"][0]["version"] = "   "
    path = tmp_path / "registry.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    with pytest.raises(ValueError):
        load_rule_registry(path)


@pytest.mark.parametrize("text", ["registry_version: 1\nregistry_version: 1\n", "rules: [", "[]", "!!python/object/apply:os.system ['forbidden']", "rules: {<<: {anything: value}}"])
def test_registry_duplicate_keys_malformed_and_unsafe_yaml_fail_closed(text, tmp_path):
    from customs_ai.rules.engine import load_rule_registry
    path = tmp_path / "registry.yaml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError):
        load_rule_registry(path)


def test_registry_failure_blocks_readiness_instead_of_using_hidden_fallback(monkeypatch):
    import customs_ai.checks.engine as engine
    def unavailable():
        raise ValueError("Synthetic registry failure")
    monkeypatch.setattr(engine, "load_rule_registry", unavailable)
    report = engine.run_checks(case())
    assert report.readiness == "BLOCK" and report.registry_version is None
    assert report.coverage["RULE-REGISTRY"] == "NOT_CHECKED"


@pytest.mark.parametrize("defect", ["procedure", "office", "version", "evidence", "reviewer"])
def test_unknown_or_unevidenced_declaration_context_catalog_is_not_checked(defect):
    dossier = case()
    if defect == "procedure":
        dossier.declaration.canonical.declaration_type.normalized_value = "UNVERIFIED-CODE"
    elif defect == "office":
        dossier.declaration.canonical.customs_office.normalized_value = "UNVERIFIED-OFFICE"
    elif defect == "version":
        dossier.context_catalog_version = None
    elif defect == "evidence":
        dossier.context_catalog_evidence = None
    else:
        dossier.context_catalog_reviewed_by = None
    report = run_checks(dossier)
    assert report.readiness == "BLOCK" and report.coverage["DF-25"] == "NOT_CHECKED"


@pytest.mark.parametrize("defect", ["field_definition", "evidence", "reviewer"])
def test_sea_location_catalog_requires_exact_indicator_and_review_evidence(defect):
    dossier = case("SEA")
    if defect == "field_definition":
        dossier.location_field_definition = "PORT_OF_LOADING"
    elif defect == "evidence":
        dossier.location_catalog_evidence = None
    else:
        dossier.location_catalog_reviewed_by = None
    assert findings(run_checks(dossier), "DF-02", "B")[0].status == "NOT_CHECKED"


def test_negative_source_page_cannot_be_treated_as_valid_physical_provenance():
    dossier = case()
    dossier.arrival_notices[0].gross_weight.page = -1
    assert run_checks(dossier).readiness == "BLOCK"


def test_air_bill_only_container_and_supplied_unsupported_seals_cannot_disappear():
    dossier = case()
    dossier.transports[0].transport_document.container_numbers = [source("EXPLICIT-AIR-ULD", "BILL")]
    assert run_checks(dossier).readiness == "BLOCK"
    dossier = case()
    dossier.transports[0].transport_document.seal_numbers = [source("000SEAL", "BILL")]
    report = run_checks(dossier)
    assert report.readiness == "BLOCK" and report.coverage["DF-10-SEALS"] == "NOT_CHECKED"
