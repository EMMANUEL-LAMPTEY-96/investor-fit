"""Golden end-to-end test: one fictional company through Phases 1-5.

Planted errors must be caught, reviewer decisions must be explicit, and
the headline numbers are hand-checkable from the demo inputs.
"""
from pathlib import Path

import pytest

from investor_fit.demo import render_report, run_demo

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    out = tmp_path_factory.mktemp("demo-output")
    return run_demo(out), out


def test_extraction_review_gate_and_planted_conflicts(demo):
    summary, _ = demo
    extraction = summary["extraction"]
    assert extraction["candidates"] == 13
    assert extraction["approved_facts"] == 11
    # The period-less cash figure stays pending and never enters the model.
    assert extraction["pending_after_review"] == 1
    issues = [f["issue"] for f in extraction["flags"]]
    assert any("no extractable text" in issue for issue in issues)  # scanned, no OCR
    assert any("Conflicting extracted revenue FY2025" in issue for issue in issues)


def test_intake_catches_planted_errors_then_corrections_clear_them(demo):
    summary, _ = demo
    before = {(f["severity"], f["issue"])
              for f in summary["evidence_before_correction"]["flags"]}
    assert ("critical", "Balance sheet does not balance in FY2025") in before
    assert ("high", "Gross profit does not add up in FY2025") in before
    # After the named reviewer's explicit corrections only the planted
    # missing documents remain: tax return and readable bank statement.
    after = summary["evidence"]
    assert [f["issue"] for f in after["flags"]] == [
        "Missing bank statements", "Missing tax returns"]
    assert after["completeness"]["required_present"] == 5
    assert after["completeness"]["required_total"] == 7
    assert after["completeness"]["missing_types"] == ["tax_return", "bank_statement"]
    assert after["register_entries"] == 11


def test_model_normalisation_and_balance(demo):
    summary, _ = demo
    history = summary["model"]["historical"][0]
    assert history["reported"]["ebitda"] == 310_000
    assert history["normalised"]["ebitda"] == 330_000  # owner one-off removed
    assert history["normalised"]["net_income"] == 244_000
    assert summary["model"]["forecast_periods"] == [
        "2026", "2027", "2028", "2029", "2030"]
    assert summary["model"]["all_years_balance"] is True
    assert summary["model"]["flags"] == []


def test_valuation_sensitivity_scenarios_reverse(demo):
    summary, _ = demo
    valuation = summary["valuation"]
    assert valuation["free_cash_flows"][0] == pytest.approx(215_000)
    bases = {row["method"]: row["base"] for row in valuation["football_field"]}
    assert bases["net_asset"] == pytest.approx(150_000)
    assert bases["multiples"] == pytest.approx(2_145_000)  # median 6.5 x 330k
    assert bases["dcf"] == pytest.approx(3_789_754.91, abs=0.01)
    # 0.5*DCF + 0.2*NAV + 0.3*multiples, reviewer-approved weights.
    assert valuation["weighted_equity_value"] == pytest.approx(2_568_377.45, abs=0.01)
    assert valuation["flags"] == []
    sensitivity = valuation["sensitivity"]
    assert sensitivity["wacc_values"][2] == 0.12
    assert sensitivity["equity_values"][2][2] == pytest.approx(bases["dcf"], abs=0.01)
    scenarios = {s["name"]: s["equity_value"] for s in valuation["scenarios"]}
    assert scenarios["downside"] < bases["dcf"] < scenarios["upside"]
    assert valuation["reverse"]["implied_fcf_scale"] == pytest.approx(0.5277, abs=0.001)


def test_investor_link_dated_funder_data(demo):
    summary, _ = demo
    link = summary["investor_link"]
    assert link["funders_screened"] == 22
    assert link["matches_found"] == 14
    assert link["excluded"] == 8
    top = link["shortlist"][0]
    assert top["name"] == "Aruwa Capital Management"
    assert top["fit_score"] == 96
    assert top["confidence_score"] == 55  # fit and confidence stay separate
    assert top["readiness"] == "check_first"  # evidence pack incomplete
    assert top["last_checked"] == "2026-10-12"
    assert top["data_age_days"] == 81
    assert top["needs_human_review"] is True
    assert all(r["needs_human_review"] for r in link["shortlist"])
    assert link["derived"]["evidence_completeness"] == pytest.approx(5 / 7, abs=0.001)
    assert link["derived"]["implied_new_money_ownership"] == pytest.approx(
        0.1894, abs=0.001)


def test_local_outputs_and_report_honesty(demo):
    summary, out = demo
    for name in ("demo-summary.json", "fictional-demo-report.md",
                 "fictional-valuation.xlsx", "fictional-valuation-report.md",
                 "fictional-investor-link-report.md",
                 "data-room/fictional-audited-accounts-2025.pdf",
                 "data-room/fictional-management-accounts.docx",
                 "data-room/fictional-bank-statement-scan.pdf"):
        assert (out / name).is_file(), name
    from openpyxl import load_workbook
    workbook = load_workbook(out / "fictional-valuation.xlsx")
    assert workbook.sheetnames == [
        "Inputs", "DCF", "Football field", "Sensitivity", "Checks"]
    assert str(workbook["DCF"]["C2"].value).startswith("=1/(1+Inputs!")
    report = (out / "fictional-demo-report.md").read_text(encoding="utf-8")
    for phrase in ("fictional", "not a certified valuation", "no OCR",
                   "Caught (planted errors and gaps)", "Missed / not checked",
                   "Still missing", "needs_human_review"):
        assert phrase.lower() in report.lower(), phrase
    # The committed example is exactly what the demo generates.
    committed = (ROOT / "examples" / "fictional-demo-report.md").read_text(
        encoding="utf-8")
    assert committed == render_report(summary)


def test_readme_claims_match_the_workbench():
    readme = " ".join((ROOT / "README.md").read_text(encoding="utf-8").split())
    for phrase in ("python -m investor_fit.demo", "no OCR",
                   "not a certified valuation", "needs_human_review",
                   "12 October 2026", "no autonomous"):
        assert phrase.lower() in readme.lower(), phrase
    assert "97 tests" not in readme  # stale count must not come back
