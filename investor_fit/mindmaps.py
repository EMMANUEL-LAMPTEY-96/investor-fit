"""Desktop mind maps for financial modelling, valuation and analysis.

The desktop workbench deliberately does not perform investor matching.
These maps turn existing evidence, model and valuation outputs into a
thinking surface: every material node carries the evidence or model
reference available for it, while brainstorm nodes are labelled as
questions or hypotheses rather than facts.
"""
from __future__ import annotations

import html
import json
import re
from pathlib import Path
from typing import Any, Iterable


def _node(node_id: str, label: str, detail: str = "",
          refs: Iterable[str] = (), children: Iterable[dict] = (),
          kind: str = "fact") -> dict[str, Any]:
    return {"id": node_id, "label": str(label), "detail": str(detail),
            "refs": [str(r) for r in refs if r], "kind": kind,
            "children": list(children)}


def _money(value: Any, currency: str = "USD") -> str:
    try:
        return f"{currency} {float(value):,.0f}"
    except (TypeError, ValueError):
        return str(value)


def _pct(value: Any) -> str:
    try:
        return f"{float(value):.1%}"
    except (TypeError, ValueError):
        return str(value)


def _evidence_ref(entry: dict) -> str:
    bits = [entry.get("document_name") or entry.get("document_id"),
            entry.get("source_file"), entry.get("source_ref"),
            entry.get("reviewer_status")]
    return "evidence: " + " | ".join(str(b) for b in bits if b)


def _flag_nodes(flags: Iterable[dict], prefix: str) -> list[dict]:
    nodes = []
    for i, flag in enumerate(flags or []):
        refs = [f"flag: {flag.get('category', prefix)}"]
        if flag.get("where"):
            refs.append(f"where: {flag['where']}")
        detail = " ".join(str(flag.get(k, "")) for k in ("detail", "ask")).strip()
        nodes.append(_node(f"{prefix}-flag-{i}",
                           f"{flag.get('severity', 'flag')}: {flag.get('issue', 'Issue')}",
                           detail, refs, kind="issue"))
    return nodes


def build_mind_maps(*, company: str, currency: str = "USD",
                    evidence: dict | None = None, extraction: dict | None = None,
                    model_input: dict | None = None, model: dict | None = None,
                    valuation: dict | None = None) -> dict[str, Any]:
    """Build five deterministic maps from existing workbench outputs."""
    evidence, extraction = evidence or {}, extraction or {}
    model_input, model, valuation = model_input or {}, model or {}, valuation or {}
    register = evidence.get("evidence_register") or []
    history = (model.get("historical") or [{}])[-1]
    normalised = history.get("normalised") or {}
    forecast = model.get("forecast") or []
    first_forecast = forecast[0] if forecast else {}
    drivers = (model_input.get("forecast") or [{}])[0]

    def reg(metric: str) -> list[str]:
        return [_evidence_ref(e) for e in register if e.get("metric") == metric]

    company_map = _node("company", company, "Company economics and evidence base", children=[
        _node("company-revenue", "Revenue engine",
              f"Normalised revenue {_money(normalised.get('revenue'), currency)}; "
              f"gross profit {_money(normalised.get('gross_profit'), currency)}",
              reg("revenue") + reg("gross_profit") + ["model: historical.normalised"]),
        _node("company-costs", "Cost base",
              f"COGS {_money(normalised.get('cogs'), currency)}; normalised opex "
              f"{_money(normalised.get('opex'), currency)}; EBITDA "
              f"{_money(normalised.get('ebitda'), currency)}",
              reg("cogs") + ["model: historical.normalised"]),
        _node("company-assets", "Assets and cash",
              f"Cash {_money((first_forecast.get('balance_sheet') or {}).get('cash'), currency)} "
              "in first forecast year",
              reg("cash") + reg("total_assets") + ["model: forecast[0].balance_sheet"]),
        _node("company-funding-structure", "Capital structure",
              f"Debt {_money((first_forecast.get('balance_sheet') or {}).get('debt'), currency)}; "
              f"equity {_money(next((e.get('value') for e in register if e.get('metric') == 'equity'), None), currency)}",
              reg("equity") + reg("total_liabilities") + ["model: forecast[0].balance_sheet"]),
        _node("company-evidence", "Evidence coverage",
              f"{(evidence.get('completeness') or {}).get('required_present', '?')}/"
              f"{(evidence.get('completeness') or {}).get('required_total', '?')} required document types; "
              f"{len(register)} register entries",
              ["evidence: completeness", "evidence: evidence_register"]),
    ])

    driver_children = []
    for key in ("units", "price", "cogs_pct_revenue", "opex_fixed",
                "opex_variable_pct_revenue", "capex", "receivable_days",
                "inventory_days", "payable_days", "debt_repayment", "interest_rate"):
        if key in drivers:
            value = _pct(drivers[key]) if "pct" in key or key == "interest_rate" else drivers[key]
            driver_children.append(_node(f"driver-{key}", key.replace("_", " "),
                                         str(value), [f"model input: forecast[0].{key}"],
                                         kind="assumption"))
    check_children = []
    for year in forecast:
        checks = year.get("checks") or {}
        check_children.append(_node(
            f"checks-{year.get('period')}", str(year.get("period")),
            "; ".join(f"{k}: {v}" for k, v in checks.items()),
            [f"model: forecast[{year.get('period')}].checks"], kind="check"))
    model_map = _node("model", "Financial model", "Drivers, statements and checks", children=[
        _node("model-drivers", "Operating drivers", "Reviewer supplied forecast inputs",
              ["model input: forecast"], driver_children, "assumption"),
        _node("model-history", "Normalised history",
              f"EBITDA {_money(normalised.get('ebitda'), currency)} after approved adjustments",
              ["model: historical.normalised", "model: historical.adjustments_applied"]),
        _node("model-statements", "Three statements",
              f"{len(forecast)} forecast years: income statement, balance sheet, cash flow",
              ["model: forecast"]),
        _node("model-checks", "Integrity checks", "Balance, cash and equity rollforward",
              ["model: forecast[].checks"], check_children, "check"),
    ])

    method_children = []
    for row in valuation.get("football_field") or []:
        method_children.append(_node(
            f"valuation-{row.get('method')}", str(row.get("method", "method")).replace("_", " "),
            f"Low {_money(row.get('low'), currency)} | base {_money(row.get('base'), currency)} | "
            f"high {_money(row.get('high'), currency)}",
            [f"valuation: football_field.{row.get('method')}"]))
    scenario_children = [_node(f"scenario-{s.get('name')}", str(s.get("name")),
                               _money(s.get("equity_value"), currency),
                               [f"valuation: scenarios.{s.get('name')}"])
                         for s in valuation.get("scenarios") or []]
    dcf = valuation.get("dcf") or {}
    valuation_map = _node("valuation", "Valuation", "Reviewed range, not a certified valuation", children=[
        _node("valuation-methods", "Methods", "Football field", ["valuation: football_field"], method_children),
        _node("valuation-weighted", "Weighted equity value",
              f"{_money(valuation.get('weighted_equity_value'), currency)}; "
              f"{_money(valuation.get('weighted_value_per_share'), currency)} per share",
              ["valuation: weighted_equity_value", "valuation: weights"]),
        _node("valuation-dcf", "DCF mechanics",
              f"WACC {_pct(dcf.get('wacc'))}; terminal growth {_pct(dcf.get('terminal_growth'))}; "
              f"terminal value share {_pct(dcf.get('tv_share_of_ev'))}",
              ["valuation: dcf", "valuation: valuation_config"]),
        _node("valuation-scenarios", "Scenarios", "Reviewer approved cases",
              ["valuation: scenarios"], scenario_children),
        _node("valuation-reverse", "Reverse DCF",
              f"Implied FCF scale {(valuation.get('reverse') or {}).get('implied_fcf_scale')}",
              ["valuation: reverse"]),
    ])

    issue_children = []
    for label, flags in (("Extraction", extraction.get("flags")),
                         ("Evidence", evidence.get("flags")),
                         ("Model", model.get("flags")),
                         ("Valuation", valuation.get("flags"))):
        nodes = _flag_nodes(flags or [], label.lower())
        issue_children.append(_node(f"issues-{label.lower()}", label,
                                    f"{len(nodes)} open flags", [f"{label.lower()}: flags"],
                                    nodes, "issue"))
    missing = (evidence.get("completeness") or {}).get("missing_types") or []
    issue_children.append(_node("issues-missing", "Missing evidence",
                                ", ".join(missing) or "None recorded",
                                ["evidence: completeness.missing_types"], kind="issue"))
    issue_map = _node("issues", "Issues and gaps", "Resolve before relying on outputs",
                      children=issue_children)

    brainstorm_map = _node("brainstorm", "Brainstorm", "Questions and hypotheses, not facts", children=[
        _node("brainstorm-growth", "What really drives growth?",
              "Test units, price, mix and capacity separately.",
              ["model input: forecast[].units", "model input: forecast[].price"], kind="question"),
        _node("brainstorm-margin", "Where can margin break?",
              "Challenge COGS, fixed opex and working capital days.",
              ["valuation: driver_sensitivity"], kind="question"),
        _node("brainstorm-cash", "When does cash get tight?",
              "Look for the lowest cash point, not only year end cash.",
              ["model: forecast[].cash_flow"], kind="question"),
        _node("brainstorm-value", "What moves value most?",
              "Compare WACC, terminal growth, price, units and opex sensitivity.",
              ["valuation: sensitivity", "valuation: driver_sensitivity"], kind="question"),
        _node("brainstorm-evidence", "What evidence would change the answer?",
              "Prioritise missing documents and unresolved flags by decision impact.",
              ["evidence: completeness", "evidence: flags"], kind="question"),
        _node("brainstorm-decisions", "Decisions for reviewer",
              "Approve, reject or replace each judgement input explicitly.",
              ["valuation: valuation_config", "model: historical.adjustments_applied"], kind="decision"),
    ])

    maps = {"company": company_map, "model": model_map, "valuation": valuation_map,
            "brainstorm": brainstorm_map, "issues": issue_map}
    return {"company": company, "currency": currency,
            "scope": "desktop financial modelling, valuation, analysis and brainstorming",
            "investor_matching": False, "maps": maps}


def _walk(node: dict, depth: int = 0):
    yield node, depth
    for child in node.get("children") or []:
        yield from _walk(child, depth + 1)


def node_count(maps: dict) -> int:
    return sum(1 for root in (maps.get("maps") or {}).values() for _ in _walk(root))


def _mermaid_label(text: str) -> str:
    text = re.sub(r"[^A-Za-z0-9 ,.:%/-]", " ", str(text))
    return re.sub(r"\s+", " ", text).strip()[:110] or "Node"


def render_markdown(maps: dict) -> str:
    lines = [f"# Desktop mind maps: {maps.get('company', 'Company')}", "",
             "Scope: financial modelling, valuation, analysis and brainstorming. "
             "No investor matching is performed in the desktop workflow.", ""]
    for name, root in (maps.get("maps") or {}).items():
        lines += [f"## {name.title()} map", "", "```mermaid", "mindmap",
                  f"  root(({_mermaid_label(root['label'])}))"]
        for node, depth in _walk(root):
            if depth:
                lines.append("  " * (depth + 1) + _mermaid_label(node["label"]))
        lines += ["```", "", "### Nodes and references", ""]
        for node, depth in _walk(root):
            refs = "; ".join(node.get("refs") or [])
            detail = f" — {node['detail']}" if node.get("detail") else ""
            ref_text = f" [{refs}]" if refs else ""
            lines.append(f"{'  ' * depth}- **{node['label']}**{detail}{ref_text}")
        lines.append("")
    return "\n".join(lines)


def _static_node(node: dict) -> str:
    label = (f'<span class="kind">{html.escape(node.get("kind", "fact"))}</span> '
             f'{html.escape(node.get("label", ""))}')
    detail = f'<div class="detail">{html.escape(node.get("detail", ""))}</div>'
    children = "".join(_static_node(c) for c in node.get("children") or [])
    if children:
        return f"<details open><summary>{label}</summary>{detail}{children}</details>"
    return f'<div class="node">{label}{detail}</div>'


def render_html(maps: dict) -> str:
    first = next(iter((maps.get("maps") or {}).values()), {"label": "Mind map", "children": []})
    static_tree = _static_node(first)
    payload = json.dumps(maps, ensure_ascii=False).replace("</", "<\\/")
    title = html.escape(f"Desktop mind maps: {maps.get('company', 'Company')}")
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
:root{{--ink:#17202a;--muted:#5b6b7a;--line:#d8e0e7;--accent:#0f766e;--soft:#eef6f5}}
*{{box-sizing:border-box}}body{{margin:0;font:16px/1.5 system-ui,sans-serif;color:var(--ink);background:#f7f9fa}}
header,main{{max-width:1180px;margin:auto;padding:28px}}h1{{margin:0 0 8px}}.sub{{color:var(--muted)}}
nav,.controls{{display:flex;gap:8px;flex-wrap:wrap;margin:20px 0;align-items:center}}button,input{{font:inherit;line-height:1.2;min-height:40px;padding:9px 13px;border:1px solid var(--line);border-radius:999px;background:white}}
button[aria-selected=true]{{background:var(--accent);color:white;border-color:var(--accent)}}
.grid{{display:grid;grid-template-columns:minmax(0,1.5fr) minmax(280px,1fr);gap:20px}}
.panel{{background:white;border:1px solid var(--line);border-radius:18px;padding:22px}}
details{{margin:8px 0 8px 18px}}summary{{cursor:pointer;font-weight:650;padding:5px}}
.node{{margin-left:18px;padding:5px}}.node button{{border:0;padding:2px 6px;text-align:left}}
.kind{{font-size:.75rem;text-transform:uppercase;letter-spacing:.06em;color:var(--accent)}}
.detail{{color:var(--muted)}}.refs{{background:var(--soft);border-radius:12px;padding:12px;overflow-wrap:anywhere}}
@media(max-width:760px){{.grid{{grid-template-columns:1fr}}header,main{{padding:18px}}}}
</style></head><body>
<header><p class="kind">Desktop workbench</p><h1>{title}</h1>
<p class="sub">Financial modelling, valuation, analysis and brainstorming. No investor matching.</p>
<nav id="tabs" aria-label="Mind maps"></nav>
<div class="controls"><input id="search" type="search" placeholder="Search nodes" aria-label="Search nodes">
<button id="expand">Expand all</button><button id="collapse">Collapse</button></div></header>
<main class="grid"><section class="panel" id="tree" aria-live="polite">{static_tree}</section>
<aside class="panel" id="inspector"><h2>Node detail</h2><p>Select a node to see its detail and references.</p></aside></main>
<script>
const DATA={payload};let active='company';
const tabs=document.querySelector('#tabs'),tree=document.querySelector('#tree'),inspector=document.querySelector('#inspector');
function esc(s){{return String(s??'').replace(/[&<>"']/g,c=>({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c]))}}
function inspect(n){{inspector.innerHTML=`<p class="kind">${{esc(n.kind)}}</p><h2>${{esc(n.label)}}</h2><p>${{esc(n.detail)}}</p><h3>References</h3><div class="refs">${{(n.refs||[]).map(r=>`<div>${{esc(r)}}</div>`).join('')||'No reference available'}}</div>`}}
function renderNode(n,q){{const hay=(n.label+' '+n.detail+' '+(n.refs||[]).join(' ')).toLowerCase();const kids=(n.children||[]).map(c=>renderNode(c,q)).filter(Boolean);
 if(q&&!hay.includes(q)&&!kids.length)return '';
 const label=`<button type="button" data-id="${{esc(n.id)}}"><span class="kind">${{esc(n.kind)}}</span> ${{esc(n.label)}}</button>`;
 if(!kids.length)return `<div class="node">${{label}}<div class="detail">${{esc(n.detail)}}</div></div>`;
 return `<details open><summary>${{label}}</summary><div class="detail">${{esc(n.detail)}}</div>${{kids.join('')}}</details>`}}
function find(n,id){{if(n.id===id)return n;for(const c of n.children||[]){{const f=find(c,id);if(f)return f}}}}
function render(){{const q=document.querySelector('#search').value.trim().toLowerCase();tree.innerHTML=renderNode(DATA.maps[active],q)||'<p>No matching nodes.</p>';
 tree.querySelectorAll('[data-id]').forEach(b=>b.onclick=e=>{{e.preventDefault();inspect(find(DATA.maps[active],b.dataset.id))}})}}
Object.keys(DATA.maps).forEach(name=>{{const b=document.createElement('button');b.textContent=name[0].toUpperCase()+name.slice(1);b.setAttribute('aria-selected',name===active);
 b.onclick=()=>{{active=name;tabs.querySelectorAll('button').forEach(x=>x.setAttribute('aria-selected',x===b));render();inspect(DATA.maps[active])}};tabs.append(b)}});
document.querySelector('#search').oninput=render;
document.querySelector('#expand').onclick=()=>tree.querySelectorAll('details').forEach(d=>d.open=true);
document.querySelector('#collapse').onclick=()=>tree.querySelectorAll('details').forEach(d=>d.open=false);
render();inspect(DATA.maps[active]);
</script></body></html>
"""


def write_mind_maps(maps: dict, out_dir: str | Path) -> dict[str, str]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    files = {"html": out / "mind-maps.html", "markdown": out / "mind-maps.md",
             "json": out / "mind-maps.json"}
    files["html"].write_text(render_html(maps), encoding="utf-8")
    files["markdown"].write_text(render_markdown(maps), encoding="utf-8")
    files["json"].write_text(json.dumps(maps, indent=2, ensure_ascii=False) + "\n",
                             encoding="utf-8")
    return {k: str(v) for k, v in files.items()}
