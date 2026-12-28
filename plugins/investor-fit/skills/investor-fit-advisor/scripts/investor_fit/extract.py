"""Phase 4 local valuation workbench: PDF/Word extraction assistance.

Local-first, deterministic, standard library only. Extracts *candidate*
figures from text-based PDFs and DOCX files with a source trace (file,
page/paragraph/table cell), detected label/period/unit/currency and a
confidence score. Candidates enter a review queue: nothing reaches the
Phase 1 evidence register or any model until a reviewer approves or
corrects it. Scanned/image PDFs are flagged as needing OCR or manual
entry -- this module does not perform OCR and never claims to.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import zipfile
import zlib
from pathlib import Path
from typing import Any, Iterable
from xml.etree import ElementTree as ET

METRIC_ALIASES: dict[str, list[str]] = {
    "revenue": ["revenue", "turnover", "total revenue", "net sales", "sales"],
    "cost_of_sales": ["cost of sales", "cost of goods sold", "cogs"],
    "gross_profit": ["gross profit"],
    "operating_expenses": ["operating expenses", "operating costs", "administrative expenses"],
    "ebitda": ["ebitda"],
    "depreciation": ["depreciation", "depreciation and amortisation", "depreciation and amortization"],
    "ebit": ["ebit", "operating profit", "operating income"],
    "interest_expense": ["interest expense", "finance costs", "interest paid"],
    "profit_before_tax": ["profit before tax", "earnings before tax"],
    "tax_expense": ["tax expense", "income tax", "taxation"],
    "net_income": ["net income", "net profit", "profit after tax", "profit for the year"],
    "total_assets": ["total assets"],
    "total_liabilities": ["total liabilities"],
    "total_equity": ["total equity", "shareholders' equity", "shareholders equity", "net assets"],
    "cash": ["cash and cash equivalents", "cash at bank", "cash"],
    "debt": ["total debt", "borrowings", "loans and borrowings", "interest-bearing debt"],
    "capex": ["capital expenditure", "capex", "purchase of property plant and equipment"],
    "operating_cash_flow": ["net cash from operating activities", "operating cash flow",
                            "cash generated from operations"],
    "shares_outstanding": ["shares outstanding", "shares in issue", "weighted average shares"],
}
# Longest alias first so "total revenue" beats "revenue", "net profit" beats...
_ALIAS_INDEX = sorted(
    ((alias, metric) for metric, aliases in METRIC_ALIASES.items() for alias in aliases),
    key=lambda pair: -len(pair[0]))

CURRENCIES = {"€": "EUR", "$": "USD", "£": "GBP", "eur": "EUR", "usd": "USD",
              "gbp": "GBP", "huf": "HUF", "ft": "HUF"}
SCALES = {"thousand": 1_000.0, "thousands": 1_000.0, "k": 1_000.0,
          "million": 1_000_000.0, "millions": 1_000_000.0, "m": 1_000_000.0,
          "billion": 1_000_000_000.0, "bn": 1_000_000_000.0}
NUMBER_RE = re.compile(
    r"(?P<paren>\()?\s*(?P<cur>€|\$|£|EUR|USD|GBP|HUF)?\s*"
    r"(?P<num>-?\d{1,3}(?:,\d{3})+(?:\.\d+)?|-?\d{1,3}(?: \d{3})+(?:\.\d+)?|-?\d+(?:\.\d+)?)"
    r"\s*(?P<scale>thousands?|millions?|billions?|bn|k|m)?\b\s*(?P<pct>%)?\s*(?(paren)\))",
    re.IGNORECASE)
PERIOD_RE = re.compile(
    r"(?:FY\s?(\d{4})|year ended[^0-9]*(\d{4})|(Q[1-4])\s?(\d{4})|(\d{4})/(\d{2})\b|\b(20\d{2})\b)",
    re.IGNORECASE)
UNIT_HEADER_RE = re.compile(
    r"\(?\s*(?:in\s+)?(€|\$|£|EUR|USD|GBP|HUF)?\s*(thousands?|millions?|billions?)\s*\)?",
    re.IGNORECASE)


def _flag(severity, category, issue, where, detail, ask):
    return {"severity": severity, "category": category, "issue": issue, "where": where,
            "detail": detail, "question_for_user": ask}


def file_sha256(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------- PDF ----

def _pdf_literal(raw: bytes) -> str:
    out, i = bytearray(), 0
    while i < len(raw):
        c = raw[i]
        if c == 0x5C and i + 1 < len(raw):  # backslash escape
            n = raw[i + 1]
            mapping = {ord("n"): 10, ord("r"): 13, ord("t"): 9, ord("("): 40,
                       ord(")"): 41, ord("\\"): 92}
            if n in mapping:
                out.append(mapping[n]); i += 2
            elif 48 <= n <= 55:  # octal, up to 3 digits
                j, val = i + 1, 0
                while j < len(raw) and j < i + 4 and 48 <= raw[j] <= 55:
                    val = val * 8 + (raw[j] - 48); j += 1
                out.append(val & 0xFF); i = j
            else:
                out.append(n); i += 2
        else:
            out.append(c); i += 1
    data = bytes(out)
    if data.startswith(b"\xfe\xff"):
        return data[2:].decode("utf-16-be", "replace")
    return data.decode("latin-1", "replace")


def _pdf_hex(raw: bytes) -> str:
    text = re.sub(rb"\s+", b"", raw)
    if len(text) % 2:
        text += b"0"
    try:
        data = bytes.fromhex(text.decode("ascii"))
    except ValueError:
        return ""
    if data.startswith(b"\xfe\xff"):
        return data[2:].decode("utf-16-be", "replace")
    # UTF-16BE without BOM is common for embedded fonts: NUL-padded ASCII.
    if len(data) > 1 and data[0] == 0 and all(data[i] == 0 for i in range(0, len(data), 2)):
        return data.decode("utf-16-be", "replace")
    return data.decode("latin-1", "replace")


def _content_text(content: bytes) -> str:
    """Extract shown text from a PDF content stream (Tj/TJ/'/\")."""
    parts: list[str] = []
    token_re = re.compile(
        rb"\((?:\\.|[^\\()])*\)|<[0-9A-Fa-f\s]+>|\[(?:[^\]]|\](?!\s*TJ))*\]\s*TJ"
        rb"|\b(Tj|TJ|'|\"|Td|TD|T\*|ET)\b", re.DOTALL)
    pending: list[str] = []
    for m in token_re.finditer(content):
        tok = m.group(0)
        if tok.startswith(b"("):
            pending.append(_pdf_literal(tok[1:-1]))
        elif tok.startswith(b"<"):
            pending.append(_pdf_hex(tok[1:-1]))
        elif tok.startswith(b"["):
            pieces = []
            for sub in re.finditer(rb"\((?:\\.|[^\\()])*\)|<[0-9A-Fa-f\s]+>|-?\d+(?:\.\d+)?", tok):
                s = sub.group(0)
                if s.startswith(b"("):
                    pieces.append(_pdf_literal(s[1:-1]))
                elif s.startswith(b"<"):
                    pieces.append(_pdf_hex(s[1:-1]))
                else:  # TJ kerning adjustment: large negative gap = word space
                    try:
                        if float(s) < -120:
                            pieces.append(" ")
                    except ValueError:
                        pass
            pending.append("".join(pieces))
        else:
            op = tok.decode("latin-1")
            if op in ("Tj", "TJ", "'", '"'):
                if op in ("'", '"'):
                    parts.append("\n")
                parts.append("".join(pending)); pending = []
            elif op in ("Td", "TD", "T*", "ET"):
                if pending:
                    parts.append("".join(pending)); pending = []
                parts.append("\n")
    if pending:
        parts.append("".join(pending))
    return "".join(parts)


def extract_pdf_pages(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    """Return (page texts in document order, flags). Stdlib only."""
    flags: list[dict[str, str]] = []
    data = path.read_bytes()
    if not data.startswith(b"%PDF"):
        return [], [_flag("critical", "document", f"{path.name} is not a PDF", path.name,
                           "File does not start with a PDF header.",
                           "Provide the original PDF or a structured export.")]
    if b"/Encrypt" in data:
        return [], [_flag("critical", "document", f"{path.name} is encrypted", path.name,
                           "Encrypted PDFs cannot be extracted locally.",
                           "Provide an unencrypted copy or enter figures manually.")]
    objects: dict[int, bytes] = {}
    for m in re.finditer(rb"(\d+)\s+\d+\s+obj\b(.*?)\bendobj\b", data, re.DOTALL):
        objects[int(m.group(1))] = m.group(2)
    if not objects:
        return [], [_flag("critical", "document", f"{path.name} appears corrupt", path.name,
                           "No PDF objects could be parsed.",
                           "Re-export the document and try again.")]

    def stream_text(body: bytes) -> str | None:
        sm = re.search(rb"stream\r?\n(.*?)\r?\nendstream", body, re.DOTALL)
        if not sm:
            return None
        raw = sm.group(1)
        if b"FlateDecode" in body:
            try:
                raw = zlib.decompress(raw)
            except zlib.error:
                return None
        return _content_text(raw)

    # Page order from the /Pages Kids array when present.
    page_refs: list[int] = []
    for body in objects.values():
        if re.search(rb"/Type\s*/Pages\b", body):
            kids = re.search(rb"/Kids\s*\[(.*?)\]", body, re.DOTALL)
            if kids:
                page_refs = [int(n) for n in re.findall(rb"(\d+)\s+\d+\s+R", kids.group(1))]
            break
    if not page_refs:
        page_refs = [num for num, body in sorted(objects.items())
                     if re.search(rb"/Type\s*/Page\b(?!s)", body)]
    pages: list[str] = []
    for ref in page_refs:
        body = objects.get(ref, b"")
        texts = []
        contents = re.search(rb"/Contents\s+(\d+)\s+\d+\s+R", body)
        array = re.search(rb"/Contents\s*\[(.*?)\]", body, re.DOTALL)
        refs = [int(contents.group(1))] if contents else (
            [int(n) for n in re.findall(rb"(\d+)\s+\d+\s+R", array.group(1))] if array else [])
        for cref in refs:
            text = stream_text(objects.get(cref, b""))
            if text:
                texts.append(text)
        pages.append("\n".join(texts))
    if not pages:  # fall back to any text-bearing stream, order of appearance
        for num in sorted(objects):
            text = stream_text(objects[num])
            if text and text.strip():
                pages.append(text)
    if pages and not any(p.strip() for p in pages):
        flags.append(_flag("high", "document", f"{path.name} has no extractable text", path.name,
                           "Pages contain no text layer; this looks like a scanned/image PDF. "
                           "No OCR is performed by this tool.",
                           "Run OCR externally, provide a text PDF, or enter figures manually."))
    elif not pages:
        flags.append(_flag("high", "document", f"No pages parsed from {path.name}", path.name,
                           "The PDF structure could not be read with the local parser.",
                           "Re-export as a text PDF or provide structured figures."))
    return pages, flags


# --------------------------------------------------------------- DOCX ----

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _docx_text(elem) -> str:
    return "".join(node.text or "" for node in elem.iter(f"{_W}t"))


def extract_docx_blocks(path: Path) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """Return blocks: {text, trace} for paragraphs and table rows."""
    flags: list[dict[str, str]] = []
    data = path.read_bytes()
    if data.startswith(b"\xd0\xcf\x11\xe0"):  # OLE compound = legacy .doc or encrypted
        return [], [_flag("critical", "document", f"{path.name} is not a readable DOCX", path.name,
                           "Legacy binary or password-protected Office format.",
                           "Save as unprotected .docx or provide structured figures.")]
    try:
        with zipfile.ZipFile(path) as zf:
            names = set(zf.namelist())
            if "word/document.xml" not in names:
                raise KeyError("word/document.xml")
            xml = zf.read("word/document.xml")
    except (zipfile.BadZipFile, KeyError, OSError):
        return [], [_flag("critical", "document", f"{path.name} appears corrupt", path.name,
                           "DOCX archive could not be opened.",
                           "Re-save the document and try again.")]
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return [], [_flag("critical", "document", f"{path.name} appears corrupt", path.name,
                           "Document XML could not be parsed.",
                           "Re-save the document and try again.")]
    blocks: list[dict[str, Any]] = []
    body = root.find(f"{_W}body")
    if body is None:
        return blocks, flags
    para_no = table_no = 0
    for child in body:
        if child.tag == f"{_W}p":
            para_no += 1
            text = _docx_text(child).strip()
            if text:
                blocks.append({"text": text, "trace": f"paragraph {para_no}", "in_table": False})
        elif child.tag == f"{_W}tbl":
            table_no += 1
            for row_no, row in enumerate(child.findall(f"{_W}tr"), start=1):
                cells = [_docx_text(c).strip() for c in row.findall(f"{_W}tc")]
                if any(cells):
                    blocks.append({"text": " | ".join(cells), "cells": cells,
                                   "trace": f"table {table_no} row {row_no}", "in_table": True})
    if not blocks:
        flags.append(_flag("high", "document", f"{path.name} contains no text", path.name,
                           "No paragraphs or tables with text were found.",
                           "Check this is the right document."))
    return blocks, flags


# ---------------------------------------------------------- candidates ----

def _period(text: str) -> str | None:
    m = PERIOD_RE.search(text)
    if not m:
        return None
    fy, ended, quarter, qyear, slash_year, _slash, bare = m.groups()
    if quarter and qyear:
        return f"{qyear}-{quarter.upper()}"
    year = fy or ended or slash_year or bare
    return f"FY{year}" if year else None


def _match_label(text: str) -> tuple[str, str] | None:
    low = " " + re.sub(r"[^a-z' ]", " ", text.lower()) + " "
    low = re.sub(r"\s+", " ", low)
    for alias, metric in _ALIAS_INDEX:
        if f" {alias} " in low or low.strip().startswith(alias):
            return metric, alias
    return None


def _numbers(text: str) -> list[dict[str, Any]]:
    found = []
    for m in NUMBER_RE.finditer(text):
        raw_num = m.group("num").replace(",", "").replace(" ", "")
        try:
            value = float(raw_num)
        except ValueError:
            continue
        if m.group("paren"):
            value = -abs(value)
        scale_word = (m.group("scale") or "").lower()
        # A bare 4-digit year is a period, not a figure.
        if not m.group("cur") and not scale_word and re.fullmatch(r"20\d{2}", raw_num):
            continue
        found.append({"value": value, "raw": m.group(0).strip(),
                      "currency": CURRENCIES.get((m.group("cur") or "").lower()),
                      "scale": SCALES.get(scale_word, 1.0),
                      "is_percent": bool(m.group("pct")), "span": m.span()})
    return found


def candidates_from_lines(lines: list[dict[str, Any]], *, source_file: str,
                          document_id: str | None = None) -> list[dict[str, Any]]:
    """lines: {text, trace, in_table?, cells?}. Returns candidate dicts."""
    doc_currency, doc_scale = None, 1.0
    for line in lines:  # document unit header, e.g. "(EUR thousands)"
        m = UNIT_HEADER_RE.search(line["text"])
        if m and ("(" in line["text"] or "in " in line["text"].lower()):
            doc_currency = CURRENCIES.get((m.group(1) or "").lower(), doc_currency)
            doc_scale = SCALES.get(m.group(2).lower(), 1.0)
            break
    candidates: list[dict[str, Any]] = []
    header_periods: list[str | None] = []
    for line in lines:
        text = line["text"].strip()
        if not text:
            continue
        label = _match_label(text)
        numbers = _numbers(text)
        periods_in_line = [_period(seg) for seg in re.split(r"[|]", text)]
        if label is None:
            if any(periods_in_line) and not numbers:
                header_periods = periods_in_line  # table year header row
            continue
        metric, alias = label
        if not numbers:
            continue
        line_period = _period(text)
        for idx, num in enumerate(numbers):
            period = line_period
            if line.get("in_table") and header_periods:
                # cells[0] is the label; number idx maps to column idx+1
                col = idx + 1
                if col < len(header_periods) and header_periods[col]:
                    period = header_periods[col]
            currency = num["currency"] or doc_currency
            scale = num["scale"] if num["scale"] != 1.0 else doc_scale
            confidence = 0.55
            if alias == metric.replace("_", " "):
                confidence += 0.15
            if period:
                confidence += 0.15
            if currency:
                confidence += 0.05
            if scale != 1.0:
                confidence += 0.05
            if line.get("in_table"):
                confidence += 0.05
            ambiguity = []
            if len(numbers) > 1 and not (line.get("in_table") and header_periods):
                ambiguity.append("multiple figures on one line; column meaning unconfirmed")
                confidence -= 0.15
            if not period:
                ambiguity.append("period not detected")
            if num["is_percent"]:
                ambiguity.append("figure is a percentage")
                confidence -= 0.10
            candidates.append({
                "candidate_id": f"{source_file}:{line['trace']}:{metric}:{idx}",
                "metric": metric, "label_found": alias, "period": period,
                "raw_value": num["value"], "raw_text": num["raw"],
                "value": num["value"] * scale, "unit": scale, "currency": currency,
                "is_percent": num["is_percent"],
                "confidence": round(max(0.05, min(0.95, confidence)), 2),
                "ambiguity": ambiguity, "source_file": source_file,
                "source_ref": line["trace"], "document_id": document_id,
                "line_text": text[:240], "reviewer_status": "pending",
            })
    return candidates


def extract_file(path: str | Path, *, document_id: str | None = None) -> dict[str, Any]:
    path = Path(path)
    suffix = path.suffix.lower()
    flags: list[dict[str, str]] = []
    candidates: list[dict[str, Any]] = []
    if suffix == ".pdf":
        pages, flags = extract_pdf_pages(path)
        lines = [{"text": raw, "trace": f"page {page_no}", "in_table": False}
                 for page_no, page in enumerate(pages, start=1)
                 for raw in page.splitlines() if raw.strip()]
        candidates = candidates_from_lines(lines, source_file=path.name,
                                           document_id=document_id)
    elif suffix == ".docx":
        blocks, flags = extract_docx_blocks(path)
        candidates = candidates_from_lines(blocks, source_file=path.name,
                                           document_id=document_id)
    else:
        flags.append(_flag("high", "document", f"Unsupported file type: {path.name}", path.name,
                           "Phase 4 extraction covers PDF and DOCX only.",
                           "Provide PDF/DOCX, or structured Excel/CSV/JSON for Phase 1."))
    return {"source_file": path.name, "sha256": file_sha256(path) if path.exists() else None,
            "candidates": candidates, "flags": flags}


# -------------------------------------------------------- review queue ----

def build_review_queue(extractions: Iterable[dict[str, Any]], *,
                       register: Iterable[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Assemble pending candidates; flag duplicates/conflicts vs register."""
    queue: list[dict[str, Any]] = []
    flags: list[dict[str, str]] = []
    for extraction in extractions:
        flags.extend(extraction.get("flags") or [])
        queue.extend(extraction.get("candidates") or [])
    register_index: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for entry in register or []:
        register_index.setdefault((entry.get("metric"), entry.get("period")), []).append(entry)
    seen: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for cand in queue:
        key = (cand["metric"], cand.get("period"))
        for prior in seen.get(key, []):
            if abs(prior["value"] - cand["value"]) <= max(1.0, abs(cand["value"]) * 0.001):
                cand["ambiguity"].append(
                    f"duplicate of candidate from {prior['source_file']} {prior['source_ref']}")
            else:
                cand["ambiguity"].append(
                    f"conflicts with candidate {prior['value']:,.2f} from "
                    f"{prior['source_file']} {prior['source_ref']}")
                flags.append(_flag("high", "inconsistent",
                                   f"Conflicting extracted {cand['metric']} {cand.get('period')}",
                                   cand["source_file"],
                                   f"{cand['value']:,.2f} vs {prior['value']:,.2f}; reviewer must choose.",
                                   "Approve the correct figure and reject the other."))
        seen.setdefault(key, []).append(cand)
        for entry in register_index.get(key, []):
            if entry.get("value") is None:
                continue
            if abs(entry["value"] - cand["value"]) <= max(1.0, abs(cand["value"]) * 0.001):
                cand["ambiguity"].append("already in evidence register with same value")
            else:
                cand["ambiguity"].append(
                    f"conflicts with evidence register value {entry['value']:,.2f}")
                flags.append(_flag("high", "inconsistent",
                                   f"Extracted {cand['metric']} {cand.get('period')} conflicts with register",
                                   cand["source_file"],
                                   f"Extracted {cand['value']:,.2f} vs register {entry['value']:,.2f}.",
                                   "Confirm which source is correct before approving."))
        if cand["confidence"] < 0.80:
            flags.append(_flag("medium", "document",
                               f"Low-confidence extraction: {cand['metric']} {cand.get('period')}",
                               f"{cand['source_file']} {cand['source_ref']}",
                               f"Confidence {cand['confidence']:.2f}; {'; '.join(cand['ambiguity']) or 'check label/period'}.",
                               "Reviewer to verify against the source line before approving."))
    return {"queue": queue, "flags": flags,
            "pending": sum(1 for c in queue if c["reviewer_status"] == "pending")}


def apply_review(queue_result: dict[str, Any],
                 decisions: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """decisions: candidate_id -> {action: approve|reject|correct, reviewer,
    value?, metric?, period?, currency?, note?}. Only approved/corrected
    candidates become Phase 1 facts. Unreviewed candidates never pass."""
    facts, reviewed, flags = [], [], []
    for cand in queue_result["queue"]:
        decision = decisions.get(cand["candidate_id"]) or {}
        action = str(decision.get("action") or "").lower()
        reviewer = str(decision.get("reviewer") or "").strip()
        entry = {**cand}
        if action in ("approve", "correct") and not reviewer:
            flags.append(_flag("high", "document",
                               f"Approval without reviewer: {cand['candidate_id']}",
                               cand["source_file"], "A named reviewer is required.",
                               "Record who approved this figure."))
            action = ""
        if action == "reject":
            entry["reviewer_status"] = "rejected"
        elif action in ("approve", "correct"):
            if action == "correct":
                for field in ("metric", "period", "currency"):
                    if decision.get(field):
                        entry[field] = decision[field]
                if decision.get("value") is not None:
                    entry["value"] = float(decision["value"])
                    entry["raw_value"] = entry["value"] / (entry["unit"] or 1.0)
            entry["reviewer_status"] = "approved" if action == "approve" else "corrected"
            entry["reviewer"] = reviewer
            if not entry.get("period"):
                flags.append(_flag("high", "missing",
                                   f"Approved figure has no period: {cand['candidate_id']}",
                                   cand["source_file"], "Period is required for the register.",
                                   "Correct the period before approving."))
            else:
                facts.append({
                    "metric": entry["metric"], "period": entry["period"],
                    "value": entry["raw_value"], "unit": entry["unit"],
                    "currency": entry.get("currency"), "document": entry.get("document_id"),
                    "source_file": entry["source_file"], "source_ref": entry["source_ref"],
                    "confidence": entry["confidence"],
                    "reviewer_status": entry["reviewer_status"],
                })
        else:
            entry["reviewer_status"] = "pending"
        if decision.get("note"):
            entry["review_note"] = decision["note"]
        reviewed.append(entry)
    return {"facts": facts, "reviewed": reviewed, "flags": flags,
            "pending": sum(1 for c in reviewed if c["reviewer_status"] == "pending"),
            "approved": len(facts)}


def extract_files(paths: Iterable[str | Path], *,
                  register: Iterable[dict[str, Any]] | None = None,
                  document_id: str | None = None) -> dict[str, Any]:
    return build_review_queue(
        [extract_file(p, document_id=document_id) for p in paths], register=register)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Extract candidate figures from PDF/DOCX into a review queue. "
                    "Nothing is accepted without reviewer approval.")
    parser.add_argument("files", nargs="+", help="PDF/DOCX files in the local data room")
    parser.add_argument("--register", help="Phase 1 register JSON for duplicate/conflict checks")
    parser.add_argument("--decisions", help="Review decisions JSON: candidate_id -> decision")
    parser.add_argument("--out", help="Write queue/facts JSON here instead of stdout")
    args = parser.parse_args(argv)
    register = None
    if args.register:
        payload = json.loads(Path(args.register).read_text(encoding="utf-8"))
        register = payload.get("register") if isinstance(payload, dict) else payload
    result = extract_files(args.files, register=register)
    if args.decisions:
        decisions = json.loads(Path(args.decisions).read_text(encoding="utf-8"))
        result = {**result, **apply_review(result, decisions)}
    text = json.dumps(result, indent=2, default=str)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
