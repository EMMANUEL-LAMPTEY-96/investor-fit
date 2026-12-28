"""Phase 3 local valuation workbench: valuation, sensitivity, outputs.

Deterministic and local-first. WACC, terminal growth, discount timing,
bridge items, comps and method weights must be reviewer-approved; nothing
is chosen autonomously. Unapproved items are flagged (comps/NAV lines are
excluded; WACC/growth/weights are used but flagged high so the reviewer
sees the effect, and the verdict blocks sign-off).

DCF: FCFF = EBIT*(1-tax_rate) + depreciation - capex - change in working
capital (receivables + inventory - payables), from the Phase 2 model.
Terminal value by Gordon growth. Mid-year convention discounts year t at
t-0.5 and terminal value at n-0.5; end-year at t and n.
"""
from __future__ import annotations
import argparse, copy, json, statistics
from pathlib import Path
from .model import run_model

def _f(v, default=0.0):
    try: return float(v)
    except (TypeError, ValueError): return default

def _flag(sev, cat, issue, where, detail, ask):
    return {"severity":sev,"category":cat,"issue":issue,"where":where,"detail":detail,"question_for_user":ask}

def _entry(cfg, key, flags, label, required=True):
    """Reviewer-approved scalar: {value, approved, rationale, evidence} or plain number."""
    raw = (cfg or {}).get(key)
    if raw is None:
        if required:
            flags.append(_flag("high","valuation",f"Missing {label}","Valuation",
                "Not supplied; no autonomous default is chosen.","Supply it with reviewer approval."))
        return None
    if isinstance(raw, dict):
        if not raw.get("approved"):
            flags.append(_flag("high","valuation",f"Unapproved {label}","Valuation",
                "Used so the reviewer sees the effect, but not approved.",
                "Approve with rationale and evidence, or change it."))
        elif not raw.get("rationale") and not raw.get("evidence"):
            flags.append(_flag("medium","valuation",f"{label} lacks rationale/evidence","Valuation",
                "Approved but undocumented.","Add rationale/evidence."))
        return _f(raw.get("value")) if raw.get("value") is not None else None
    flags.append(_flag("high","valuation",f"Unapproved {label}","Valuation",
        "Plain number with no approval record.","Record approval, rationale and evidence."))
    return _f(raw)

def free_cash_flows(data, model, flags):
    cfg = data.get("valuation") or {}
    explicit = cfg.get("free_cash_flows")
    if explicit:
        if not cfg.get("free_cash_flows_approved") or not cfg.get("free_cash_flows_evidence"):
            flags.append(_flag("high","valuation","Explicit FCF override unapproved/unevidenced","Valuation",
                "Model-derived FCF bypassed.","Approve with evidence or remove the override."))
        return [_f(x) for x in explicit]
    asm = {a.get("name"): _f(a.get("value")) for a in data.get("assumptions") or [] if isinstance(a, dict)}
    opening = data.get("opening") or {}
    prev_wc = _f(opening.get("receivables")) + _f(opening.get("inventory")) - _f(opening.get("payables"))
    fcfs = []
    for i, year in enumerate(model["forecast"]):
        spec = (data.get("forecast") or [{}])[i] if i < len(data.get("forecast") or []) else {}
        tax_rate = _f(spec.get("tax_rate", asm.get("tax_rate", 0.0)))
        if "tax_rate" not in spec and "tax_rate" not in asm:
            flags.append(_flag("high","valuation","No tax rate for FCF tax shield",year["period"],
                "EBIT taxed at 0% in FCFF.","Approve a tax rate assumption."))
        bs, inc = year["balance_sheet"], year["income_statement"]
        wc = bs["receivables"] + bs["inventory"] - bs["payables"]
        fcfs.append(inc["ebit"] * (1 - tax_rate) + inc["depreciation"]
                    - year["cash_flow"]["capex"] - (wc - prev_wc))
        prev_wc = wc
    return fcfs

def dcf_value(fcfs, wacc, growth, mid_year=False):
    """Returns dict or None if invalid. Pure maths, no approval logic."""
    if wacc is None or growth is None or wacc <= growth or wacc <= 0 or not fcfs:
        return None
    shift = 0.5 if mid_year else 0.0
    pv = [f / (1 + wacc) ** (t + 1 - shift) for t, f in enumerate(fcfs)]
    tv = fcfs[-1] * (1 + growth) / (wacc - growth)
    pv_tv = tv / (1 + wacc) ** (len(fcfs) - shift)
    return {"pv_fcf": pv, "terminal_value": tv, "pv_terminal_value": pv_tv,
            "enterprise_value": sum(pv) + pv_tv}

def _bridge(cfg, data, flags):
    raw = cfg.get("bridge") or {}
    opening = data.get("opening") or {}
    items = {}
    for key, sign, default in (("cash",1,opening.get("cash")),("debt",-1,opening.get("debt")),
                               ("minorities",-1,None),("associates",1,None),
                               ("pension_deficit",-1,None),("other",1,None)):
        if key in raw:
            value = _entry(raw, key, flags, f"bridge {key}", required=False)
        elif default is not None:
            value = _f(default)
            flags.append(_flag("medium","valuation",f"Bridge {key} taken from opening balance sheet",
                "Valuation","Not explicitly approved as a valuation-date bridge item.",
                "Confirm valuation-date cash/debt explicitly."))
        else:
            value = 0.0
        items[key] = {"value": value or 0.0, "sign": sign}
    items["net_adjustment"] = sum(v["sign"] * v["value"] for v in items.values() if isinstance(v, dict))
    return items

def _nav(cfg, flags):
    nav = cfg.get("net_assets") or {}
    if not nav:
        return None
    total, lines = 0.0, []
    for kind, sign in (("assets",1),("liabilities",-1)):
        for line in nav.get(kind) or []:
            if not line.get("approved") or not line.get("evidence"):
                flags.append(_flag("high","valuation",f"Unapproved/unevidenced NAV line: {line.get('name')}",
                    "Net assets","Excluded from net asset value.","Approve with evidence or remove."))
                continue
            total += sign * _f(line.get("value"))
            lines.append({"name":line.get("name"),"kind":kind,"value":_f(line.get("value"))})
    return {"equity_value": total, "lines": lines} if lines else None

def _multiples(cfg, model, bridge_adj, flags):
    comps = cfg.get("comps") or []
    if not comps:
        return None
    hist = model["historical"][-1]["normalised"] if model["historical"] else {}
    derived = {"ebitda": hist.get("ebitda"), "revenue": hist.get("revenue"), "ebit": hist.get("ebit")}
    used, evs = [], []
    for comp in comps:
        name = comp.get("name") or "unnamed comp"
        if not comp.get("approved") or not comp.get("source") or not comp.get("date"):
            flags.append(_flag("high","valuation",f"Comp excluded: {name}","Multiples",
                "Comps need reviewer approval, source and date; none are invented.",
                "Approve and source it, or remove it."))
            continue
        metric_value = comp.get("metric_value", derived.get(comp.get("metric")))
        if metric_value is None or comp.get("multiple") is None:
            flags.append(_flag("high","valuation",f"Comp unusable: {name}","Multiples",
                "Missing metric value or multiple.","Supply both explicitly."))
            continue
        ev = _f(metric_value) * _f(comp.get("multiple"))
        evs.append(ev)
        used.append({**comp, "enterprise_value": ev})
    if not evs:
        return None
    ev = statistics.median(evs)
    return {"enterprise_value": ev, "equity_value": ev + bridge_adj, "comps_used": used,
            "basis": "median of reviewer-approved, sourced comps"}

def _sensitivity(fcfs, wacc, growth, mid_year, bridge_adj, cfg):
    steps = cfg.get("sensitivity_steps") or {}
    w_steps = steps.get("wacc") or [-0.02,-0.01,0.0,0.01,0.02]
    g_steps = steps.get("growth") or [-0.01,-0.005,0.0,0.005,0.01]
    table = []
    for dw in w_steps:
        row = []
        for dg in g_steps:
            r = dcf_value(fcfs, wacc + dw, growth + dg, mid_year)
            row.append(round(r["enterprise_value"] + bridge_adj, 2) if r else None)
        table.append(row)
    return {"wacc_values":[round(wacc+d,6) for d in w_steps],
            "growth_values":[round(growth+d,6) for d in g_steps],
            "equity_values":table}

def _driver_sensitivity(data, cfg, wacc, growth, mid_year, bridge_adj, flags):
    """One-way shocks rerun the Phase 2 model: price/units/opex_fixed multipliers."""
    out = {}
    for driver in ("price","units","opex_fixed"):
        row = []
        for shock in (-0.10,-0.05,0.0,0.05,0.10):
            clone = copy.deepcopy(data)
            clone.get("valuation",{}).pop("free_cash_flows",None)
            touched = False
            for year in clone.get("forecast") or []:
                if driver in year:
                    year[driver] = _f(year[driver]) * (1 + shock); touched = True
            if not touched:
                row = None; break
            quiet = []
            fcfs = free_cash_flows(clone, run_model(clone), quiet)
            r = dcf_value(fcfs, wacc, growth, mid_year)
            row.append(round(r["enterprise_value"] + bridge_adj, 2) if r else None)
        if row:
            out[driver] = {"shocks":[-0.10,-0.05,0.0,0.05,0.10],"equity_values":row}
    return out

def _scenarios(data, cfg, wacc, growth, mid_year, bridge_adj, flags):
    out = []
    for sc in cfg.get("scenarios") or []:
        name = sc.get("name") or "unnamed scenario"
        if not sc.get("approved"):
            flags.append(_flag("high","valuation",f"Unapproved scenario: {name}","Scenarios",
                "Shown but not reviewer-approved.","Approve the scenario drivers."))
        clone = copy.deepcopy(data)
        clone.get("valuation",{}).pop("free_cash_flows",None)
        for year in clone.get("forecast") or []:
            for key, mult in (sc.get("multipliers") or {}).items():
                if key in year:
                    year[key] = _f(year[key]) * _f(mult)
            for key, add in (sc.get("additions") or {}).items():
                year[key] = _f(year.get(key)) + _f(add)
        quiet = []
        model = run_model(clone)
        fcfs = free_cash_flows(clone, model, quiet)
        r = dcf_value(fcfs, wacc, growth, mid_year)
        out.append({"name":name,"free_cash_flows":fcfs,
                    "equity_value":(r["enterprise_value"]+bridge_adj) if r else None,
                    "model_flags":[f["issue"] for f in model["flags"] if f["severity"] in ("critical","high")]})
    return out

def _reverse(fcfs, wacc, growth, mid_year, bridge_adj, cfg, flags):
    target = cfg.get("reverse_target_equity_value")
    if target is None:
        return None
    target_ev = _f(target) - bridge_adj
    def ev_at(g=None, scale=1.0):
        r = dcf_value([f*scale for f in fcfs], wacc, growth if g is None else g, mid_year)
        return r["enterprise_value"] if r else None
    result = {"target_equity_value":_f(target),"target_enterprise_value":target_ev}
    # Implied terminal growth by bisection on (-0.5, wacc).
    lo, hi = -0.5, wacc - 1e-9
    flo, fhi = ev_at(lo), ev_at(hi)
    if flo is None or fhi is None or not (min(flo,fhi) <= target_ev <= max(flo,fhi)):
        result["implied_terminal_growth"] = None
        flags.append(_flag("high","reverse","Reverse DCF growth does not converge","Reverse valuation",
            "Target value is outside the growth bracket; no implied growth is invented.",
            "Check target, WACC and FCF."))
    else:
        for _ in range(200):
            mid = (lo+hi)/2
            if ev_at(mid) < target_ev: lo = mid
            else: hi = mid
        result["implied_terminal_growth"] = (lo+hi)/2
    # Implied FCF scale (margin proxy): EV is linear in FCF scale.
    base_ev = ev_at()
    if base_ev and base_ev > 0:
        result["implied_fcf_scale"] = target_ev / base_ev
    else:
        result["implied_fcf_scale"] = None
        flags.append(_flag("high","reverse","Reverse DCF margin does not converge","Reverse valuation",
            "Base enterprise value is not positive.","Check FCF sign and WACC."))
    return result

def run_valuation(data):
    flags = []
    model = run_model(data)
    flags += model["flags"]
    cfg = data.get("valuation") or {}
    if not cfg:
        flags.append(_flag("critical","valuation","No valuation config","Valuation",
            "WACC, growth, timing, bridge and weights must be supplied and approved.",
            "Add a valuation section; nothing is assumed autonomously."))
    wacc = _entry(cfg,"wacc",flags,"WACC")
    growth = _entry(cfg,"terminal_growth",flags,"terminal growth")
    timing = cfg.get("discount_timing") or {}
    if isinstance(timing, dict):
        mid_year = timing.get("value") == "mid_year"
        if timing.get("value") not in ("mid_year","end_year") or not timing.get("approved"):
            flags.append(_flag("high","valuation","Discount timing unapproved/unspecified","Valuation",
                "End-year discounting used until reviewer approves mid_year or end_year.",
                "Approve the discount timing convention."))
            mid_year = timing.get("value") == "mid_year" and bool(timing.get("approved"))
    else:
        mid_year = timing == "mid_year"
        flags.append(_flag("high","valuation","Discount timing unapproved","Valuation",
            "No approval record for the convention.","Approve mid_year or end_year."))
    fcfs = free_cash_flows(data, model, flags)
    for i, f in enumerate(fcfs):
        if f < 0:
            flags.append(_flag("medium","valuation",f"Negative free cash flow in forecast year {i+1}",
                "DCF",f"FCF {f:,.2f}.","Confirm funding and forecast realism."))
    bridge = _bridge(cfg, data, flags)
    bridge_adj = bridge["net_adjustment"]
    dcf = None
    if wacc is not None and growth is not None and wacc <= growth:
        flags.append(_flag("critical","valuation","WACC <= terminal growth","DCF",
            f"WACC {wacc:.4%} vs growth {growth:.4%}; Gordon terminal value is invalid, DCF not computed.",
            "Reviewer must approve a WACC above terminal growth."))
    elif wacc is not None and wacc <= 0:
        flags.append(_flag("critical","valuation","WACC <= 0","DCF","Discounting is invalid.",
            "Approve a positive WACC."))
    else:
        r = dcf_value(fcfs, wacc, growth, mid_year)
        if r:
            tv_share = r["pv_terminal_value"]/r["enterprise_value"] if r["enterprise_value"] else None
            if tv_share is not None and tv_share > 0.75:
                flags.append(_flag("high","valuation","Terminal value dominates enterprise value","DCF",
                    f"PV of terminal value is {tv_share:.1%} of EV.",
                    "Extend forecast, cross-check exit multiple, or justify."))
            dcf = {**r,"free_cash_flows":fcfs,"wacc":wacc,"terminal_growth":growth,
                   "mid_year":mid_year,"tv_share_of_ev":tv_share,
                   "equity_value":r["enterprise_value"]+bridge_adj}
    nav = _nav(cfg, flags)
    multiples = _multiples(cfg, model, bridge_adj, flags)
    methods = {}
    if dcf: methods["dcf"] = dcf["equity_value"]
    if nav: methods["net_asset"] = nav["equity_value"]
    if multiples: methods["multiples"] = multiples["equity_value"]
    range_pct = _entry(cfg,"range_pct",flags,"football-field range %",required=False)
    football = [{"method":k,"low":v*(1-range_pct) if range_pct else v,"base":v,
                 "high":v*(1+range_pct) if range_pct else v} for k,v in methods.items()]
    if methods and not range_pct:
        flags.append(_flag("medium","valuation","No approved range %","Football field",
            "Low/high equal base; no range is invented.","Approve a range % or method-specific ranges."))
    weights_raw = cfg.get("weights") or {}
    weights, weighted = {}, None
    for method in methods:
        if method in weights_raw:
            weights[method] = _entry(weights_raw,method,flags,f"{method} weight",required=False) or 0.0
    if weights:
        total_w = sum(weights.values())
        if abs(total_w-1.0) > 1e-9:
            flags.append(_flag("high","valuation","Method weights do not sum to 1","Valuation",
                f"Weights sum to {total_w:.4f}; weighted value not computed.",
                "Reviewer must approve weights summing to 1."))
        elif set(weights) != set(methods):
            flags.append(_flag("high","valuation","Weights do not cover all methods","Valuation",
                "Weighted value not computed.","Weight every method or exclude it explicitly."))
        else:
            weighted = sum(methods[m]*weights[m] for m in methods)
    shares = _f(cfg.get("shares_outstanding")) or None
    sensitivity = _sensitivity(fcfs,wacc,growth,mid_year,bridge_adj,cfg) if dcf else None
    result = {"company":data.get("company"),"currency":data.get("currency"),
        "model":model,"free_cash_flows":fcfs,"dcf":dcf,"bridge":bridge,
        "net_asset":nav,"multiples":multiples,"football_field":football,
        "weights":weights,"weighted_equity_value":weighted,
        "shares_outstanding":shares,
        "weighted_value_per_share":(weighted/shares if weighted is not None and shares else None),
        "sensitivity":sensitivity,
        "driver_sensitivity":_driver_sensitivity(data,cfg,wacc,growth,mid_year,bridge_adj,flags) if dcf else {},
        "scenarios":_scenarios(data,cfg,wacc,growth,mid_year,bridge_adj,flags) if dcf else [],
        "reverse":_reverse(fcfs,wacc,growth,mid_year,bridge_adj,cfg,flags) if dcf else None,
        "assumptions":data.get("assumptions") or [],"valuation_config":cfg,
        "flags":flags,
        "verdict":("Not reviewer-approved: resolve critical/high flags."
                   if any(f["severity"] in ("critical","high") for f in flags)
                   else "Valuation computed from approved inputs; ready for reviewer sign-off."),
        "limitations":["Reviewed range, not a certified valuation.",
                       "WACC, comps and weights are reviewer-approved inputs, never autonomous."]}
    sev={"critical":0,"high":1,"medium":2,"low":3}
    flags.sort(key=lambda f:(sev.get(f["severity"],9),f["category"],f["issue"]))
    return result

def write_excel(result, path):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    wb = Workbook(); blue = Font(color="0000FF"); bold = Font(bold=True)
    ws = wb.active; ws.title = "Inputs"
    dcf = result.get("dcf") or {}
    inputs = [("WACC",dcf.get("wacc")),("Terminal growth",dcf.get("terminal_growth")),
              ("Mid-year (1=yes)",1 if dcf.get("mid_year") else 0)]
    for i,(label,value) in enumerate(inputs, start=2):
        ws.cell(row=i,column=1,value=label)
        c = ws.cell(row=i,column=2,value=value); c.font = blue
    ws["A1"] = "Blue = reviewer-approved inputs"; ws["A1"].font = bold
    ws2 = wb.create_sheet("DCF")
    ws2.append(["Year","FCF","Discount factor","PV of FCF"])
    fcfs = result.get("free_cash_flows") or []
    for t,f in enumerate(fcfs, start=1):
        r = t+1
        ws2.cell(row=r,column=1,value=t)
        c = ws2.cell(row=r,column=2,value=f); c.font = blue
        ws2.cell(row=r,column=3,value=f"=1/(1+Inputs!$B$2)^(A{r}-Inputs!$B$4*0.5)")
        ws2.cell(row=r,column=4,value=f"=B{r}*C{r}")
    n = len(fcfs); base = n+2
    ws2.cell(row=base,column=1,value="Terminal value")
    ws2.cell(row=base,column=2,value=f"=B{n+1}*(1+Inputs!$B$3)/(Inputs!$B$2-Inputs!$B$3)")
    ws2.cell(row=base+1,column=1,value="PV of terminal value")
    ws2.cell(row=base+1,column=2,value=f"=B{base}/(1+Inputs!$B$2)^({n}-Inputs!$B$4*0.5)")
    ws2.cell(row=base+2,column=1,value="Enterprise value")
    ws2.cell(row=base+2,column=2,value=f"=SUM(D2:D{n+1})+B{base+1}")
    ws2.cell(row=base+3,column=1,value="Bridge net adjustment")
    c = ws2.cell(row=base+3,column=2,value=(result.get("bridge") or {}).get("net_adjustment")); c.font = blue
    ws2.cell(row=base+4,column=1,value="Equity value (DCF)")
    ws2.cell(row=base+4,column=2,value=f"=B{base+2}+B{base+3}")
    ws3 = wb.create_sheet("Football field")
    ws3.append(["Method","Low","Base","High","Weight"])
    for row in result.get("football_field") or []:
        ws3.append([row["method"],row["low"],row["base"],row["high"],
                    (result.get("weights") or {}).get(row["method"])])
    last = ws3.max_row
    ws3.cell(row=last+2,column=1,value="Weighted equity value")
    ws3.cell(row=last+2,column=2,value=f"=SUMPRODUCT(C2:C{last},E2:E{last})")
    ws4 = wb.create_sheet("Sensitivity")
    sens = result.get("sensitivity") or {}
    ws4.append(["WACC \\ growth"] + (sens.get("growth_values") or []))
    for w,row in zip(sens.get("wacc_values") or [], sens.get("equity_values") or []):
        ws4.append([w]+row)
    ws5 = wb.create_sheet("Checks")
    ws5.append(["Check","Result"])
    ws5.append(["WACC > terminal growth",f"=Inputs!B2>Inputs!B3"])
    ws5.append(["Weights sum",f"='Football field'!E{last+2}"])
    ws5.cell(row=3,column=2,value=f"=SUM('Football field'!E2:E{last})")
    ws5.append(["Verdict",result.get("verdict")])
    for f in result.get("flags") or []:
        ws5.append([f["severity"],f["issue"]])
    wb.save(path)
    return str(path)

def write_report(result, path):
    cur = result.get("currency") or ""
    def money(v): return "n/a" if v is None else f"{cur} {v:,.2f}"
    lines = [f"# Valuation pack — {result.get('company') or 'Company'}","",
        f"Verdict: {result['verdict']}","",
        "Reviewed range, not a certified valuation. WACC, comps and weights are",
        "reviewer-approved inputs, never chosen autonomously.","",
        "## Football field (equity value)","","| Method | Low | Base | High | Weight |","|---|---|---|---|---|"]
    for row in result.get("football_field") or []:
        w = (result.get("weights") or {}).get(row["method"])
        lines.append(f"| {row['method']} | {money(row['low'])} | {money(row['base'])} | {money(row['high'])} | {w if w is not None else '—'} |")
    lines += ["",f"Weighted equity value: **{money(result.get('weighted_equity_value'))}**",
        f"Per share: **{money(result.get('weighted_value_per_share'))}**","",
        "## DCF","",f"Free cash flows: {[round(f,2) for f in result.get('free_cash_flows') or []]}"]
    dcf = result.get("dcf")
    if dcf:
        lines += [f"WACC {dcf['wacc']:.2%}, terminal growth {dcf['terminal_growth']:.2%}, "
                  f"{'mid-year' if dcf['mid_year'] else 'end-year'} discounting.",
                  f"Enterprise value {money(dcf['enterprise_value'])}; terminal value "
                  f"{dcf['tv_share_of_ev']:.1%} of EV." if dcf.get("tv_share_of_ev") is not None else ""]
    lines += ["","## Bridge (enterprise to equity)",""]
    for k,v in (result.get("bridge") or {}).items():
        if isinstance(v,dict):
            lines.append(f"- {k}: {'+' if v['sign']>0 else '−'} {money(v['value'])}")
    if result.get("reverse"):
        r = result["reverse"]
        lines += ["","## Reverse DCF","",
            f"Target equity {money(r['target_equity_value'])} implies terminal growth "
            f"{r['implied_terminal_growth']:.2%}" if r.get("implied_terminal_growth") is not None
            else "Target equity value: implied growth did not converge (see flags).",
            f"Implied FCF scale: {r['implied_fcf_scale']:.3f}x" if r.get("implied_fcf_scale") else ""]
    lines += ["","## Scenarios",""]
    for sc in result.get("scenarios") or []:
        lines.append(f"- {sc['name']}: equity {money(sc['equity_value'])}")
    lines += ["","## Flags",""]
    for f in result.get("flags") or []:
        lines.append(f"- [{f['severity']}] {f['issue']} — {f['detail']}")
    if not result.get("flags"):
        lines.append("- None.")
    lines += ["","## Limitations",""] + [f"- {x}" for x in result["limitations"]]
    Path(path).write_text("\n".join(lines)+"\n",encoding="utf-8")
    return str(path)

def main(argv=None):
    p = argparse.ArgumentParser(description="Run local Investor Fit Phase 3 valuation")
    p.add_argument("file"); p.add_argument("--out"); p.add_argument("--excel"); p.add_argument("--report")
    a = p.parse_args(argv)
    result = run_valuation(json.loads(Path(a.file).read_text(encoding="utf-8")))
    if a.excel: write_excel(result, a.excel)
    if a.report: write_report(result, a.report)
    text = json.dumps(result,indent=2,ensure_ascii=False,default=str)
    if a.out: Path(a.out).write_text(text+"\n",encoding="utf-8")
    else: print(text)
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
