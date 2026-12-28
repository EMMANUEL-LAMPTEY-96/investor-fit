"""Fictional end-to-end demo of the local Investor Fit workbench.

One invented company is chained through every phase, locally and
deterministically:

  Phase 4 extraction (fictional PDF/DOCX generated here, review queue)
  -> Phase 1 evidence register (missing/inconsistent flags)
  -> Phase 2 normalisation + integrated three-statement model
  -> Phase 3 valuation, sensitivity, scenarios, reverse DCF, Excel/report
  -> Phase 5 investor-fit link against the dated built-in funder list

Planted errors are deliberate and labelled: a gross-profit line that does
not add up, an equity line that breaks the balance sheet, a conflicting
revenue figure in the management accounts, a cash figure with no period,
a scanned bank statement with no text layer, and missing tax/bank
evidence. The demo shows each one being caught, then shows the explicit
named-reviewer decisions (approve / correct / reject / leave pending)
that a human must make before anything reaches the model.

Everything is fictional. No client data, no external calls, no OCR, no
autonomous WACC/comps/weights, and the output is a reviewed range for
demonstration only -- not a certified valuation or investment advice.

Run locally:

    python -m investor_fit.demo --out demo-output
"""
from __future__ import annotations

import argparse
import json
import zipfile
from pathlib import Path
from typing import Any

from .extract import apply_review, build_review_queue, extract_file
from .intake import build_evidence_register
from .link import run_investor_link
from .link import write_report as write_link_report
from .valuation import run_valuation
from .valuation import write_excel as write_valuation_excel
from .valuation import write_report as write_valuation_report

COMPANY = "Fictional Volta Agro Processing Ltd"
AS_OF = "2026-12-28"
REVIEWER = "Demo Reviewer (fictional)"
# Reviewer-approved metric mapping from extraction labels to register lines.
METRIC_MAP = {"cost_of_sales": "cogs", "total_equity": "equity"}


# ------------------------------------------------- fictional data room ----

def _make_pdf(path: Path, page_lines: list[list[str]]) -> Path:
    """Minimal text-based PDF writer (stdlib only), for the fictional demo."""
    objects: dict[int, bytes] = {}
    pages: list[int] = []
    next_id = 4
    for lines in page_lines:
        stream = "BT /F1 12 Tf 50 800 Td " + " ".join(
            "({}) Tj 0 -20 Td".format(
                line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)"))
            for line in lines) + " ET"
        raw = stream.encode("latin-1")
        objects[next_id] = b"<< /Length %d >>\nstream\n" % len(raw) + raw + b"\nendstream"
        content_id, page_id = next_id, next_id + 1
        next_id += 2
        objects[page_id] = (
            f"<< /Type /Page /Parent 2 0 R /Contents {content_id} 0 R "
            "/Resources << /Font << /F1 3 0 R >> >> >>").encode()
        pages.append(page_id)
    kids = " ".join(f"{p} 0 R" for p in pages)
    objects.update({
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode(),
        3: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    })
    out = bytearray(b"%PDF-1.4\n")
    offsets = {}
    for num in sorted(objects):
        offsets[num] = len(out)
        out += f"{num} 0 obj\n".encode() + objects[num] + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {max(objects) + 1}\n0000000000 65535 f \n".encode()
    for num in range(1, max(objects) + 1):
        out += f"{offsets[num]:010d} 00000 n \n".encode()
    out += (f"trailer << /Size {max(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref}\n%%EOF").encode()
    path.write_bytes(bytes(out))
    return path


def _make_docx(path: Path, paragraphs: list[str],
               table: list[list[str]] | None = None) -> Path:
    def para(text: str) -> str:
        return f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>"

    body = "".join(para(p) for p in paragraphs)
    if table:
        rows = "".join("<w:tr>" + "".join(f"<w:tc>{para(cell)}</w:tc>"
                                          for cell in row) + "</w:tr>"
                       for row in table)
        body += f"<w:tbl>{rows}</w:tbl>"
    xml = ('<?xml version="1.0"?><w:document '
           'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
           f"<w:body>{body}</w:body></w:document>")
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("word/document.xml", xml)
    return path


def write_fictional_data_room(folder: Path) -> dict[str, Path]:
    """Generate the fictional source documents. Planted errors are marked."""
    folder.mkdir(parents=True, exist_ok=True)
    accounts = _make_pdf(folder / "fictional-audited-accounts-2025.pdf", [[
        "Fictional Volta Agro Processing Ltd financial statements",
        "(USD thousands)",
        "Revenue FY2025 900",
        "Cost of sales FY2025 360",
        "Gross profit FY2025 500",      # PLANTED: 900 - 360 = 540, not 500
        "Total assets FY2025 380",
        "Total liabilities FY2025 140",
        "Total equity FY2025 190",      # PLANTED: 140 + 190 != 380
        "Cash FY2025 100",
    ]])
    management = _make_docx(
        folder / "fictional-management-accounts.docx",
        ["Management accounts (USD thousands)",
         "Revenue FY2025 USD 950 thousand",   # PLANTED: conflicts with 900
         "Cash USD 100 thousand"],            # PLANTED: no period stated
        table=[["", "FY2024", "FY2025"],
               ["Revenue", "750", "900"],
               ["Net income", "180", "244"]])
    # Scanned bank statement: a page with no text layer. No OCR is performed.
    bank_scan = _make_pdf(folder / "fictional-bank-statement-scan.pdf", [[]])
    return {"accounts": accounts, "management": management, "bank_scan": bank_scan}


# ------------------------------------------------------- demo inputs ------

def _documents() -> list[dict[str, Any]]:
    """Registered evidence. Tax return and readable bank statement are
    deliberately missing (planted gaps); the scanned statement cannot be
    registered as readable evidence."""
    base = {"currency": "USD", "unit": 1000}
    return [
        {**base, "id": "afs2025", "type": "audited_accounts",
         "name": "Fictional audited accounts 2025.pdf",
         "period_end": "2025-12-31", "signed": True, "audited": True,
         "audit_opinion": "unqualified"},
        {**base, "id": "mgmt2026", "type": "management_accounts",
         "name": "Fictional management accounts.docx",
         "period_end": "2026-09-30", "signed": True},
        {**base, "id": "cap", "type": "cap_table",
         "name": "Fictional cap table.xlsx", "period_end": "2026-09-30"},
        {**base, "id": "debt", "type": "debt_schedule",
         "name": "Fictional debt schedule.xlsx", "period_end": "2026-09-30"},
        {**base, "id": "use", "type": "use_of_funds",
         "name": "Fictional use of funds.pdf", "period_end": "2026-09-30"},
    ]


def _approved(value: Any, rationale: str) -> dict[str, Any]:
    return {"value": value, "approved": True, "owner": REVIEWER,
            "rationale": rationale, "evidence": "fictional reviewer memo"}


def model_and_valuation_input() -> dict[str, Any]:
    """Reviewer-approved mappings, adjustment, assumptions and valuation
    inputs. Every judgement input is explicit; nothing is autonomous."""
    forecast = []
    units = 100.0
    for year in range(2026, 2031):
        forecast.append({
            "period": str(year), "units": units, "price": 10_000,
            "cogs_pct_revenue": 0.4, "opex_fixed": 100_000,
            "opex_variable_pct_revenue": 0.1, "capex": 50_000,
            "depreciation_rate": 0.1, "receivable_days": 36.5,
            "inventory_days": 36.5, "payable_days": 36.5,
            "debt_repayment": 20_000, "interest_rate": 0.05,
        })
        units *= 1.1
    return {
        "company": COMPANY, "currency": "USD",
        "assumptions": [{
            "name": "tax_rate", "value": 0.2, "approved": True,
            "owner": REVIEWER, "rationale": "fictional statutory rate",
            "evidence": "fictional tax memo",
        }],
        "historical": [{
            "period": "2025",
            "lines": {"Sales": 900_000, "Materials": 360_000,
                      "Staff and rent": 210_000, "Owner car (one-off)": 20_000,
                      "Depreciation": 20_000, "Interest expense": 5_000,
                      "Tax": 61_000},
            "mappings": {name: {"target": target, "approved": True} for name, target in (
                ("Sales", "revenue"), ("Materials", "cogs"),
                ("Staff and rent", "opex"), ("Owner car (one-off)", "opex"),
                ("Depreciation", "depreciation"), ("Interest expense", "interest"),
                ("Tax", "tax"))},
            "adjustments": [{
                "target": "opex", "amount": -20_000, "approved": True,
                "evidence": "fictional invoice F-1",
                "reason": "owner one-off removed from normalised EBITDA",
            }],
        }],
        "opening": {"cash": 100_000, "receivables": 50_000, "inventory": 30_000,
                    "ppe_net": 200_000, "payables": 40_000, "debt": 100_000,
                    "tax_payable": 0, "share_capital": 150_000,
                    "retained_earnings": 90_000},
        "forecast": forecast,
        "valuation": {
            "wacc": _approved(0.12, "fictional cost-of-capital build-up"),
            "terminal_growth": _approved(0.02, "fictional long-run growth"),
            "discount_timing": {"value": "end_year", "approved": True},
            "bridge": {
                "cash": _approved(100_000, "fictional bank balance at valuation date"),
                "debt": _approved(100_000, "fictional loan agreement"),
                "minorities": _approved(0, "none"),
                "associates": _approved(0, "none"),
                "pension_deficit": _approved(0, "none"),
            },
            "net_assets": {
                "assets": [
                    {"name": "PPE", "value": 200_000, "approved": True,
                     "evidence": "fictional asset register"},
                    {"name": "Working capital", "value": 50_000, "approved": True,
                     "evidence": "fictional ledger"},
                ],
                "liabilities": [
                    {"name": "Debt", "value": 100_000, "approved": True,
                     "evidence": "fictional loan agreement"},
                ],
            },
            "comps": [
                {"name": "Fictional Peer A", "metric": "ebitda", "multiple": 6,
                 "source": "fictional comp sheet", "date": "2026-01-01",
                 "approved": True},
                {"name": "Fictional Peer B", "metric": "ebitda", "multiple": 7,
                 "source": "fictional comp sheet", "date": "2026-01-01",
                 "approved": True},
            ],
            "weights": {
                "dcf": _approved(0.5, "primary method"),
                "net_asset": _approved(0.2, "asset floor cross-check"),
                "multiples": _approved(0.3, "market cross-check"),
            },
            "range_pct": _approved(0.1, "reviewer football-field range"),
            "shares_outstanding": 1000,
            "scenarios": [
                {"name": "downside", "approved": True,
                 "multipliers": {"units": 0.9}},
                {"name": "upside", "approved": True,
                 "multipliers": {"units": 1.1}},
            ],
            "reverse_target_equity_value": 2_000_000,
        },
    }


def investor_link_input(evidence: dict, valuation: dict) -> dict[str, Any]:
    return {
        "as_of": AS_OF,
        "company": {
            "name": COMPANY, "country": "GH", "sector": "agri_processing",
            "stage": "growth", "years_operating": 6, "audited_years": 2,
            "has_export_history": True, "impact_focus": True,
            "documents": ["audited accounts", "certificate of incorporation"],
        },
        "capital": {
            "amount": 600_000, "currency": "USD",
            "instruments_wanted": ["debt", "quasi_equity"],
            "use_of_proceeds": [
                {"use": "processing plant", "amount": 400_000, "approved": True},
                {"use": "working capital", "amount": 200_000, "approved": True},
            ],
        },
        "evidence": evidence,
        "model": valuation["model"],
        "valuation": valuation,
    }


# ------------------------------------------------------------- chain ------

def _review_decisions(queue: dict, *, correct_planted: bool) -> dict[str, dict]:
    """Explicit named-reviewer decisions. The conflicting revenue figure is
    rejected and the period-less cash figure is left pending in both passes;
    the planted gross-profit/equity lines are corrected only in pass two."""
    decisions: dict[str, dict] = {}
    for cand in queue["queue"]:
        metric, period, value = cand["metric"], cand.get("period"), cand["value"]
        if metric == "revenue" and period == "FY2025" and value == 950_000:
            decisions[cand["candidate_id"]] = {
                "action": "reject", "reviewer": REVIEWER,
                "note": "conflicts with audited revenue; management draft superseded"}
        elif metric == "cash" and not period:
            continue  # left pending: no period, never reaches the register
        elif correct_planted and metric == "gross_profit" and value == 500_000:
            decisions[cand["candidate_id"]] = {
                "action": "correct", "reviewer": REVIEWER, "value": 540_000,
                "note": "900 - 360 = 540; printed line was a fictional typo"}
        elif correct_planted and metric == "total_equity" and value == 190_000:
            decisions[cand["candidate_id"]] = {
                "action": "correct", "reviewer": REVIEWER, "value": 240_000,
                "note": "assets 380 - liabilities 140 = 240; printed line corrected"}
        else:
            decisions[cand["candidate_id"]] = {
                "action": "approve", "reviewer": REVIEWER}
    return decisions


def _intake(facts: list[dict]) -> dict:
    mapped = [{**f, "metric": METRIC_MAP.get(f["metric"], f["metric"])}
              for f in facts]
    return build_evidence_register({
        "company": COMPANY, "currency": "USD", "as_of": AS_OF,
        "documents": _documents(), "facts": mapped,
    })


def run_demo(out_dir: str | Path | None = None) -> dict[str, Any]:
    """Run the full fictional chain. Writes local outputs when out_dir set."""
    out = Path(out_dir) if out_dir else None
    if out:
        out.mkdir(parents=True, exist_ok=True)
        data_room = out / "data-room"
    else:
        import tempfile
        data_room = Path(tempfile.mkdtemp(prefix="investor-fit-demo-")) / "data-room"
    files = write_fictional_data_room(data_room)

    # Phase 4: extraction into a pending review queue (nothing accepted yet).
    queue = build_review_queue([
        extract_file(files["accounts"], document_id="afs2025"),
        extract_file(files["management"], document_id="mgmt2026"),
        extract_file(files["bank_scan"], document_id="bankscan"),
    ])

    # Pass 1: approve as extracted -> Phase 1 catches the planted errors.
    first = apply_review(queue, _review_decisions(queue, correct_planted=False))
    evidence_before = _intake(first["facts"])
    # Pass 2: named reviewer corrects the two planted lines explicitly.
    second = apply_review(queue, _review_decisions(queue, correct_planted=True))
    evidence = _intake(second["facts"])

    # Phases 2-3: normalisation, integrated model, valuation + sensitivity.
    valuation = run_valuation(model_and_valuation_input())
    model = valuation["model"]

    # Phase 5: link to the dated built-in funder list (needs human review).
    link = run_investor_link(investor_link_input(evidence, valuation))

    summary = {
        "company": COMPANY, "as_of": AS_OF, "fictional": True,
        "extraction": {
            "candidates": len(queue["queue"]),
            "pending_after_review": second["pending"],
            "approved_facts": second["approved"],
            "flags": queue["flags"],
        },
        "evidence_before_correction": {
            "completeness": evidence_before["completeness"],
            "flags": evidence_before["flags"],
            "verdict": evidence_before["verdict"],
        },
        "evidence": {
            "completeness": evidence["completeness"],
            "register_entries": len(evidence["evidence_register"]),
            "flags": evidence["flags"],
            "verdict": evidence["verdict"],
        },
        "model": {
            "historical": model["historical"],
            "forecast_periods": [y["period"] for y in model["forecast"]],
            "all_years_balance": all(y["checks"]["balances"]
                                     for y in model["forecast"]),
            "flags": model["flags"], "verdict": model["verdict"],
        },
        "valuation": {
            "free_cash_flows": valuation["free_cash_flows"],
            "football_field": valuation["football_field"],
            "weighted_equity_value": valuation["weighted_equity_value"],
            "weighted_value_per_share": valuation["weighted_value_per_share"],
            "sensitivity": valuation["sensitivity"],
            "scenarios": valuation["scenarios"],
            "reverse": valuation["reverse"],
            "flags": valuation["flags"], "verdict": valuation["verdict"],
        },
        "investor_link": {
            "funders_screened": link["funders_screened"],
            "matches_found": link["matches_found"],
            "excluded": len(link["excluded"]),
            "unconfirmed": len(link["unconfirmed"]),
            "shortlist": [{k: r[k] for k in (
                "rank", "name", "fit_score", "fit_coverage", "confidence_score",
                "readiness", "data_freshness", "data_age_days", "last_checked",
                "needs_human_review")} for r in link["shortlist"]],
            "derived": {k: v for k, v in link["derived"].items()
                        if k != "upstream_flags"},
            "flags": link["flags"],
            "method": link["method"], "disclaimer": link["disclaimer"],
        },
        "caught": [
            "Gross profit FY2025 printed as USD 500k; revenue 900k - COGS 360k "
            "= 540k (Phase 1 arithmetic check).",
            "Total equity FY2025 printed as USD 190k; assets 380k != "
            "liabilities 140k + equity 190k (Phase 1 balance check).",
            "Management accounts revenue FY2025 USD 950k conflicts with "
            "audited 900k (Phase 4 queue conflict; reviewer rejected it).",
            "Cash figure with no period left pending; it never entered the "
            "register or model.",
            "Scanned bank statement has no text layer: flagged as needing "
            "OCR/manual entry; no OCR was performed.",
            "Missing tax return and readable bank statement: evidence "
            "completeness 5/7, carried into the investor-link readiness.",
        ],
        "missed_or_not_checked": [
            "Bank statement contents were not read (no OCR), so cash is not "
            "reconciled to the bank.",
            "No tax return, so revenue is not reconciled to tax filings.",
            "Funder criteria are dated starter records marked "
            "needs_human_review; none was confirmed with the funder.",
            "Comparable multiples are fictional reviewer inputs, not market "
            "evidence.",
        ],
        "assumed_with_reviewer_approval": [
            "WACC 12%, terminal growth 2%, end-year discounting, method "
            "weights 50/20/30 and +/-10% football-field range.",
            "Forecast drivers, tax rate 20%, bridge cash/debt and the "
            "owner one-off EBITDA adjustment.",
            "Capital sought USD 600k (debt/quasi-equity) and its approved "
            "use of proceeds.",
        ],
        "still_missing": [
            "Tax return and a readable bank statement.",
            "Human confirmation of every shortlisted funder's criteria.",
            "Real comparable-company evidence before any real valuation.",
        ],
        "limitations": [
            "Fictional demo only: every company figure, document, comp and "
            "approval above was invented for this example.",
            "Reviewed range, not a certified valuation and not financial "
            "or investment advice.",
            "No autonomous WACC, comps, weights or OCR; a named reviewer "
            "approves judgement inputs and the final range.",
        ],
    }

    if out:
        (out / "demo-summary.json").write_text(
            json.dumps(summary, indent=2, ensure_ascii=False, default=str) + "\n",
            encoding="utf-8")
        write_valuation_excel(valuation, out / "fictional-valuation.xlsx")
        write_valuation_report(valuation, out / "fictional-valuation-report.md")
        write_link_report(link, out / "fictional-investor-link-report.md")
        (out / "fictional-demo-report.md").write_text(
            render_report(summary), encoding="utf-8")
        summary["outputs"] = sorted(
            str(p.relative_to(out)) for p in out.rglob("*") if p.is_file())
    return summary


def render_report(summary: dict) -> str:
    """Deterministic markdown demo report (caught/missed/assumed/missing)."""
    val, link = summary["valuation"], summary["investor_link"]
    lines = [
        f"# Fictional end-to-end demo — {summary['company']}", "",
        f"As of {summary['as_of']}. Every figure, document, comparable and "
        "approval in this demo is fictional. Reviewed range only: not a "
        "certified valuation, not financial or investment advice.", "",
        "## Chain", "",
        f"- Extraction: {summary['extraction']['candidates']} candidates, "
        f"{summary['extraction']['approved_facts']} approved facts, "
        f"{summary['extraction']['pending_after_review']} left pending.",
        f"- Evidence: completeness "
        f"{summary['evidence']['completeness']['required_present']}/"
        f"{summary['evidence']['completeness']['required_total']} required "
        f"document types; {summary['evidence']['register_entries']} register "
        "entries with source traces.",
        f"- Model: forecast {', '.join(summary['model']['forecast_periods'])}; "
        f"all years balance: {summary['model']['all_years_balance']}.",
        f"- Weighted equity value (fictional): USD "
        f"{val['weighted_equity_value']:,.0f} "
        f"(USD {val['weighted_value_per_share']:,.0f} per share).",
        f"- Investor link: {link['funders_screened']} dated funder records "
        f"screened, {link['matches_found']} matches, {link['excluded']} "
        f"excluded, {link['unconfirmed']} unconfirmed.", "",
        "## Football field (equity value, USD)", "",
        "| Method | Low | Base | High |", "|---|---:|---:|---:|",
    ]
    for row in val["football_field"]:
        lines.append(f"| {row['method']} | {row['low']:,.0f} | "
                     f"{row['base']:,.0f} | {row['high']:,.0f} |")
    lines += ["", "## Shortlist (fit separate from confidence)", "",
              "| Rank | Funder | Fit | Coverage | Confidence | Readiness | "
              "Data age | Needs human review |",
              "|---:|---|---:|---:|---:|---|---:|---|"]
    for r in link["shortlist"]:
        lines.append(
            f"| {r['rank']} | {r['name']} | {r['fit_score']} | "
            f"{r['fit_coverage']:.0%} | {r['confidence_score']} | "
            f"{r['readiness']} | {r['data_age_days']}d ({r['data_freshness']}) "
            f"| {r['needs_human_review']} |")
    for title, key in (("Caught (planted errors and gaps)", "caught"),
                       ("Missed / not checked", "missed_or_not_checked"),
                       ("Assumed, with reviewer approval",
                        "assumed_with_reviewer_approval"),
                       ("Still missing", "still_missing"),
                       ("Limitations", "limitations")):
        lines += ["", f"## {title}", ""] + [f"- {item}" for item in summary[key]]
    lines += ["", link["method"], "", link["disclaimer"], ""]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run the fictional Investor Fit end-to-end demo locally")
    parser.add_argument("--out", default="demo-output",
                        help="Local output folder (default: demo-output)")
    args = parser.parse_args(argv)
    summary = run_demo(args.out)
    print(render_report(summary))
    print(f"Local outputs written to {args.out}/ "
          f"({', '.join(summary.get('outputs') or [])})")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
