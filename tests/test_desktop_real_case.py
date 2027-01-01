import json
from investor_fit.desktop import (create_case, import_documents, refresh,
                                  decide, run_case, blockers)
from investor_fit.demo import _make_pdf


def test_real_case_flow(tmp_path):
    case = create_case(tmp_path / "cases", "Project Falcon", "EUR")
    assert (case.root / "inputs/model.json").exists()
    doc = tmp_path / "management-accounts.pdf"
    _make_pdf(doc, [["Revenue FY2025 900", "EBITDA FY2025 190"]])
    result = import_documents(case, [doc])
    assert len(result["added"]) == 1 and result["added"][0]["sha256"]
    state = refresh(case)
    assert state["pending"] >= 1
    assert blockers(case, state)
    for cand in list(state["queue"]):
        state = decide(case, cand["candidate_id"], "approve", "Emmanuel")
    assert state["pending"] == 0 and state["approved_facts"] >= 1
    summary = run_case(case)
    assert summary["documents"] == 1
    assert (case.root / "outputs/case-report.md").exists()
    assert (case.root / "outputs/mind-maps").exists()
    assert "Fictional" not in (case.root / "outputs/case-report.md").read_text()


def test_model_valuation_run_when_inputs_approved(tmp_path):
    case = create_case(tmp_path / "cases", "Codename North", "EUR")
    model = json.loads((case.root / "inputs/model.json").read_text())
    model["opening"] = {"cash": 100, "receivables": 50, "inventory": 30,
                        "ppe_net": 200, "payables": 40, "debt": 100,
                        "tax_payable": 0, "share_capital": 150,
                        "retained_earnings": 90}
    model["forecast"] = [{"period": "2026", "units": 100, "price": 10,
                          "cogs_pct_revenue": 0.4, "opex_fixed": 100,
                          "opex_variable_pct_revenue": 0.1, "capex": 50,
                          "depreciation_rate": 0.1, "receivable_days": 36.5,
                          "inventory_days": 36.5, "payable_days": 36.5,
                          "interest_rate": 0.05, "debt_repayment": 20}]
    model["assumptions"] = [{"name": "tax_rate", "value": 0.2,
                             "approved": True, "owner": "Emmanuel",
                             "rationale": "reviewed", "evidence": "case doc"}]
    (case.root / "inputs/model.json").write_text(json.dumps(model))
    val = json.loads((case.root / "inputs/valuation.json").read_text())
    for key, value in (("wacc", 0.12), ("terminal_growth", 0.02),
                       ("discount_timing", "end_year")):
        val["valuation"][key].update(value=value, approved=True,
                                     owner="Emmanuel", rationale="reviewed",
                                     evidence="case doc")
    (case.root / "inputs/valuation.json").write_text(json.dumps(val))
    summary = run_case(case)
    assert summary["model_run"] and summary["valuation_run"]
    assert (case.root / "outputs/valuation.xlsx").exists()
