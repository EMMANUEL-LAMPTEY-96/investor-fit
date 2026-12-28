"""Phase 1 intake tests using a fictional company only."""

import csv
import json
import tempfile
import unittest
from pathlib import Path

from investor_fit.intake import build_evidence_register, intake_files, load_structured_file


def fictional_complete():
    docs = [
        {"id": "afs2025", "name": "Fictional audited accounts 2025.pdf", "type": "audited_accounts",
         "period_end": "2025-12-31", "currency": "EUR", "unit": 1000, "signed": True,
         "audited": True, "audit_opinion": "unqualified"},
        {"id": "mgmt2026", "name": "Fictional management accounts.xlsx", "type": "management_accounts",
         "period_end": "2026-09-30", "currency": "EUR", "unit": 1, "signed": True},
        {"id": "tax2025", "name": "Fictional tax return.pdf", "type": "tax_return",
         "period_end": "2025-12-31", "currency": "EUR", "unit": 1},
        {"id": "bank2026", "name": "Fictional bank statement.csv", "type": "bank_statement",
         "period_end": "2026-09-30", "currency": "EUR", "unit": 1},
        {"id": "cap", "name": "Fictional cap table.xlsx", "type": "cap_table",
         "period_end": "2026-09-30", "currency": "EUR", "unit": 1},
        {"id": "debt", "name": "Fictional debt schedule.xlsx", "type": "debt_schedule",
         "period_end": "2026-09-30", "currency": "EUR", "unit": 1},
        {"id": "use", "name": "Fictional use of funds.pdf", "type": "use_of_funds",
         "period_end": "2026-09-30", "currency": "EUR", "unit": 1},
    ]
    facts = [
        {"metric": "revenue", "period": "2025", "value": 1000, "document": "afs2025", "page": 4, "confidence": 0.99},
        {"metric": "cogs", "period": "2025", "value": 600, "document": "afs2025", "page": 4, "confidence": 0.99},
        {"metric": "gross_profit", "period": "2025", "value": 400, "document": "afs2025", "page": 4, "confidence": 0.99},
        {"metric": "total_assets", "period": "2025", "value": 800, "document": "afs2025", "page": 5, "confidence": 0.98},
        {"metric": "total_liabilities", "period": "2025", "value": 500, "document": "afs2025", "page": 5, "confidence": 0.98},
        {"metric": "equity", "period": "2025", "value": 300, "document": "afs2025", "page": 5, "confidence": 0.98},
        {"metric": "opening_cash", "period": "2025", "value": 50, "document": "afs2025", "page": 6, "confidence": 0.98},
        {"metric": "net_change_in_cash", "period": "2025", "value": 20, "document": "afs2025", "page": 6, "confidence": 0.98},
        {"metric": "cash", "period": "2025", "value": 70, "document": "afs2025", "page": 5, "confidence": 0.98},
    ]
    return {"company": "Fictional Widgets Ltd", "currency": "EUR", "as_of": "2026-12-28",
            "documents": docs, "facts": facts}


class IntakePhase1Tests(unittest.TestCase):
    def test_complete_fictional_register_scales_units_and_traces_source(self):
        result = build_evidence_register(fictional_complete())
        self.assertEqual(result["completeness"]["score"], 1.0)
        self.assertEqual(result["flags"], [])
        revenue = next(x for x in result["evidence_register"] if x["metric"] == "revenue")
        self.assertEqual(revenue["value"], 1_000_000)
        self.assertEqual(revenue["source_ref"], "page 4")
        self.assertEqual(revenue["reviewer_status"], "unreviewed")

    def test_missing_stale_low_confidence_and_inconsistent_flags(self):
        data = fictional_complete()
        data["documents"] = [d for d in data["documents"] if d["type"] not in ("cap_table", "use_of_funds")]
        data["documents"][0]["period_end"] = "2023-12-31"
        data["documents"][0]["signed"] = False
        data["facts"][0]["confidence"] = 0.55
        data["facts"].append({"metric": "revenue", "period": "2025", "value": 900000,
                              "document": "mgmt2026", "cell": "Facts!C2", "confidence": 0.95})
        result = build_evidence_register(data)
        issues = " | ".join(f["issue"] for f in result["flags"])
        self.assertIn("Missing cap table", issues)
        self.assertIn("Missing use-of-funds plan", issues)
        self.assertIn("may be stale", issues)
        self.assertIn("Low-confidence figure", issues)
        self.assertIn("differs between sources", issues)
        self.assertLess(result["completeness"]["score"], 1.0)

    def test_deterministic_checks_catch_balance_and_cash_errors(self):
        data = fictional_complete()
        for fact in data["facts"]:
            if fact["metric"] == "equity":
                fact["value"] = 250
            if fact["metric"] == "cash":
                fact["value"] = 90
        result = build_evidence_register(data)
        issues = " | ".join(f["issue"] for f in result["flags"])
        self.assertIn("Balance sheet does not balance", issues)
        self.assertIn("Cash does not reconcile", issues)
        self.assertEqual(result["counts_by_severity"]["critical"], 1)

    def test_csv_and_json_intake_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            json_path = tmp_path / "fictional.json"
            json_path.write_text(json.dumps(fictional_complete()), encoding="utf-8")
            loaded = load_structured_file(json_path)
            self.assertEqual(len(loaded["documents"]), 7)
            self.assertTrue(loaded["_files"][0]["sha256"])

            csv_path = tmp_path / "intake.csv"
            with csv_path.open("w", newline="", encoding="utf-8") as fh:
                writer = csv.DictWriter(fh, fieldnames=[
                    "record_type", "id", "name", "type", "period_end", "currency", "unit",
                    "metric", "period", "value", "document", "confidence"])
                writer.writeheader()
                writer.writerow({"record_type": "document", "id": "afs", "name": "Fictional accounts",
                                 "type": "audited_accounts", "period_end": "2025-12-31",
                                 "currency": "EUR", "unit": 1})
                writer.writerow({"record_type": "fact", "metric": "revenue", "period": "2025",
                                 "value": 123, "document": "afs", "confidence": 0.9})
            result = intake_files([csv_path], as_of="2026-12-28")
            self.assertEqual(result["evidence_register"][0]["value"], 123)
            self.assertEqual(result["evidence_register"][0]["source_ref"], "line 3")

    def test_xlsx_intake_captures_sheet_cell_trace(self):
        try:
            from openpyxl import Workbook
        except ImportError:
            self.skipTest("openpyxl not installed")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fictional-intake.xlsx"
            wb = Workbook()
            docs = wb.active
            docs.title = "Documents"
            docs.append(["id", "name", "type", "period_end", "currency", "unit", "signed"])
            docs.append(["afs2025", "Fictional accounts", "audited_accounts", "2025-12-31", "EUR", 1, True])
            facts = wb.create_sheet("Facts")
            facts.append(["metric", "period", "value", "document", "confidence"])
            facts.append(["revenue", "2025", 456, "afs2025", 0.97])
            wb.save(path)
            result = intake_files([path], as_of="2026-12-28")
            entry = result["evidence_register"][0]
            self.assertEqual(entry["value"], 456)
            self.assertEqual(entry["source_ref"], "Facts!C2")


if __name__ == "__main__":
    unittest.main()
