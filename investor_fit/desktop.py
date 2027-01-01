"""Local real-case desktop workbench. Cases stay on this machine.

No investor matching, no external calls, no fictional default company.
Create a case (name or codename), import documents, review extracted
figures, edit approved inputs, then run model/valuation/maps/report.
"""
from __future__ import annotations
import argparse, base64, datetime as dt, hashlib, html, json, re, shutil
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .extract import apply_review, build_review_queue, extract_file
from .intake import build_evidence_register, load_structured_file
from .mindmaps import build_mind_maps, write_mind_maps
from .model import run_model
from .valuation import run_valuation, write_excel, write_report

SUPPORTED = {".pdf", ".docx", ".xlsx", ".csv", ".json"}
MODEL_TEMPLATE = {
    "company": "", "currency": "", "historical": [],
    "opening": {"cash": None, "receivables": None, "inventory": None,
                "ppe_net": None, "payables": None, "debt": None,
                "tax_payable": None, "share_capital": None,
                "retained_earnings": None},
    "forecast": [],
    "assumptions": [{"name": "tax_rate", "value": None, "approved": False,
                     "owner": "", "rationale": "", "evidence": ""}],
    "_instructions": "Fill from reviewed documents. Set approved=true only "
                     "for judgement inputs you have reviewed. Forecast rows "
                     "need period plus units/price or revenue_growth, "
                     "cogs_pct_revenue or unit_cost, opex_fixed, capex, "
                     "depreciation_rate, working-capital days, debt terms."}
VALUATION_TEMPLATE = {
    "valuation": {
        "wacc": {"value": None, "approved": False, "owner": "",
                 "rationale": "", "evidence": ""},
        "terminal_growth": {"value": None, "approved": False, "owner": "",
                            "rationale": "", "evidence": ""},
        "discount_timing": {"value": "end_year", "approved": False,
                            "owner": "", "rationale": "", "evidence": ""},
        "bridge": {}, "nav_lines": [], "comps": [],
        "weights": {"value": {}, "approved": False, "owner": "",
                    "rationale": "", "evidence": ""},
        "range_pct": 0.10, "shares_outstanding": None},
    "_instructions": "Approve WACC/growth/timing/weights yourself with "
                     "evidence. Comps must be sourced and dated. Nothing "
                     "is chosen autonomously."}


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")
    if not slug:
        raise ValueError("Case name or codename is required")
    return slug[:80]


def _read(path: Path, default):
    return json.loads(path.read_text()) if path.exists() else default


def _write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, default=str) + "\n")


class Case:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.meta = _read(self.root / "case.json", {})
        if not self.meta:
            raise ValueError(f"No case at {root}; create one first")

    @property
    def name(self):
        return self.meta["name"]

    def path(self, *parts):
        return self.root.joinpath(*parts)


def create_case(base: Path, name: str, currency: str = "") -> Case:
    root = Path(base) / slugify(name)
    if (root / "case.json").exists():
        return Case(root)
    for folder in ("documents", "inputs", "work", "outputs"):
        (root / folder).mkdir(parents=True, exist_ok=True)
    _write(root / "case.json", {
        "name": name, "codename": slugify(name), "currency": currency.upper(),
        "created": dt.date.today().isoformat(),
        "confidentiality": "local only; never commit or upload this folder"})
    model = {**MODEL_TEMPLATE, "company": name, "currency": currency.upper()}
    _write(root / "inputs/model.json", model)
    _write(root / "inputs/valuation.json", VALUATION_TEMPLATE)
    _write(root / "work/inventory.json", [])
    _write(root / "work/decisions.json", {})
    (root / "README-CASE.md").write_text(
        f"# {name}\n\nLocal case workspace. Drop documents via the UI or "
        "`import`, review extracted figures, edit `inputs/model.json` and "
        "`inputs/valuation.json`, then run. This folder is gitignored and "
        "must never be pushed.\n")
    return Case(root)


def list_cases(base: Path):
    base = Path(base)
    if not base.exists():
        return []
    return [Case(p) for p in sorted(base.iterdir())
            if (p / "case.json").exists()]


def _sha(path: Path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def import_documents(case: Case, paths) -> dict:
    inventory = _read(case.path("work/inventory.json"), [])
    known = {item["sha256"] for item in inventory}
    added, skipped = [], []
    for source in paths:
        source = Path(source)
        if source.suffix.lower() not in SUPPORTED:
            skipped.append(f"{source.name}: unsupported type")
            continue
        digest = _sha(source)
        if digest in known:
            skipped.append(f"{source.name}: duplicate hash")
            continue
        dest = case.path("documents", source.name)
        if dest.exists():
            dest = case.path("documents", f"{source.stem}-{digest[:8]}{source.suffix}")
        shutil.copy2(source, dest)
        item = {"id": f"doc-{digest[:10]}", "name": dest.name,
                "type": _doc_type(dest.name), "sha256": digest,
                "bytes": dest.stat().st_size,
                "imported": dt.date.today().isoformat(),
                "source_file": str(dest)}
        inventory.append(item); known.add(digest); added.append(item)
    _write(case.path("work/inventory.json"), inventory)
    refresh(case)
    return {"added": added, "skipped": skipped, "inventory": inventory}


def _doc_type(name: str) -> str:
    low = name.lower()
    for key, kind in (("audited", "audited_accounts"),
                      ("management", "management_accounts"),
                      ("bank", "bank_statement"), ("tax", "tax_return"),
                      ("cap table", "cap_table"), ("cap_table", "cap_table"),
                      ("debt", "debt_schedule"), ("use of", "use_of_funds"),
                      ("forecast", "forecast"), ("budget", "forecast")):
        if key in low:
            return kind
    return "other"


def refresh(case: Case) -> dict:
    """Re-extract, apply saved decisions, rebuild evidence register."""
    inventory = _read(case.path("work/inventory.json"), [])
    extractions, structured_facts = [], []
    for item in inventory:
        path = case.path("documents", item["name"])
        if path.suffix.lower() in (".pdf", ".docx"):
            extractions.append(extract_file(path, document_id=item["id"]))
        elif path.suffix.lower() in (".xlsx", ".csv", ".json"):
            try:
                data = load_structured_file(path)
                structured_facts.extend(data.get("facts") or [])
            except Exception as exc:  # surfaced, never hidden
                extractions.append({"candidates": [], "flags": [{
                    "severity": "high", "category": "document",
                    "issue": f"Could not read {item['name']}",
                    "where": item["name"], "detail": str(exc),
                    "ask": "Fix the file format and re-import."}]})
    queue = build_review_queue(extractions)
    decisions = _read(case.path("work/decisions.json"), {})
    reviewed = apply_review(queue, decisions)
    facts = reviewed["facts"] + structured_facts
    evidence = build_evidence_register({
        "currency": case.meta.get("currency") or "",
        "documents": inventory, "facts": facts})
    state = {"inventory": inventory, "queue": reviewed["reviewed"],
             "pending": reviewed["pending"], "approved_facts": len(facts),
             "evidence": evidence,
             "flags": queue["flags"] + reviewed["flags"] + evidence["flags"]}
    _write(case.path("work/state.json"), state)
    return state


def decide(case: Case, candidate_id: str, action: str, reviewer: str,
           value=None, period=None, note="") -> dict:
    if action in ("approve", "correct") and not reviewer.strip():
        raise ValueError("Named reviewer required to approve/correct")
    decisions = _read(case.path("work/decisions.json"), {})
    decisions[candidate_id] = {"action": action, "reviewer": reviewer,
                               "value": value, "period": period, "note": note}
    _write(case.path("work/decisions.json"), decisions)
    return refresh(case)


def blockers(case: Case, state: dict) -> list[str]:
    out = []
    if not state["inventory"]:
        out.append("No documents imported yet.")
    if state["pending"]:
        out.append(f"{state['pending']} extracted figure(s) still pending review.")
    missing = [f["issue"] for f in state["evidence"]["flags"]
               if f["category"] == "missing"]
    out.extend(missing[:8])
    model = _read(case.path("inputs/model.json"), {})
    if not model.get("forecast"):
        out.append("inputs/model.json has no forecast rows.")
    if any(v is None for v in (model.get("opening") or {}).values()):
        out.append("Opening balance sheet incomplete in inputs/model.json.")
    for assumption in model.get("assumptions") or []:
        if not assumption.get("approved") or assumption.get("value") is None:
            out.append(f"Assumption not approved: {assumption.get('name')}")
    valuation = (_read(case.path("inputs/valuation.json"), {})
                 .get("valuation") or {})
    for key in ("wacc", "terminal_growth", "discount_timing"):
        entry = valuation.get(key) or {}
        if not entry.get("approved") or entry.get("value") is None:
            out.append(f"Valuation input not approved: {key}")
    return out


def run_case(case: Case) -> dict:
    state = refresh(case)
    blocks = blockers(case, state)
    model_input = _read(case.path("inputs/model.json"), {})
    model_input.setdefault("company", case.name)
    model = valuation = None
    outputs = {}
    model_ready = bool(model_input.get("forecast")) and not any(
        v is None for v in (model_input.get("opening") or {}).values())
    if model_ready:
        model = run_model(model_input)
        _write(case.path("outputs/model.json"), model)
        outputs["model"] = "outputs/model.json"
        merged = {**model_input,
                  **_read(case.path("inputs/valuation.json"), {})}
        merged.pop("_instructions", None)
        valuation = run_valuation(merged)
        _write(case.path("outputs/valuation.json"), valuation)
        write_excel(valuation, case.path("outputs/valuation.xlsx"))
        write_report(valuation, case.path("outputs/valuation-report.md"))
        outputs.update(valuation="outputs/valuation.json",
                       excel="outputs/valuation.xlsx",
                       report="outputs/valuation-report.md")
    maps = build_mind_maps(
        company=case.name, currency=case.meta.get("currency") or "USD",
        evidence=state["evidence"],
        extraction={"queue": state["queue"], "flags": state["flags"]},
        model_input=model_input, model=model or {},
        valuation=valuation or {})
    outputs.update(write_mind_maps(maps, case.path("outputs/mind-maps")))
    summary = {"case": case.name, "documents": len(state["inventory"]),
               "pending_review": state["pending"],
               "approved_facts": state["approved_facts"],
               "blockers": blocks, "outputs": outputs,
               "model_run": model is not None,
               "valuation_run": valuation is not None}
    _write(case.path("outputs/summary.json"), summary)
    lines = [f"# {case.name} — case summary", "",
             f"Documents: {summary['documents']} · Approved facts: "
             f"{summary['approved_facts']} · Pending review: "
             f"{summary['pending_review']}", "", "## Blockers"]
    lines += [f"- {b}" for b in blocks] or ["- None recorded."]
    lines += ["", "## Outputs"] + [f"- {k}: `{v}`" for k, v in outputs.items()]
    case.path("outputs/case-report.md").write_text("\n".join(lines) + "\n")
    return summary


def dashboard_html(base: Path) -> str:
    cases = list_cases(base)
    rows = "".join(
        f"<li><a href='/case/{html.escape(c.meta['codename'])}'>"
        f"{html.escape(c.name)}</a></li>" for c in cases) or "<li>No cases yet</li>"
    return f"""<!doctype html><title>Investor Fit Desktop</title>
<h1>Investor Fit Desktop — real cases</h1>
<p>Local only. Modelling, valuation, analysis, brainstorming, mind maps.
No investor matching here.</p><ul>{rows}</ul>
<h2>New case</h2><form method=post action=/create>
<input name=name placeholder='Case name or codename' required>
<input name=currency placeholder='Currency e.g. EUR' size=8>
<button>Create / open case</button></form>"""


def case_html(case: Case) -> str:
    state = refresh(case)
    blocks = blockers(case, state)
    docs = "".join(f"<li>{html.escape(d['name'])} · {d['type']} · "
                   f"{d['sha256'][:10]}</li>" for d in state["inventory"])
    queue = ""
    for cand in state["queue"]:
        queue += (f"<li>{html.escape(str(cand['metric']))} "
                  f"{html.escape(str(cand.get('period')))} = {cand['value']:,.2f} "
                  f"({html.escape(cand['source_file'])} "
                  f"{html.escape(str(cand['source_ref']))}) "
                  f"[{cand['reviewer_status']}] "
                  f"<button onclick=\"decide('{cand['candidate_id']}','approve')\">Approve</button>"
                  f"<button onclick=\"decide('{cand['candidate_id']}','reject')\">Reject</button></li>")
    return f"""<!doctype html><title>{html.escape(case.name)}</title>
<h1>{html.escape(case.name)}</h1><p><a href='/'>All cases</a></p>
<h2>Import documents</h2><input type=file id=files multiple
accept='.pdf,.docx,.xlsx,.csv,.json'><button onclick=upload()>Import</button>
<h2>Documents</h2><ul>{docs or '<li>None yet</li>'}</ul>
<h2>Review queue</h2><label>Reviewer <input id=reviewer></label>
<ul>{queue or '<li>No extracted figures</li>'}</ul>
<h2>Blockers</h2><ul>{''.join(f'<li>{html.escape(b)}</li>' for b in blocks) or '<li>None</li>'}</ul>
<p>Edit <code>inputs/model.json</code> and <code>inputs/valuation.json</code>
in the case folder, approve judgement inputs, then:</p>
<button onclick="fetch('/case/{case.meta['codename']}/run',{{method:'POST'}}).then(()=>location.reload())">Run model / valuation / maps / report</button>
<script>
async function upload(){{for(const f of document.getElementById('files').files){{
 const buf=new Uint8Array(await f.arrayBuffer());let bin='';
 buf.forEach(b=>bin+=String.fromCharCode(b));
 await fetch('/case/{case.meta['codename']}/upload',{{method:'POST',
 headers:{{'Content-Type':'application/json'}},
 body:JSON.stringify({{name:f.name,data:btoa(bin)}})}});}}location.reload();}}
async function decide(id,action){{await fetch('/case/{case.meta['codename']}/decide',
 {{method:'POST',headers:{{'Content-Type':'application/json'}},
 body:JSON.stringify({{candidate_id:id,action,
 reviewer:document.getElementById('reviewer').value}})}});location.reload();}}
</script>"""


def serve(base: Path, port: int = 8765):
    base = Path(base); base.mkdir(parents=True, exist_ok=True)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, body, code=200, kind="text/html"):
            data = body.encode() if isinstance(body, str) else body
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers(); self.wfile.write(data)

        def do_GET(self):
            path = urlparse(self.path).path
            if path == "/":
                return self._send(dashboard_html(base))
            match = re.fullmatch(r"/case/([a-z0-9-]+)", path)
            if match:
                try:
                    return self._send(case_html(Case(base / match.group(1))))
                except Exception as exc:
                    return self._send(str(exc), 404, "text/plain")
            return self._send("Not found", 404, "text/plain")

        def do_POST(self):
            path = urlparse(self.path).path
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length)
            if path == "/create":
                form = parse_qs(raw.decode())
                case = create_case(base, form["name"][0],
                                   (form.get("currency") or [""])[0])
                self.send_response(303)
                self.send_header("Location", f"/case/{case.meta['codename']}")
                self.end_headers(); return
            match = re.fullmatch(r"/case/([a-z0-9-]+)/(upload|decide|run)", path)
            if not match:
                return self._send("Not found", 404, "text/plain")
            case = Case(base / match.group(1)); action = match.group(2)
            if action == "run":
                return self._send(json.dumps(run_case(case)), kind="application/json")
            payload = json.loads(raw or b"{}")
            if action == "upload":
                name = Path(payload["name"]).name
                temp = case.path("work", name)
                temp.write_bytes(base64.b64decode(payload["data"]))
                result = import_documents(case, [temp]); temp.unlink()
                return self._send(json.dumps(result, default=str),
                                  kind="application/json")
            result = decide(case, payload["candidate_id"], payload["action"],
                            payload.get("reviewer", ""))
            return self._send(json.dumps({"pending": result["pending"]}),
                              kind="application/json")

    print(f"Investor Fit Desktop: http://127.0.0.1:{port}  cases in {base}")
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", default="cases",
                        help="Local cases folder (gitignored)")
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("create"); create.add_argument("name")
    create.add_argument("--currency", default="")
    sub.add_parser("list")
    imp = sub.add_parser("import"); imp.add_argument("case")
    imp.add_argument("files", nargs="+")
    status = sub.add_parser("status"); status.add_argument("case")
    review = sub.add_parser("review"); review.add_argument("case")
    review.add_argument("candidate_id")
    review.add_argument("action", choices=["approve", "correct", "reject"])
    review.add_argument("--reviewer", required=True)
    review.add_argument("--value", type=float); review.add_argument("--period")
    run = sub.add_parser("run"); run.add_argument("case")
    server = sub.add_parser("serve"); server.add_argument("--port", type=int, default=8765)
    args = parser.parse_args(argv)
    base = Path(args.cases)
    if args.command == "serve":
        serve(base, args.port); return 0
    if args.command == "create":
        case = create_case(base, args.name, args.currency)
        print(f"Case ready: {case.root}"); return 0
    if args.command == "list":
        print("\n".join(c.name for c in list_cases(base)) or "No cases")
        return 0
    case = Case(base / slugify(args.case))
    if args.command == "import":
        print(json.dumps(import_documents(case, args.files), indent=2, default=str))
    elif args.command == "status":
        state = refresh(case)
        print(json.dumps({"case": case.name,
                          "documents": len(state["inventory"]),
                          "pending": state["pending"],
                          "approved_facts": state["approved_facts"],
                          "blockers": blockers(case, state)}, indent=2))
    elif args.command == "review":
        state = decide(case, args.candidate_id, args.action, args.reviewer,
                       value=args.value, period=args.period)
        print(f"Pending: {state['pending']}")
    elif args.command == "run":
        print(json.dumps(run_case(case), indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
