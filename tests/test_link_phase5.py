import json
from pathlib import Path

from investor_fit.data import load_funders
from investor_fit.link import run_investor_link, write_report

ROOT = Path(__file__).resolve().parent.parent


def funder(**kw):
    base = {"id": "fictional", "name": "Fictional Fund", "type": "impact_fund",
            "geographies": ["GH"], "sectors": ["agribusiness"], "stages": ["growth"],
            "instruments": ["equity", "debt"], "ticket_min_usd": 100_000,
            "ticket_max_usd": 2_000_000,
            "requirements": {"impact_required": None, "other": []},
            "direct_application": True, "source_urls": ["https://example.org"],
            "confidence": "high", "last_checked": "2026-12-01",
            "verification_status": "needs_human_review"}
    base.update(kw)
    return base


def data(**kw):
    base = {"as_of": "2026-12-28",
            "company": {"country": "GH", "sector": "agribusiness", "stage": "growth",
                        "annual_revenue_usd": 1_200_000, "years_operating": 4,
                        "audited_years": 2, "impact_focus": True},
            "capital": {"amount": 447_214, "currency": "USD",
                        "instruments_wanted": ["equity"],
                        "use_of_proceeds": [{"use": "plant", "amount": 447_214,
                                             "approved": True}]},
            "evidence": {"completeness": {"score": 1.0}, "flags": []},
            "model": {"currency": "USD", "flags": [],
                      "historical": [{"normalised": {"revenue": 1_000_000, "ebitda": 200_000}}],
                      "forecast": [{"period": "2027",
                                    "income_statement": {"revenue": 1_100_000, "ebitda": 220_000,
                                                         "interest": 20_000},
                                    "balance_sheet": {"cash": 50_000, "debt": 400_000},
                                    "cash_flow": {"debt_repayment": 80_000}}]},
            "valuation": {"currency": "USD", "weighted_equity_value": 447_214, "flags": []}}
    base.update(kw)
    return base


def test_golden_unknown_impact_earns_no_fit_points():
    # Sector30+stage20+ticket20(log midpoint)+geography15 = 85; impact unknown 0.
    r = run_investor_link(data(), funders=[funder()])
    m = r["shortlist"][0]
    assert m["fit_score"] == 85 and m["fit_coverage"] == 0.85
    assert m["fit_score_known_basis"] == 100 and m["unknown_criteria"] == ["impact"]
    assert m["needs_human_review"] is True and m["confidence_score"] == 80


def test_stale_thresholds_lower_confidence_not_fit():
    fresh = run_investor_link(data(), funders=[funder(last_checked="2026-09-29")])["shortlist"][0]
    stale = run_investor_link(data(), funders=[funder(last_checked="2026-09-28")])["shortlist"][0]
    very = run_investor_link(data(), funders=[funder(last_checked="2026-06-30")])["shortlist"][0]
    assert (fresh["data_age_days"], fresh["data_freshness"]) == (90, "fresh")
    assert (stale["data_age_days"], stale["data_freshness"]) == (91, "stale")
    assert (very["data_age_days"], very["data_freshness"]) == (181, "very_stale")
    assert fresh["fit_score"] == stale["fit_score"] == very["fit_score"]
    assert fresh["confidence_score"] > stale["confidence_score"] > very["confidence_score"]


def test_unknown_hard_criteria_unconfirmed_not_shortlisted():
    r = run_investor_link(data(), funders=[funder(geographies=[])])
    assert not r["shortlist"] and not r["excluded"]
    assert r["unconfirmed"][0]["unknown_fields"] == ["geographies"]


def test_capital_fx_use_gap_and_implied_ownership():
    d = data(capital={"amount": 400_000, "currency": "EUR",
                      "fx_rate_to_usd": {"value": 1.1, "approved": True, "evidence": "memo"},
                      "instruments_wanted": ["equity"],
                      "use_of_proceeds": [{"use": "plant", "amount": 300_000, "approved": True}]},
             valuation={"currency": "EUR", "weighted_equity_value": 400_000, "flags": []})
    r = run_investor_link(d, funders=[funder()])
    assert round(r["capital"]["amount_usd"], 2) == 440_000
    assert r["capital"]["use_gap"] == 100_000 and not r["capital"]["use_of_funds_defined"]
    assert r["derived"]["implied_new_money_ownership"] == 0.5
    assert any(f["issue"].startswith("Use of proceeds does not sum") for f in r["flags"])


def test_unapproved_fx_is_not_invented():
    d = data(capital={"amount": 400_000, "currency": "EUR", "instruments_wanted": ["equity"],
                      "use_of_proceeds": [{"use": "plant", "amount": 400_000, "approved": True}]})
    r = run_investor_link(d, funders=[funder()])
    assert r["capital"]["amount_usd"] is None
    assert "ticket" in r["shortlist"][0]["unknown_criteria"]


def test_derived_dscr_cagr_and_objections():
    r = run_investor_link(data(), funders=[funder()])
    assert r["derived"]["dscr_min"] == 2.2  # 220k/(20k+80k)
    assert round(r["derived"]["revenue_cagr"], 4) == 0.1
    assert round(r["derived"]["debt_to_ebitda_max"], 4) == 1.8182


def test_upstream_high_flag_downgrades_readiness():
    d = data(valuation={"currency": "USD", "weighted_equity_value": 447_214,
                        "flags": [{"severity": "high", "category": "valuation",
                                   "issue": "Terminal value dominates", "detail": "80%",
                                   "ask": "Cross-check"}]})
    m = run_investor_link(d, funders=[funder()])["shortlist"][0]
    assert m["readiness"] == "check_first"
    assert any("Terminal value" in g["requirement"] for g in m["gaps"])


def test_ranking_exclusions_report_and_builtin_e2e(tmp_path):
    weak = funder(id="weak", name="Weak Fund", geographies=["west_africa"],
                  sectors=["any"], stages=[], ticket_min_usd=None, ticket_max_usd=None)
    out = funder(id="out", name="Out Fund", geographies=["KE"])
    r = run_investor_link(data(), funders=[weak, funder(), out])
    assert [m["name"] for m in r["shortlist"]] == ["Fictional Fund", "Weak Fund"]
    assert r["excluded"][0]["reason"] == "geography"
    report = tmp_path / "link.md"
    write_report(r, report)
    assert "needs human review: True" in report.read_text()
    example = json.loads((ROOT / "examples/fictional-investor-link.json").read_text())
    live = run_investor_link(example, funders=load_funders())
    assert live["funders_screened"] == 22 and live["matches_found"] >= 1
    assert all(m["needs_human_review"] for m in live["shortlist"])
    assert all(m["data_freshness"] == "fresh" for m in live["shortlist"])
