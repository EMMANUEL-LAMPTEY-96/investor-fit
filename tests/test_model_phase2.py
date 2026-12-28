import copy, json, unittest
from pathlib import Path
from investor_fit.model import run_model, normalise_history

EXAMPLE = json.loads((Path(__file__).parent.parent / "examples" / "fictional-model.json").read_text())

class Phase2GoldenTests(unittest.TestCase):
    def test_golden_year_hand_calculated(self):
        # Hand calc: rev 100x10=1000, cogs 400, opex 100+100=200, EBITDA 400,
        # depr 10% x (200+50)=25, EBIT 375, interest 5% x avg(100,80)=4.5,
        # EBT 370.5, tax 20%=74.1, net 296.4. WC rec100 inv40 pay40.
        # CFO 296.4+25-50-10+0+74.1=335.5, CFI -50, CFF -20, cash 100+265.5=365.5
        # Assets 365.5+100+40+225=730.5 = 40+80+74.1+150+386.4
        r = run_model(copy.deepcopy(EXAMPLE)); y = r["forecast"][0]
        is_, bs, cf = y["income_statement"], y["balance_sheet"], y["cash_flow"]
        for k, v in [("revenue",1000),("cogs",400),("ebitda",400),("depreciation",25),
                     ("ebit",375),("interest",4.5),("ebt",370.5),("tax",74.1),("net_income",296.4)]:
            self.assertAlmostEqual(is_[k], v, places=6, msg=k)
        self.assertAlmostEqual(cf["operating"], 335.5, places=6)
        self.assertAlmostEqual(cf["closing_cash"], 365.5, places=6)
        self.assertAlmostEqual(bs["total_assets"], 730.5, places=6)
        self.assertAlmostEqual(bs["imbalance"], 0.0, places=6)
        self.assertTrue(all(y["checks"].values()))
        self.assertEqual(r["flags"], [])

    def test_normalisation_reported_vs_normalised(self):
        # Reported opex 230 -> EBITDA 900-360-230=310; normalised opex 210 -> 330.
        h, flags = normalise_history(copy.deepcopy(EXAMPLE["historical"]))
        self.assertEqual(flags, [])
        self.assertAlmostEqual(h[0]["reported"]["ebitda"], 310)
        self.assertAlmostEqual(h[0]["normalised"]["ebitda"], 330)

    def test_unapproved_mapping_adjustment_assumption_flagged_and_excluded(self):
        d = copy.deepcopy(EXAMPLE)
        d["historical"][0]["mappings"]["Sales"]["approved"] = False
        d["historical"][0]["adjustments"][0]["approved"] = False
        d["assumptions"][0]["approved"] = False
        r = run_model(d); issues = " ".join(f["issue"] for f in r["flags"])
        self.assertIn("Unapproved mapping", issues)
        self.assertIn("Unapproved/unevidenced adjustment", issues)
        self.assertIn("Unapproved assumption", issues)
        self.assertAlmostEqual(r["historical"][0]["reported"]["revenue"], 0)

    def test_opening_imbalance_flagged_not_plugged(self):
        d = copy.deepcopy(EXAMPLE); d["opening"]["cash"] = 999
        r = run_model(d)
        self.assertTrue(any(f["severity"]=="critical" for f in r["flags"]))
        self.assertAlmostEqual(r["forecast"][0]["balance_sheet"]["imbalance"], 899, places=6)

    def test_negative_cash_and_tax_loss_carryforward(self):
        d = copy.deepcopy(EXAMPLE)
        d["forecast"] = [{"period":"2026","units":10,"price":10,"cogs_pct_revenue":0.9,
                          "opex_fixed":500,"tax_rate":0.2},
                         {"period":"2027","units":100,"price":10,"cogs_pct_revenue":0.4,
                          "opex_fixed":100,"tax_rate":0.2}]
        r = run_model(d)
        self.assertTrue(any("Negative cash" in f["issue"] for f in r["flags"]))
        # 2026 EBT = 100-90-500 = -490 loss; 2027 EBT=1000-400-100=500,
        # taxable 500-490=10, tax 2.
        self.assertAlmostEqual(r["forecast"][1]["income_statement"]["tax"], 2.0, places=6)

    def test_cash_sweep_repays_debt_and_balances(self):
        d = copy.deepcopy(EXAMPLE)
        d["forecast"][0].update({"cash_sweep": True, "minimum_cash": 100, "debt_repayment": 0})
        r = run_model(d); y = r["forecast"][0]
        self.assertLess(y["balance_sheet"]["debt"], 100)
        self.assertGreaterEqual(y["balance_sheet"]["cash"], 100 - 0.01)
        self.assertAlmostEqual(y["balance_sheet"]["imbalance"], 0.0, places=6)

if __name__ == "__main__":
    unittest.main()
