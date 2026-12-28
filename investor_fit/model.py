"""Phase 2 local valuation workbench: historical normalisation + integrated
three-statement model engine.

Deterministic and local-first. Mappings, adjustments and assumptions must be
reviewer-approved; unapproved items are flagged and unapproved mappings /
adjustments are excluded rather than silently applied. No hidden plugs: if
the opening balance sheet does not balance, that is flagged, never plugged.

Interest circularity: debt schedule is predetermined, so interest on the
average debt balance is known directly. With optional cash sweep, repayment
depends on cash which depends on interest/tax, so the year is solved by
fixed-point iteration (max 100, tol 1e-9) and non-convergence is flagged.

No valuation, PDF extraction, connectors or external calls.
"""
from __future__ import annotations
import argparse, json
from pathlib import Path
from typing import Any

TARGETS = {"revenue","cogs","opex","other_income","depreciation","interest","tax"}
TOL = 0.01

def _f(v, default=0.0):
    try: return float(v)
    except (TypeError, ValueError): return default

def _flag(sev, cat, issue, where, detail, ask):
    return {"severity":sev,"category":cat,"issue":issue,"where":where,"detail":detail,"question_for_user":ask}

def normalise_history(periods):
    flags, out = [], []
    for p in periods or []:
        period = str(p.get("period") or "unknown")
        reported = {t:0.0 for t in TARGETS}
        mappings = p.get("mappings") or {}
        for account, value in (p.get("lines") or {}).items():
            m = mappings.get(account)
            if not m:
                flags.append(_flag("high","mapping",f"Unmapped account: {account}",period,
                    "Account has no reviewer mapping and was excluded.","Map it to a model line and approve the mapping."))
                continue
            target = m.get("target")
            if target not in TARGETS:
                flags.append(_flag("high","mapping",f"Invalid mapping target for {account}",period,
                    f"Target {target!r} is not a model line.","Map to revenue/cogs/opex/other_income/depreciation/interest/tax."))
                continue
            if not m.get("approved"):
                flags.append(_flag("high","mapping",f"Unapproved mapping: {account} -> {target}",period,
                    "Excluded until a reviewer approves it.","Approve or correct this mapping."))
                continue
            reported[target] += _f(value)
        normalised = dict(reported); applied=[]
        for adj in p.get("adjustments") or []:
            target = adj.get("target")
            if target not in TARGETS:
                flags.append(_flag("high","adjustment","Adjustment with invalid target",period,
                    f"Target {target!r}.","Correct the adjustment target.")); continue
            if not adj.get("approved") or not adj.get("evidence"):
                flags.append(_flag("high","adjustment",f"Unapproved/unevidenced adjustment to {target}",period,
                    "Excluded: every adjustment needs evidence and approval.",
                    "Provide evidence and reviewer approval, or remove it.")); continue
            normalised[target] += _f(adj.get("amount")); applied.append(adj)
        def derive(d):
            ebitda = d["revenue"]-d["cogs"]-d["opex"]+d["other_income"]
            ebit = ebitda-d["depreciation"]; ebt = ebit-d["interest"]
            return {**d,"gross_profit":d["revenue"]-d["cogs"],"ebitda":ebitda,"ebit":ebit,
                    "ebt":ebt,"net_income":ebt-d["tax"]}
        out.append({"period":period,"reported":derive(reported),
                    "normalised":derive(normalised),"adjustments_applied":applied})
    return out, flags

def _assumptions(data, flags):
    reg = data.get("assumptions") or []
    if isinstance(reg, dict):
        reg = [{"name":k,"value":v} for k,v in reg.items()]
    values={}
    for a in reg:
        name=a.get("name")
        if not name: continue
        values[name]=_f(a.get("value"))
        if not a.get("approved"):
            flags.append(_flag("high","assumption",f"Unapproved assumption: {name}","Assumption register",
                "Used in the model but not reviewer-approved.","Approve it with owner, rationale and evidence."))
        elif not a.get("rationale") or not a.get("evidence"):
            flags.append(_flag("medium","assumption",f"Assumption lacks rationale/evidence: {name}",
                "Assumption register","Approved but not documented.","Add rationale and evidence."))
    return values

def run_model(data):
    flags=[]
    history, hflags = normalise_history(data.get("historical")); flags+=hflags
    asm = _assumptions(data, flags)
    o = data.get("opening") or {}
    state = {k:_f(o.get(k)) for k in ("cash","receivables","inventory","ppe_net","payables",
             "debt","tax_payable","share_capital","retained_earnings")}
    opening_assets = state["cash"]+state["receivables"]+state["inventory"]+state["ppe_net"]
    opening_le = state["payables"]+state["debt"]+state["tax_payable"]+state["share_capital"]+state["retained_earnings"]
    if abs(opening_assets-opening_le) > TOL:
        flags.append(_flag("critical","balance","Opening balance sheet does not balance","Opening",
            f"Assets {opening_assets:,.2f} vs liabilities+equity {opening_le:,.2f}; difference "
            f"{opening_assets-opening_le:,.2f} is NOT plugged.",
            "Find the missing/misstated opening line before relying on the model."))
    years=[]; loss_carry=_f(data.get("opening_tax_losses"))
    prev_revenue = history[-1]["normalised"]["revenue"] if history else None
    for i, y in enumerate(data.get("forecast") or []):
        period = str(y.get("period") or f"Year {i+1}")
        def drv(name, default=0.0):
            if name in y: return _f(y[name])
            return asm.get(name, default)
        # Revenue drivers: units x price, else growth on prior revenue.
        if "units" in y or "units" in asm:
            revenue = drv("units")*drv("price")
        elif prev_revenue is not None:
            revenue = prev_revenue*(1+drv("revenue_growth"))
        else:
            revenue = drv("revenue")
            flags.append(_flag("medium","driver","Revenue has no driver",period,
                "No units/price or prior revenue; flat input used.","Add volume/price or growth driver."))
        cogs = drv("units")*drv("unit_cost") if "unit_cost" in y or "unit_cost" in asm else revenue*drv("cogs_pct_revenue")
        opex = drv("opex_fixed")+revenue*drv("opex_variable_pct_revenue")
        capex = drv("capex")
        depreciation = drv("depreciation_rate")*(state["ppe_net"]+capex) if ("depreciation_rate" in y or "depreciation_rate" in asm) else drv("depreciation")
        rec = revenue*drv("receivable_days")/365
        inv = cogs*drv("inventory_days")/365
        pay = cogs*drv("payable_days")/365
        draw, repay_sched = drv("debt_drawdown"), drv("debt_repayment")
        rate, tax_rate = drv("interest_rate"), drv("tax_rate")
        raise_amt, dividends = drv("equity_raise"), drv("dividends")
        min_cash, sweep = drv("minimum_cash"), bool(y.get("cash_sweep") or asm.get("cash_sweep"))
        opening = dict(state)
        repay = repay_sched; converged=True
        for _ in range(100):
            debt_close = opening["debt"]+draw-repay
            interest = rate*(opening["debt"]+debt_close)/2
            ebitda = revenue-cogs-opex+drv("other_income")
            ebit = ebitda-depreciation; ebt = ebit-interest
            taxable = max(0.0, ebt-loss_carry)
            tax = tax_rate*taxable
            net = ebt-tax
            tax_paid = opening["tax_payable"]
            cfo = net+depreciation-(rec-opening["receivables"])-(inv-opening["inventory"]) \
                  +(pay-opening["payables"])+(tax-tax_paid)
            cfi = -capex; cff = draw-repay+raise_amt-dividends
            cash_close = opening["cash"]+cfo+cfi+cff
            if not sweep:
                break
            excess = cash_close-min_cash
            extra = min(max(excess,0.0), max(debt_close,0.0))
            if extra <= 1e-9:
                break
            if repay+extra == repay:
                converged=False; break
            repay += extra
        else:
            converged=False
        if sweep and not converged:
            flags.append(_flag("high","circularity","Cash-sweep iteration did not converge",period,
                "Interest/cash/debt fixed point not reached in 100 iterations.",
                "Review sweep, minimum cash and interest inputs."))
        loss_carry = max(0.0, loss_carry-ebt) if ebt>0 else loss_carry-ebt
        ppe_close = opening["ppe_net"]+capex-depreciation
        state = {"cash":cash_close,"receivables":rec,"inventory":inv,"ppe_net":ppe_close,
                 "payables":pay,"debt":debt_close,"tax_payable":tax,
                 "share_capital":opening["share_capital"]+raise_amt,
                 "retained_earnings":opening["retained_earnings"]+net-dividends}
        assets = cash_close+rec+inv+ppe_close
        le = pay+debt_close+tax+state["share_capital"]+state["retained_earnings"]
        imbalance = assets-le
        if abs(imbalance) > TOL:
            flags.append(_flag("critical","balance",f"Balance sheet does not balance in {period}",period,
                f"Imbalance {imbalance:,.2f}, not plugged.","Investigate opening balance and model links."))
        if cash_close < 0:
            flags.append(_flag("high","liquidity",f"Negative cash in {period}",period,
                f"Closing cash {cash_close:,.2f}.","Add funding/facility logic or revise assumptions; do not plug cash."))
        if debt_close < -TOL:
            flags.append(_flag("high","debt",f"Negative debt in {period}",period,
                f"Closing debt {debt_close:,.2f}.","Repayment exceeds debt; correct the schedule."))
        years.append({"period":period,
            "income_statement":{"revenue":revenue,"cogs":cogs,"gross_profit":revenue-cogs,
                "opex":opex,"other_income":drv("other_income"),"ebitda":ebitda,
                "depreciation":depreciation,"ebit":ebit,"interest":interest,"ebt":ebt,
                "tax":tax,"net_income":net},
            "balance_sheet":{**state,"total_assets":assets,"total_liabilities_equity":le,
                "imbalance":imbalance},
            "cash_flow":{"operating":cfo,"investing":cfi,"financing":cff,
                "net_change":cfo+cfi+cff,"opening_cash":opening["cash"],"closing_cash":cash_close,
                "tax_paid":tax_paid,"capex":capex,"debt_drawdown":draw,"debt_repayment":repay,
                "equity_raise":raise_amt,"dividends":dividends},
            "checks":{"balances":abs(imbalance)<=TOL,
                      "cash_ties":abs(opening["cash"]+cfo+cfi+cff-cash_close)<=TOL,
                      "equity_rollforward":abs(state["retained_earnings"]-
                          (opening["retained_earnings"]+net-dividends))<=TOL}})
        prev_revenue = revenue
    sev={"critical":0,"high":1,"medium":2,"low":3}
    flags.sort(key=lambda f:(sev.get(f["severity"],9),f["category"],f["issue"]))
    return {"company":data.get("company"),"currency":data.get("currency"),
            "historical":history,"forecast":years,"flags":flags,
            "verdict":("Not reviewer-approved: resolve critical/high flags." if any(f["severity"] in("critical","high") for f in flags)
                       else "Model balances and ties; ready for reviewer sign-off."),
            "limitations":["Phase 2 is normalisation + integrated model only; no valuation.",
                           "Reviewer approves mappings, adjustments and assumptions."]}

def main(argv=None):
    p=argparse.ArgumentParser(description="Run local Investor Fit Phase 2 model")
    p.add_argument("file"); p.add_argument("--out")
    a=p.parse_args(argv)
    result=run_model(json.loads(Path(a.file).read_text(encoding="utf-8")))
    text=json.dumps(result,indent=2,ensure_ascii=False)
    if a.out: Path(a.out).write_text(text+"\n",encoding="utf-8")
    else: print(text)
    return 0

if __name__=="__main__":
    raise SystemExit(main())
