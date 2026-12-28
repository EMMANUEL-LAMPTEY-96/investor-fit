"""Phase 1 local valuation workbench: structured intake and evidence register.

Local-first and deterministic. This module reads structured Excel, CSV and JSON
inputs, builds an evidence register with source traces, and flags missing,
stale, inconsistent and low-confidence evidence before any modelling begins.

It does not value a company, extract PDFs, call external services, or invent
assumptions. A human reviewer approves mappings, adjustments and assumptions
in later phases.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable

REQUIRED_DOCUMENTS: dict[str, dict[str, str]] = {
    "audited_accounts": {"label": "audited financial statements", "severity": "high"},
    "management_accounts": {"label": "current management accounts", "severity": "high"},
    "tax_return": {"label": "tax returns", "severity": "medium"},
    "bank_statement": {"label": "bank statements", "severity": "medium"},
    "cap_table": {"label": "cap table", "severity": "high"},
    "debt_schedule": {"label": "debt schedule / loan agreements", "severity": "medium"},
    "use_of_funds": {"label": "use-of-funds plan", "severity": "medium"},
}

DOCUMENT_ALIASES = {
    "audited accounts": "audited_accounts",
    "financial statements": "audited_accounts",
    "management accounts": "management_accounts",
    "tax return": "tax_return",
    "bank statement": "bank_statement",
    "cap table": "cap_table",
    "debt schedule": "debt_schedule",
    "loan agreement": "debt_schedule",
    "use of funds": "use_of_funds",
}

SEVERITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3}
DEFAULT_STALE_DAYS = 548  # about 18 months
DEFAULT_LOW_CONFIDENCE = 0.80
MISMATCH_TOLERANCE = 0.02


def _date(value: Any) -> dt.date | None:
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    try:
        return dt.date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or value is None or value == "":
        return None
    try:
        return float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def _norm_key(value: Any) -> str:
    return str(value or "").strip().lower().replace("-", "_").replace(" ", "_")


def normalise_document_type(value: Any) -> str:
    raw = str(value or "other").strip().lower()
    return DOCUMENT_ALIASES.get(raw, _norm_key(raw) or "other")


def file_sha256(path: str | Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _flag(severity: str, category: str, issue: str, where: str, detail: str, ask: str) -> dict[str, str]:
    return {
        "severity": severity,
        "category": category,
        "issue": issue,
        "where": where,
        "detail": detail,
        "question_for_user": ask,
    }


def _rows_from_csv(path: Path) -> list[dict[str, Any]]:
    with path.open(newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        rows = []
        for line_no, row in enumerate(reader, start=2):
            clean = {_norm_key(k): v for k, v in row.items() if k}
            clean["_source_file"] = path.name
            clean["_source_ref"] = f"line {line_no}"
            rows.append(clean)
        return rows


def _rows_from_xlsx(path: Path) -> list[dict[str, Any]]:
    try:
        from openpyxl import load_workbook
    except ImportError as exc:  # pragma: no cover - dependency declared in pyproject
        raise RuntimeError("openpyxl is required for Excel intake") from exc

    wb = load_workbook(path, data_only=True, read_only=True)
    rows: list[dict[str, Any]] = []
    try:
        for ws in wb.worksheets:
            iterator = ws.iter_rows()
            try:
                header_cells = next(iterator)
            except StopIteration:
                continue
            headers = [_norm_key(c.value) for c in header_cells]
            if not any(headers):
                continue
            for cells in iterator:
                if all(c.value is None for c in cells):
                    continue
                row: dict[str, Any] = {}
                value_ref = None
                for header, cell in zip(headers, cells):
                    if not header:
                        continue
                    row[header] = cell.value
                    if header == "value":
                        value_ref = f"{ws.title}!{cell.coordinate}"
                row["_source_file"] = path.name
                row["_source_ref"] = value_ref or f"{ws.title}!row {cells[0].row}"
                row["_sheet"] = ws.title
                # A sheet named Documents/Facts implies the record type when omitted.
                if not row.get("record_type"):
                    sheet = _norm_key(ws.title)
                    if sheet in ("document", "documents"):
                        row["record_type"] = "document"
                    elif sheet in ("fact", "facts"):
                        row["record_type"] = "fact"
                rows.append(row)
    finally:
        wb.close()
    return rows


def load_structured_file(path: str | Path) -> dict[str, Any]:
    """Load one JSON, CSV or XLSX intake file into documents/facts form.

    JSON may use the existing Investor Fit evidence format:
    {"company": ..., "currency": ..., "as_of": ..., "documents": [...], "facts": [...]}

    CSV/XLSX rows use record_type=document|fact. Document rows need at least
    id/type/name. Fact rows need metric/period/value/document. Optional fact
    fields: page, cell, confidence, reviewer_status, currency, unit.
    """
    p = Path(path)
    suffix = p.suffix.lower()
    meta = {"source_file": p.name, "sha256": file_sha256(p)}
    if suffix == ".json":
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, list):
            data = {"documents": [], "facts": data}
        if not isinstance(data, dict):
            raise ValueError(f"{p.name}: JSON intake must be an object or list")
        documents = []
        for doc in data.get("documents") or []:
            documents.append({**doc, "_source_file": p.name, "_source_ref": doc.get("source_ref") or "JSON documents"})
        facts = []
        for fact in data.get("facts") or []:
            facts.append({**fact, "_source_file": p.name,
                          "_source_ref": fact.get("source_ref") or (f"page {fact['page']}" if fact.get("page") else "JSON facts")})
        return {**data, "documents": documents, "facts": facts, "_files": [meta]}

    if suffix == ".csv":
        rows = _rows_from_csv(p)
    elif suffix in (".xlsx", ".xlsm"):
        rows = _rows_from_xlsx(p)
    else:
        raise ValueError(f"Unsupported intake file type: {p.suffix}. Use .json, .csv or .xlsx")

    documents, facts = [], []
    for row in rows:
        record_type = _norm_key(row.get("record_type") or row.get("kind"))
        if record_type == "document" or (not record_type and row.get("type") and not row.get("metric")):
            documents.append(row)
        elif record_type == "fact" or row.get("metric"):
            facts.append(row)
        else:
            facts.append({**row, "_unclassified": True})
    return {"documents": documents, "facts": facts, "_files": [meta]}


def merge_intakes(intakes: Iterable[dict[str, Any]]) -> dict[str, Any]:
    merged: dict[str, Any] = {"documents": [], "facts": [], "_files": []}
    for intake in intakes:
        for key in ("company", "currency", "as_of"):
            if intake.get(key) and not merged.get(key):
                merged[key] = intake[key]
        merged["documents"].extend(intake.get("documents") or [])
        merged["facts"].extend(intake.get("facts") or [])
        merged["_files"].extend(intake.get("_files") or [])
    return merged


def build_evidence_register(
    data: dict[str, Any],
    *,
    as_of: str | dt.date | None = None,
    required_types: Iterable[str] | None = None,
    stale_days: int = DEFAULT_STALE_DAYS,
    low_confidence: float = DEFAULT_LOW_CONFIDENCE,
) -> dict[str, Any]:
    """Build the Phase 1 evidence register and deterministic intake checks."""
    as_of_date = _date(as_of) or _date(data.get("as_of")) or dt.date.today()
    base_currency = str(data.get("currency") or "").upper()
    required = [normalise_document_type(t) for t in (required_types or REQUIRED_DOCUMENTS)]
    flags: list[dict[str, str]] = []

    documents: list[dict[str, Any]] = []
    docs_by_id: dict[str, dict[str, Any]] = {}
    for raw in data.get("documents") or []:
        doc_id = str(raw.get("id") or raw.get("document_id") or "").strip()
        doc_type = normalise_document_type(raw.get("type") or raw.get("document_type"))
        name = str(raw.get("name") or raw.get("file") or doc_id or "Unnamed document")
        period_end = _date(raw.get("period_end") or raw.get("date"))
        expiry = _date(raw.get("expiry_date"))
        unit = _num(raw.get("unit"))
        doc = {
            "id": doc_id,
            "name": name,
            "type": doc_type,
            "period_end": period_end.isoformat() if period_end else None,
            "expiry_date": expiry.isoformat() if expiry else None,
            "currency": str(raw.get("currency") or base_currency or "").upper(),
            "unit": unit if unit and unit > 0 else 1.0,
            "signed": raw.get("signed"),
            "audited": raw.get("audited"),
            "audit_opinion": raw.get("audit_opinion"),
            "source_file": raw.get("_source_file") or raw.get("source_file"),
            "source_ref": raw.get("_source_ref") or raw.get("source_ref"),
        }
        documents.append(doc)
        if not doc_id:
            flags.append(_flag("high", "missing", "Document has no id", name,
                               "Facts cannot trace reliably to a document without a stable id.",
                               "Give this document a stable id and link its facts to it."))
        elif doc_id in docs_by_id:
            flags.append(_flag("high", "inconsistent", f"Duplicate document id: {doc_id}", name,
                               "Two documents share the same id, so source traces are ambiguous.",
                               "Rename one document id and update the facts that cite it."))
        else:
            docs_by_id[doc_id] = doc

        if unit is not None and unit <= 0:
            flags.append(_flag("high", "inconsistent", f"Invalid unit multiplier for {name}", name,
                               f"Unit is {unit}; it must be positive (1, 1000, 1000000).",
                               "Confirm whether figures are in units, thousands or millions."))
        if expiry and expiry < as_of_date:
            flags.append(_flag("high", "stale", f"{name} has expired", name,
                               f"Expired on {expiry.isoformat()}.",
                               "Provide a current version."))
        if period_end and (as_of_date - period_end).days > stale_days and doc_type in (
                "audited_accounts", "management_accounts", "bank_statement", "tax_return"):
            flags.append(_flag("high", "stale", f"{name} may be stale", name,
                               f"Period ended {period_end.isoformat()}, more than {stale_days} days before {as_of_date.isoformat()}.",
                               "Provide more recent accounts or statements, or record why this is the latest evidence."))
        if raw.get("signed") is False or str(raw.get("signed")).lower() == "false":
            flags.append(_flag("medium", "document", f"{name} is not signed", name,
                               "Unsigned evidence is treated as draft.",
                               "Provide the signed version or record reviewer acceptance."))
        opinion = str(raw.get("audit_opinion") or "").strip().lower()
        if doc_type == "audited_accounts" and opinion and opinion not in ("unqualified", "clean", "unmodified"):
            flags.append(_flag("high", "document", f"Audit opinion is '{opinion}'", name,
                               "A modified opinion limits reliance on the accounts.",
                               "Explain the auditor's reason and whether it is resolved."))

    present_types = {d["type"] for d in documents}
    for doc_type in required:
        if doc_type not in present_types:
            spec = REQUIRED_DOCUMENTS.get(doc_type, {"label": doc_type.replace("_", " "), "severity": "medium"})
            flags.append(_flag(spec["severity"], "missing", f"Missing {spec['label']}", "Data room",
                               "Required Phase 1 evidence was not provided.",
                               f"Provide {spec['label']}, or record why it does not exist."))

    register: list[dict[str, Any]] = []
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for raw in data.get("facts") or []:
        metric = _norm_key(raw.get("metric"))
        period = str(raw.get("period") or "").strip()
        doc_id = str(raw.get("document") or raw.get("document_id") or "").strip()
        doc = docs_by_id.get(doc_id, {})
        raw_value = _num(raw.get("value"))
        unit = _num(raw.get("unit")) or doc.get("unit") or 1.0
        confidence = _num(raw.get("confidence"))
        currency = str(raw.get("currency") or doc.get("currency") or base_currency or "").upper()
        source_ref = raw.get("source_ref") or raw.get("_source_ref") or (
            f"page {raw['page']}" if raw.get("page") else raw.get("cell"))
        entry = {
            "metric": metric,
            "period": period,
            "value": raw_value * unit if raw_value is not None else None,
            "raw_value": raw_value,
            "unit": unit,
            "currency": currency,
            "document_id": doc_id or None,
            "document_name": doc.get("name"),
            "document_type": doc.get("type"),
            "source_file": raw.get("_source_file") or raw.get("source_file") or doc.get("source_file"),
            "source_ref": source_ref,
            "confidence": confidence,
            "reviewer_status": raw.get("reviewer_status") or "unreviewed",
        }
        register.append(entry)
        where = f"{metric or 'unknown metric'} {period or 'unknown period'}"
        if raw.get("_unclassified") or not metric or not period:
            flags.append(_flag("high", "missing", "Fact is missing metric or period", where,
                               "Every register entry needs a metric and period.",
                               "Complete the metric and period, or remove the row."))
            continue
        if raw_value is None:
            flags.append(_flag("high", "inconsistent", f"Non-numeric value for {where}", where,
                               f"Value was {raw.get('value')!r}.",
                               "Provide the numeric value as printed in the source."))
            continue
        if not doc_id or doc_id not in docs_by_id:
            flags.append(_flag("high", "missing", f"Fact has no valid source document: {where}", where,
                               f"Document id {doc_id!r} is not in the document register.",
                               "Link the fact to a registered document."))
        if not source_ref:
            flags.append(_flag("medium", "missing", f"Fact has no page/cell source trace: {where}", where,
                               "A reviewer cannot find the figure quickly without a page or cell reference.",
                               "Add the page, sheet/cell or line reference."))
        if confidence is None:
            flags.append(_flag("low", "low_confidence", f"No extraction confidence recorded: {where}", where,
                               "Confidence is required before modelling reliance is judged.",
                               "Record confidence from 0 to 1, or mark the figure manually verified."))
        elif confidence < 0 or confidence > 1:
            flags.append(_flag("high", "inconsistent", f"Confidence out of range: {where}", where,
                               f"Confidence was {confidence}; expected 0 to 1.",
                               "Correct the confidence score."))
        elif confidence < low_confidence:
            flags.append(_flag("medium", "low_confidence", f"Low-confidence figure: {where}", where,
                               f"Confidence {confidence:.0%} is below the {low_confidence:.0%} review threshold.",
                               "Have a reviewer verify this figure against the source."))
        if base_currency and currency and currency != base_currency:
            flags.append(_flag("medium", "inconsistent", f"Currency differs from model currency: {where}", where,
                               f"Figure is {currency}; model currency is {base_currency}.",
                               "Record the exchange rate and date, or provide converted evidence."))
        grouped[(metric, period)].append(entry)

    # Same metric/period from different sources must agree within tolerance.
    for (metric, period), entries in sorted(grouped.items()):
        values = [e for e in entries if e["value"] is not None]
        if len(values) < 2:
            continue
        first = values[0]
        for other in values[1:]:
            if other["currency"] != first["currency"]:
                continue
            denom = max(abs(first["value"]), abs(other["value"]), 1.0)
            if abs(first["value"] - other["value"]) / denom > MISMATCH_TOLERANCE:
                flags.append(_flag(
                    "high", "inconsistent", f"{metric.replace('_', ' ')} {period} differs between sources",
                    f"{first['document_name'] or first['source_file']} vs {other['document_name'] or other['source_file']}",
                    f"{first['value']:,.2f} vs {other['value']:,.2f} {first['currency']}.",
                    "Confirm which source is correct; do not average conflicting evidence."))

    flags.extend(_deterministic_input_checks(grouped))
    flags.sort(key=lambda f: (SEVERITY_ORDER[f["severity"]], f["category"], f["issue"]))

    required_present = sum(1 for t in required if t in present_types)
    completeness = round(required_present / len(required), 4) if required else 1.0
    counts = {s: sum(1 for f in flags if f["severity"] == s) for s in SEVERITY_ORDER}
    verdict = (
        "Not ready to model: resolve critical/high evidence flags first." if counts["critical"] or counts["high"]
        else "Ready for reviewer-approved modelling with limitations recorded." if flags
        else "Evidence register complete; ready for reviewer-approved modelling."
    )
    return {
        "company": data.get("company"),
        "currency": base_currency or None,
        "as_of": as_of_date.isoformat(),
        "files": data.get("_files") or [],
        "documents": documents,
        "evidence_register": register,
        "completeness": {
            "required_present": required_present,
            "required_total": len(required),
            "score": completeness,
            "missing_types": [t for t in required if t not in present_types],
        },
        "counts_by_severity": counts,
        "verdict": verdict,
        "flags": flags,
        "limitations": [
            "Phase 1 checks structured intake only; it does not verify PDFs or value the company.",
            "A human reviewer must approve mappings, adjustments, assumptions and final valuation range.",
        ],
    }


def _deterministic_input_checks(grouped: dict[tuple[str, str], list[dict[str, Any]]]) -> list[dict[str, str]]:
    """Small arithmetic checks on registered inputs; no forecast or valuation."""
    flags: list[dict[str, str]] = []
    periods = sorted({period for _, period in grouped})

    def get(metric: str, period: str) -> float | None:
        entries = grouped.get((metric, period)) or []
        return entries[0]["value"] if entries else None

    def close(a: float, b: float) -> bool:
        return abs(a - b) <= max(1.0, MISMATCH_TOLERANCE * max(abs(a), abs(b)))

    for period in periods:
        revenue, cogs, gross = get("revenue", period), get("cogs", period), get("gross_profit", period)
        if None not in (revenue, cogs, gross) and not close(revenue - cogs, gross):
            flags.append(_flag("high", "inconsistent", f"Gross profit does not add up in {period}", period,
                               f"Revenue {revenue:,.2f} - COGS {cogs:,.2f} = {revenue - cogs:,.2f}, not {gross:,.2f}.",
                               "Confirm revenue, COGS and gross profit against source documents."))
        assets, liabilities, equity = get("total_assets", period), get("total_liabilities", period), get("equity", period)
        if None not in (assets, liabilities, equity) and not close(assets, liabilities + equity):
            flags.append(_flag("critical", "inconsistent", f"Balance sheet does not balance in {period}", period,
                               f"Assets {assets:,.2f} vs liabilities + equity {liabilities + equity:,.2f}.",
                               "Find the missing or misstated balance-sheet line before modelling."))
        opening, change, closing = get("opening_cash", period), get("net_change_in_cash", period), get("cash", period)
        if None not in (opening, change, closing) and not close(opening + change, closing):
            flags.append(_flag("high", "inconsistent", f"Cash does not reconcile in {period}", period,
                               f"Opening {opening:,.2f} + change {change:,.2f} = {opening + change:,.2f}, not {closing:,.2f}.",
                               "Confirm opening cash, cash-flow change and closing cash."))
        for metric in ("cash", "receivables", "inventory", "ppe_net", "total_assets"):
            value = get(metric, period)
            if value is not None and value < 0:
                flags.append(_flag("high", "implausible", f"Negative {metric.replace('_', ' ')} in {period}", period,
                                   f"Value is {value:,.2f}.",
                                   "Confirm whether this is an overdraft/presentation issue or an intake error."))
    return flags


def intake_files(paths: Iterable[str | Path], **kwargs: Any) -> dict[str, Any]:
    return build_evidence_register(merge_intakes(load_structured_file(p) for p in paths), **kwargs)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build a local Investor Fit Phase 1 evidence register")
    parser.add_argument("files", nargs="+", help="Structured .json, .csv or .xlsx intake files")
    parser.add_argument("--as-of", help="Review date, YYYY-MM-DD")
    parser.add_argument("--out", help="Write JSON register to this local path")
    args = parser.parse_args(argv)
    result = intake_files(args.files, as_of=args.as_of)
    text = json.dumps(result, indent=2, ensure_ascii=False)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
