"""Phase 3 golden tests. Expected values hand-calculated, fictional only."""
import copy, json
from pathlib import Path
import pytest
from investor_fit.valuation import run_valuation, dcf_value, write_excel, write_report

ROOT = Path(__file__).resolve().parents[1]

def ap(v):
    return {"value": v, "approved": True, "rationale": "fictional", "evidence": "fictional memo"}

def golden():
    # FCF 100, 110; WACC 10%, g 0: PV FCF = 90.91+90.91, TV=1100, PV TV=909.09, EV=1090.91
    return {
        "company": "Fictional Golden Ltd", "currency": "EUR",
        "opening": {"cash": 50, "debt": 30, "receivables": 0, "inventory": 0, "ppe_net": 0,
                    "payables": 0, "tax_payable": 0, "share_capital": 20, "retained_earnings": 0},
        "historical": [], "forecast": [], "assumptions": [],
        "valuation": {
            "free_cash_flows": [100, 110], "free_cash_flows_approved": True,
            "free_cash_flows_evidence": "fictional hand calc",
            "wacc": ap(0.10), "terminal_growth": ap(0.0),
            "discount_timing": {"value": "end_year", "approved": True},
            "bridge": {"cash": ap(50), "debt": ap(30), "minorities": ap(0),
                       "associates": ap(0), "pension_deficit": ap(0)},
            "net_assets": {"assets": [{"name": "Assets", "value": 500, "approved": True, "evidence": "f"}],
                           "liabilities": [{"name": "Liab", "value": 200, "approved": True, "evidence": "f"}]},
            "comps": [{"name": "Peer", "metric": "ebitda", "metric_value": 200, "multiple": 5,
                       "source": "fictional sheet", "date": "2026-01-01", "approved": True}],
            "weights": {"dcf": ap(0.5), "net_asset": ap(0.2), "multiples": ap(0.3)},
            "range_pct": ap(0.1), "shares_outstanding": 100,
            "reverse_target_equity_value": 1110.9090909090908,
        },
    }

def test_dcf_golden_and_bridge():
    r = run_valuation(golden())
    assert r["dcf"]["enterprise_value"] == pytest.approx(1090.9090909)
    assert r["dcf"]["equity_value"] == pytest.approx(1110.9090909)  # +50 cash -30 debt
    assert r["dcf"]["terminal_value"] == pytest.approx(1100.0)

def test_nav_multiples_weighted_football():
    r = run_valuation(golden())
    assert r["net_asset"]["equity_value"] == 300.0
    assert r["multiples"]["equity_value"] == pytest.approx(1020.0)  # 200x5 +20 bridge
    # 0.5*1110.91 + 0.2*300 + 0.3*1020 = 921.45
    assert r["weighted_equity_value"] == pytest.approx(921.4545455)
    assert r["weighted_value_per_share"] == pytest.approx(9.2145455)
    dcf_row = [x for x in r["football_field"] if x["method"] == "dcf"][0]
    assert dcf_row["low"] == pytest.approx(1110.9090909 * 0.9)
    assert dcf_row["high"] == pytest.approx(1110.9090909 * 1.1)

def test_mid_year_discounting():
    end = dcf_value([100, 110], 0.10, 0.0, mid_year=False)
    mid = dcf_value([100, 110], 0.10, 0.0, mid_year=True)
    assert mid["enterprise_value"] == pytest.approx(end["enterprise_value"] * 1.10 ** 0.5)

def test_wacc_le_growth_blocks_dcf():
    d = golden(); d["valuation"]["terminal_growth"] = ap(0.10)
    r = run_valuation(d)
    assert r["dcf"] is None
    assert any(f["severity"] == "critical" and "WACC <=" in f["issue"] for f in r["flags"])

def test_unapproved_and_unsourced_items_flagged_or_excluded():
    d = golden()
    d["valuation"]["wacc"] = 0.10  # plain, unapproved
    d["valuation"]["comps"].append({"name": "Unsourced", "metric": "ebitda",
                                    "metric_value": 999, "multiple": 99, "approved": True})
    d["valuation"]["net_assets"]["assets"].append(
        {"name": "Mystery", "value": 10000, "approved": False, "evidence": ""})
    r = run_valuation(d)
    issues = [f["issue"] for f in r["flags"]]
    assert any("Unapproved WACC" in i for i in issues)
    assert any("Comp excluded: Unsourced" in i for i in issues)
    assert r["net_asset"]["equity_value"] == 300.0  # mystery asset excluded
    assert r["multiples"]["equity_value"] == pytest.approx(1020.0)

def test_weights_must_sum_to_one():
    d = golden(); d["valuation"]["weights"]["dcf"] = ap(0.9)
    r = run_valuation(d)
    assert r["weighted_equity_value"] is None
    assert any("weights do not sum" in f["issue"] for f in r["flags"])

def test_sensitivity_and_reverse():
    r = run_valuation(golden())
    sens = r["sensitivity"]
    assert sens["equity_values"][2][2] == pytest.approx(1110.91, abs=0.01)  # base WACC/g
    assert sens["equity_values"][0][2] > sens["equity_values"][4][2]  # lower WACC, higher value
    # Target equals base equity value, so implied growth ~0 and FCF scale ~1.
    assert r["reverse"]["implied_terminal_growth"] == pytest.approx(0.0, abs=1e-6)
    assert r["reverse"]["implied_fcf_scale"] == pytest.approx(1.0)

def test_model_derived_fcf_and_outputs(tmp_path):
    data = json.loads((ROOT / "examples/fictional-valuation.json").read_text())
    r = run_valuation(data)
    # 2026: EBIT 375*(1-0.2)=300 +dep 25 -capex 50 -dWC 60 = 215
    assert r["free_cash_flows"][0] == pytest.approx(215.0)
    assert r["scenarios"] and r["driver_sensitivity"]
    assert any("Terminal value dominates" in f["issue"] for f in r["flags"])
    xlsx = write_excel(r, tmp_path / "pack.xlsx")
    md = write_report(r, tmp_path / "pack.md")
    from openpyxl import load_workbook
    wb = load_workbook(xlsx)
    assert {"Inputs", "DCF", "Football field", "Sensitivity", "Checks"} <= set(wb.sheetnames)
    formulas = [c.value for row in wb["DCF"].iter_rows() for c in row
                if isinstance(c.value, str) and c.value.startswith("=")]
    assert len(formulas) >= 5  # live formulas, not pasted values
    assert "Football field" in Path(md).read_text()
