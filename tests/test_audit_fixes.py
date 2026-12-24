"""Regression tests for the 24 Dec 2026 audit fixes (local trust release)."""

import copy

import pytest

from investor_fit.checklist import check as checklist_check
from investor_fit.evidence import check as evidence_check
from investor_fit.finmodel.assumptions import EXAMPLE, AssumptionError, normalize
from investor_fit.finmodel.review import assess_projections
from investor_fit.matching import evaluate
from investor_fit.profile import ProfileError, make_profile


def evidence(facts_by_year, bank=None):
    facts = []
    for period, vals in facts_by_year.items():
        for metric, value in vals.items():
            facts.append({"metric": metric, "period": period, "value": value, "document": "afs"})
    data = {"currency": "GHS", "as_of": "2026-12-24",
            "documents": [{"id": "afs", "name": "Audited accounts.pdf", "type": "audited_accounts",
                           "currency": "GHS", "unit": 1, "signed": True, "audited": True,
                           "audit_opinion": "unqualified"}],
            "facts": facts}
    if bank:
        data["bank"] = bank
    return data


CLEAN = dict(revenue=1000, cogs=400, gross_profit=600, operating_expenses=200, ebitda=400,
             depreciation=50, ebit=350, interest=50, profit_before_tax=300, tax=75, net_income=225,
             cash=100, receivables=100, inventory=100, ppe_net=500, total_assets=800,
             payables=100, total_debt=200, total_liabilities=300, equity=500,
             cfo=250, cfi=-100, cff=-50, net_change_in_cash=100, opening_cash=0)


def issues(report):
    return [x["issue"] for x in report["items"]]


def test_clean_identity_chain_raises_no_inconsistency():
    r = evidence_check(evidence({"2024": CLEAN, "2025": {**CLEAN, "opening_cash": 100,
                                                         "equity": 725, "total_assets": 1025,
                                                         "total_liabilities": 300}}))
    bad = [i for i in issues(r) if "does not add up" in i or "do not add up" in i]
    assert bad == []


def test_seeded_income_statement_errors_are_caught():
    # The audit probe: operating expenses and interest that cannot produce the
    # reported EBITDA / profit before tax.
    bad = dict(CLEAN, operating_expenses=999, ebitda=500, depreciation=10, ebit=490,
               interest=999, profit_before_tax=480, tax=0, net_income=480)
    found = " | ".join(issues(evidence_check(evidence({"2024": bad, "2025": bad}))))
    assert "EBITDA does not add up" in found
    assert "Profit before tax does not add up" in found


def test_ebit_and_cash_flow_identities():
    bad = dict(CLEAN, ebit=999, cfo=250, cfi=-100, cff=-50, net_change_in_cash=999)
    found = " | ".join(issues(evidence_check(evidence({"2024": bad, "2025": CLEAN}))))
    assert "EBIT does not add up" in found
    assert "Cash-flow sections do not add up" in found


def test_copied_interest_flagged_when_debt_moves():
    y2 = dict(CLEAN, total_debt=400, total_liabilities=500, equity=300)  # interest identical, debt doubled
    found = " | ".join(issues(evidence_check(evidence({"2024": CLEAN, "2025": y2}))))
    assert "Interest in 2025 is identical to 2024" in found


def test_cost_reclassification_flagged():
    y1 = dict(CLEAN)  # gross margin 60%, opex 20% of revenue
    y2 = dict(CLEAN, cogs=250, gross_profit=750, operating_expenses=350, ebitda=400)
    found = " | ".join(issues(evidence_check(evidence({"2024": y1, "2025": y2}))))
    assert "Cost classification may have changed" in found


def test_receivables_triangulation_caveat():
    y1 = dict(CLEAN, revenue=1000, receivables=100)
    y2 = dict(CLEAN, revenue=1100, cogs=440, gross_profit=660, receivables=200)
    bank = {"account": "Main", "currency": "GHS",
            "months": [{"month": f"2025-{m:02d}", "deposits": 1100 / 12, "withdrawals": 80,
                        "closing_balance": 100} for m in range(1, 13)]}
    found = " | ".join(issues(evidence_check(evidence({"2024": y1, "2025": y2}, bank=bank))))
    assert "Receivables grew much faster than sales" in found


# ------------------------------------------------------------------ matching

COMPANY = {"country": "GH", "sector": "agribusiness", "stage": "growth", "amount_usd": 500_000,
           "instruments_wanted": ["working_capital"], "annual_revenue_usd": 1_200_000,
           "years_operating": 4, "audited_years": 2, "impact_focus": True,
           "documents": ["tax return 2025", "management accounts 2025"]}


def funder(**kw):
    base = {"id": "t", "name": "Test", "type": "impact_fund", "geographies": ["GH"],
            "sectors": ["agribusiness"], "stages": ["growth"], "instruments": ["debt"],
            "ticket_min_usd": 100_000, "ticket_max_usd": 2_000_000,
            "requirements": {"other": []}, "direct_application": True,
            "source_urls": ["https://example.org"], "confidence": "high",
            "last_checked": "2026-12-01", "verification_status": "human_reviewed"}
    base.update(kw)
    return base


def test_confidence_score_separate_from_fit():
    good = evaluate(COMPANY, funder())
    weak = evaluate(COMPANY, funder(confidence="medium", verification_status="needs_human_review",
                                    last_checked="2026-10-12", ticket_min_usd=None,
                                    ticket_max_usd=None, stages=[]))
    assert good["confidence_score"] == 100
    assert weak["confidence_score"] < good["confidence_score"] - 40
    assert weak["confidence_reasons"]
    assert "fit_score" in weak  # existing field preserved


def test_unstructured_requirements_block_ready():
    r = evaluate(COMPANY, funder(requirements={"other": ["Collateral cover at least 1.2x"]}))
    assert r["readiness"] == "check_first"
    assert r["other_requirements_to_confirm"]


def test_document_qualifiers_in_matching():
    r = evaluate(COMPANY, funder(required_documents=["Tax clearance certificate", "Audited accounts"]))
    docs = {d["document"]: d["status"] for d in r["documents"]}
    assert docs == {"Tax clearance certificate": "missing", "Audited accounts": "missing"}


# ------------------------------------------------------------------ review

def test_projection_validation_clean_errors():
    with pytest.raises(ValueError, match="revenue\\[1\\] must be a finite number"):
        assess_projections({"revenue": [100, "x", 300], "ebitda": [10, 20, 30]})
    with pytest.raises(ValueError, match="ebitda has 1 value"):
        assess_projections({"revenue": [100, 200, 300], "ebitda": [10]})
    with pytest.raises(ValueError, match="ask.amount"):
        assess_projections({"revenue": [100, 200, 300], "ebitda": [10, 20, 30],
                            "ask": {"amount": "lots"}})
    with pytest.raises(ValueError, match="must not be negative"):
        assess_projections({"revenue": [100, -5, 300], "ebitda": [10, 20, 30]})
    ok = assess_projections({"revenue": [100, 110, 121], "ebitda": [20, 22, 24]})
    assert ok["verdict"]


# ------------------------------------------------------------------ profile / checklist

@pytest.mark.parametrize("patch", [
    {"amount_usd": 0}, {"amount_usd": -5}, {"annual_revenue_usd": -1},
    {"years_operating": -1}, {"audited_years": -1},
    {"years_operating": 2, "audited_years": 5},
    {"impact_focus": "yes"}, {"amount_usd": True},
])
def test_profile_range_and_type_validation(patch):
    with pytest.raises(ProfileError):
        make_profile({**COMPANY, **patch})


def test_checklist_document_qualifiers():
    cl = {"items": [{"type": "document", "document": "Tax clearance certificate"},
                    {"type": "document", "document": "Audited accounts"},
                    {"type": "document", "document": "Tax return"}]}
    r = checklist_check(cl, {}, ["Tax return 2025", "Management accounts 2025"])
    status = {i["requirement"]: i["status"] for i in r["items"]}
    assert status == {"Tax clearance certificate": "missing", "Audited accounts": "missing",
                      "Tax return": "met"}
    r2 = checklist_check(cl, {}, ["Tax clearance certificate 2026", "Audited accounts 2025 (signed)"])
    status2 = {i["requirement"]: i["status"] for i in r2["items"]}
    assert status2["Tax clearance certificate"] == "met"
    assert status2["Audited accounts"] == "met"


# ------------------------------------------------------------------ assumptions

@pytest.mark.parametrize("mutate", [
    lambda a: a["revenue_streams"][0].update(volume=-1),
    lambda a: a["revenue_streams"][0].update(price=-1),
    lambda a: a["fixed_costs"][0].update(amount=-1),
    lambda a: a.update(receivable_days=400),
    lambda a: a.update(tax_rate=-0.1),
    lambda a: a["new_debt"].update(interest_rate=-0.05),
    lambda a: a["new_debt"].update(drawdown_year=99),
    lambda a: a.update(new_equity={"amount": 1000, "year": 99}),
    lambda a: a["opening_balance"].update(inventory=-5),
    lambda a: a.update(minimum_dscr=0),
])
def test_assumption_guardrails(mutate):
    a = copy.deepcopy(EXAMPLE)
    mutate(a)
    with pytest.raises(AssumptionError):
        normalize(a)


def test_examples_still_normalise():
    from investor_fit.finmodel.assumptions import EXAMPLE_FX

    normalize(copy.deepcopy(EXAMPLE))
    normalize(copy.deepcopy(EXAMPLE_FX))
