"""Phase 5: connect local model/valuation outputs to dated funder records.

Deterministic and local. Funder criteria come only from records supplied by
the caller or the built-in dated dataset; nothing is inferred from memory.
Unknown criteria earn no fit points and reduce coverage/confidence instead.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
from pathlib import Path
from typing import Any

from .data import load_funders
from .matching import READINESS_ORDER, evaluate
from .objections import pre_mortem
from .profile import make_profile

SEV = {"critical": 0, "high": 1, "medium": 2, "low": 3}
EQUITY_LIKE = {"equity", "quasi_equity"}


def _num(v: Any) -> float | None:
    if isinstance(v, bool) or v is None:
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _flag(sev, cat, issue, where, detail, ask):
    return {"severity": sev, "category": cat, "issue": issue, "where": where,
            "detail": detail, "ask": ask}


def _approved_entry(raw: Any) -> tuple[float | None, bool]:
    if isinstance(raw, dict):
        return _num(raw.get("value")), bool(raw.get("approved") and raw.get("evidence"))
    return _num(raw), False


def _capital(data: dict, flags: list) -> dict:
    cap = dict(data.get("capital") or {})
    amount = _num(cap.get("amount", cap.get("amount_usd")))
    currency = str(cap.get("currency") or ("USD" if cap.get("amount_usd") is not None else "")).upper()
    amount_usd = amount if currency == "USD" else None
    fx, fx_ok = _approved_entry(cap.get("fx_rate_to_usd"))
    if amount is None or amount <= 0:
        flags.append(_flag("high", "capital", "Capital sought missing or invalid", "Capital",
                           "Ticket checks cannot run.", "State a positive amount and currency."))
        amount = None
    elif currency != "USD":
        if fx and fx > 0 and fx_ok:
            amount_usd = amount * fx
        else:
            flags.append(_flag("high", "capital", "No approved FX rate to USD", "Capital",
                               f"{amount:,.2f} {currency or 'unknown currency'} cannot be compared with USD ticket ranges.",
                               "Supply an approved, evidenced fx_rate_to_usd; no rate is invented."))
    uses = cap.get("use_of_proceeds") or []
    use_total = sum(_num(u.get("amount")) or 0.0 for u in uses if isinstance(u, dict))
    unapproved = [u.get("use", "unnamed") for u in uses
                  if not isinstance(u, dict) or not u.get("approved") or _num(u.get("amount")) is None]
    gap = (amount - use_total) if amount is not None else None
    defined = bool(uses) and not unapproved and gap is not None and abs(gap) <= max(1.0, amount * 0.01)
    if not uses:
        flags.append(_flag("high", "capital", "Use of proceeds not defined", "Capital",
                           "Funders cannot test what the money buys.", "Break the raise down by use."))
    elif unapproved:
        flags.append(_flag("high", "capital", "Unapproved or invalid use-of-proceeds lines", "Capital",
                           ", ".join(map(str, unapproved)), "Reviewer-approve each use and amount."))
    elif gap is not None and abs(gap) > max(1.0, amount * 0.01):
        flags.append(_flag("high", "capital", "Use of proceeds does not sum to capital sought", "Capital",
                           f"Uses total {use_total:,.2f}; gap {gap:,.2f} {currency}.",
                           "Reconcile sources and uses; do not plug the gap."))
    return {"amount": amount, "currency": currency or None, "amount_usd": amount_usd,
            "fx_rate_to_usd": fx if fx_ok else None,
            "instruments_wanted": cap.get("instruments_wanted") or [],
            "use_of_proceeds": uses, "use_total": use_total, "use_gap": gap,
            "use_of_funds_defined": defined}


def _derived(data: dict, capital: dict, flags: list) -> dict:
    model = data.get("model") or {}
    valuation = data.get("valuation") or {}
    evidence = data.get("evidence") or {}
    hist = model.get("historical") or []
    latest = (hist[-1].get("normalised") or {}) if hist else {}
    forecast = model.get("forecast") or []
    revenues = [(_num((y.get("income_statement") or {}).get("revenue"))) for y in forecast]
    revenues = [r for r in revenues if r is not None]
    cagr = None
    base = _num(latest.get("revenue"))
    if base and base > 0 and revenues and revenues[-1] > 0:
        cagr = (revenues[-1] / base) ** (1 / len(revenues)) - 1
    dscrs, leverages, cashes = [], [], []
    for y in forecast:
        inc, bs, cf = y.get("income_statement") or {}, y.get("balance_sheet") or {}, y.get("cash_flow") or {}
        ebitda, interest = _num(inc.get("ebitda")), _num(inc.get("interest")) or 0.0
        repay = _num(cf.get("debt_repayment")) or 0.0
        if ebitda is not None and interest + repay > 0:
            dscrs.append(ebitda / (interest + repay))
        debt = _num(bs.get("debt"))
        if debt is not None and ebitda and ebitda > 0:
            leverages.append(debt / ebitda)
        if _num(bs.get("cash")) is not None:
            cashes.append(_num(bs.get("cash")))
    weighted = _num(valuation.get("weighted_equity_value"))
    val_currency = str(valuation.get("currency") or model.get("currency") or "").upper()
    capital_in_val = None
    if capital["amount"] is not None:
        if capital["currency"] == val_currency:
            capital_in_val = capital["amount"]
        elif val_currency == "USD":
            capital_in_val = capital["amount_usd"]
    ownership = None
    if weighted and weighted > 0 and capital_in_val and set(capital["instruments_wanted"]) & EQUITY_LIKE:
        ownership = capital_in_val / (weighted + capital_in_val)
        if ownership > 0.5:
            flags.append(_flag("high", "valuation", "Raise implies majority dilution at weighted value",
                               "Valuation", f"New money would own {ownership:.1%} post-money.",
                               "Confirm pre-money value, raise size and control consequences."))
    upstream = []
    for source, obj in (("evidence", evidence), ("model", model), ("valuation", valuation)):
        for f in obj.get("flags") or []:
            upstream.append({**f, "source": source})
    completeness = evidence.get("completeness") or {}
    score = _num(completeness.get("score")) if isinstance(completeness, dict) else _num(completeness)
    if score is not None and score < 1:
        flags.append(_flag("high" if score < 0.8 else "medium", "evidence",
                           "Evidence pack incomplete", "Evidence",
                           f"Completeness {score:.0%}.", "Close document gaps or record limitations."))
    return {"latest_revenue": base, "latest_ebitda": _num(latest.get("ebitda")),
            "revenue_cagr": cagr, "dscr_min": min(dscrs) if dscrs else None,
            "debt_to_ebitda_max": max(leverages) if leverages else None,
            "minimum_forecast_cash": min(cashes) if cashes else None,
            "weighted_equity_value": weighted, "valuation_currency": val_currency or None,
            "football_field": valuation.get("football_field") or [],
            "implied_new_money_ownership": ownership,
            "evidence_completeness": score, "upstream_flags": upstream}


def _age(f: dict, as_of: dt.date) -> tuple[int | None, str]:
    raw = f.get("last_checked")
    if not raw:
        return None, "missing"
    try:
        checked = dt.date.fromisoformat(str(raw)[:10])
    except ValueError:
        return None, "invalid"
    age = (as_of - checked).days
    if age < 0:
        return age, "future_dated"
    if age <= 90:
        return age, "fresh"
    if age <= 180:
        return age, "stale"
    return age, "very_stale"


def _confidence(f: dict, ready: dict, as_of: dt.date, age: int | None, status: str) -> tuple[int, list[str]]:
    score, reasons = 100, []

    def dock(points, why):
        nonlocal score
        score -= points
        reasons.append(f"-{points}: {why}")

    if f.get("source") == "found_online":
        dock(30, "found online, not verified")
    if f.get("verification_status") == "needs_human_review":
        dock(20, "funder record still needs human review")
    conf = str(f.get("confidence") or "").lower()
    if conf == "medium":
        dock(15, "medium-confidence funder data")
    elif conf in ("low", "unverified"):
        dock(30, f"{conf}-confidence funder data")
    elif not conf:
        dock(10, "funder data confidence not stated")
    if status == "missing":
        dock(15, "funder data has no last-checked date")
    elif status == "invalid":
        dock(10, "funder last-checked date is unreadable")
    elif status == "future_dated":
        dock(10, f"funder last-checked date is {-age} days in the future")
    elif status == "very_stale":
        dock(15, f"funder data last checked {age} days ago")
    elif status == "stale":
        dock(8, f"funder data last checked {age} days ago")
    if f.get("ticket_min_usd") is None and f.get("ticket_max_usd") is None:
        dock(10, "ticket size not published")
    if not f.get("stages"):
        dock(8, "preferred stage not stated")
    if "any" in (f.get("sectors") or []):
        dock(5, "sector-agnostic record, sector fit unconfirmed")
    other = [o for o in ((f.get("requirements") or {}).get("other") or [])
             if o and not str(o).lower().strip().startswith("women-led")]
    if other:
        dock(min(15, 5 * len(other)), f"{len(other)} unstructured requirement(s) to confirm")
    unknown = sum(1 for g in ready.get("gaps", []) if g.get("status") == "unknown")
    if unknown:
        dock(min(15, 5 * unknown), f"{unknown} readiness item(s) unknown for this company")
    if not f.get("source_urls"):
        dock(10, "no source link on the funder record")
    return max(0, min(100, score)), reasons


def _known_fit(profile, f: dict, result: dict) -> tuple[int, float, dict, list[str]]:
    """Zero unknown criteria: they are not matches, only missing coverage."""
    breakdown = {k: dict(v) for k, v in result["score_breakdown"].items()}
    unknown = []
    req = f.get("requirements") or {}
    checks = {
        "sector": bool(f.get("sectors")) and "any" not in f.get("sectors"),
        "stage": profile.stage is not None and bool(f.get("stages")),
        "ticket": profile.amount_usd is not None and
                  (f.get("ticket_min_usd") is not None or f.get("ticket_max_usd") is not None),
        "impact": req.get("impact_required") is not None and
                  (not req.get("impact_required") or profile.impact_focus is not None),
        "geography": bool(f.get("geographies")),
    }
    for key, known in checks.items():
        breakdown[key]["known"] = known
        if not known:
            unknown.append(key)
            breakdown[key]["points"] = 0
            breakdown[key]["why"] += " (unknown: no fit points)"
    points = sum(v["points"] for v in breakdown.values())
    known_max = sum(v["max"] for v in breakdown.values() if v["known"])
    return points, (known_max / 100 if known_max else 0.0), breakdown, unknown


def run_investor_link(data: dict, funders: list[dict] | None = None,
                      as_of: str | dt.date | None = None, top_n: int = 10) -> dict:
    if not isinstance(data, dict):
        raise ValueError("input must be a JSON object")
    as_of_date = dt.date.fromisoformat(str(as_of or data.get("as_of") or dt.date.today())[:10])
    flags: list[dict] = []
    capital = _capital(data, flags)
    derived = _derived(data, capital, flags)
    company = dict(data.get("company") or {})
    company.setdefault("amount_usd", capital["amount_usd"])
    if capital["instruments_wanted"]:
        company["instruments_wanted"] = capital["instruments_wanted"]
    # Revenue enters USD readiness checks only when the model currency is USD.
    if company.get("annual_revenue_usd") is None and derived["latest_revenue"] is not None \
            and derived["valuation_currency"] == "USD":
        company["annual_revenue_usd"] = derived["latest_revenue"]
    profile = make_profile(company)
    facts = dict(data.get("facts") or {})
    for key, value in (("revenue_cagr", derived["revenue_cagr"]),
                       ("dscr_min", derived["dscr_min"]),
                       ("debt_to_ebitda", derived["debt_to_ebitda_max"])):
        if facts.get(key) is None and value is not None:
            facts[key] = value
    facts.setdefault("use_of_funds_defined", capital["use_of_funds_defined"])
    if any(f.get("severity") in ("critical", "high") and
           f.get("category") in ("inconsistent", "balance") for f in derived["upstream_flags"]):
        facts.setdefault("records_inconsistent", True)
    facts = {**company, **facts}

    records = funders if funders is not None else data.get("funders")
    if records is None:
        records = load_funders()
    shortlist, excluded, unconfirmed = [], [], []
    upstream_gaps = [{"requirement": f"{f['source'].title()}: {f.get('issue')}",
                      "funder_needs": "reviewer-approved evidence/model/valuation",
                      "company_has": f.get("detail"), "status": "missing",
                      "unlock": f.get("ask")} for f in derived["upstream_flags"]
                     if f.get("severity") in ("critical", "high")]
    for f in records:
        age, age_status = _age(f, as_of_date)
        unknown_hard = [k for k in ("geographies", "sectors", "instruments") if not f.get(k)]
        base = {"funder_id": f.get("id"), "name": f.get("name", "Unnamed funder"),
                "last_checked": f.get("last_checked"), "data_age_days": age,
                "data_freshness": age_status,
                "verification_status": f.get("verification_status"),
                "needs_human_review": f.get("verification_status") == "needs_human_review",
                "sources": f.get("source_urls", [])}
        if unknown_hard:
            unconfirmed.append({**base, "unknown_fields": unknown_hard,
                                "reason": "criteria not stated; not scored as a match"})
            continue
        result = evaluate(profile, f)
        if result.get("excluded"):
            excluded.append({**base, "reason": result["reason"], "detail": result["detail"]})
            continue
        fit, coverage, breakdown, unknown = _known_fit(profile, f, result)
        gaps = list(result.get("gaps") or []) + upstream_gaps
        readiness = result["readiness"]
        if any(g["requirement"].startswith(("Evidence:", "Model:", "Valuation:")) for g in upstream_gaps):
            if any(f.get("severity") == "critical" for f in derived["upstream_flags"]):
                readiness = "not_yet"
            elif readiness == "ready":
                readiness = "check_first"
        confidence, reasons = _confidence(f, {"gaps": gaps}, as_of_date, age, age_status)
        pm = pre_mortem(facts, f)
        shortlist.append({**base, "type": f.get("type"), "fit_score": fit,
                          "fit_coverage": round(coverage, 2),
                          "fit_score_known_basis": round(100 * fit / (coverage * 100)) if coverage else 0,
                          "unknown_criteria": unknown, "score_breakdown": breakdown,
                          "confidence_score": confidence, "confidence_reasons": reasons,
                          "readiness": readiness, "gaps": gaps,
                          "documents": result.get("documents"),
                          "access_route": result.get("access_route"),
                          "other_requirements_to_confirm": result.get("other_requirements_to_confirm"),
                          "ticket_range": result.get("ticket_range"),
                          "instruments": f.get("instruments", []),
                          "likely_objections": [
                              {"objection": o["objection"], "finding": o["finding"],
                               "severity": o["severity"]} for o in pm["likely_objections"]],
                          "to_prepare": [{"objection": o["objection"], "finding": o["finding"]}
                                         for o in pm["to_prepare"]],
                          "how_to_apply": f.get("how_to_apply"), "apply_url": f.get("apply_url")})
    shortlist.sort(key=lambda r: (-r["fit_score"], -r["confidence_score"],
                                  READINESS_ORDER[r["readiness"]], r["name"]))
    for i, row in enumerate(shortlist, 1):
        row["rank"] = i
    flags.sort(key=lambda f: (SEV.get(f["severity"], 9), f["category"], f["issue"]))
    return {"as_of": as_of_date.isoformat(), "company": profile.as_dict(),
            "capital": capital, "derived": derived, "flags": flags,
            "funders_screened": len(records), "shortlist": shortlist[:top_n],
            "matches_found": len(shortlist), "excluded": excluded, "unconfirmed": unconfirmed,
            "method": "Hard checks use only stated geography/sector/instrument/stage/ticket fields. "
                      "Unknown criteria earn zero fit points and reduce coverage. Fit and confidence "
                      "are separate; stale (>90d) and very stale (>180d) records and "
                      "needs_human_review lower confidence, never fit.",
            "disclaimer": "Funder records are dated and may be out of date; confirm criteria directly. "
                          "Not financial or investment advice, and not a certified valuation."}


def write_report(result: dict, path: str | Path) -> None:
    cap, der = result["capital"], result["derived"]
    lines = ["# Investor fit link", "", f"As of: {result['as_of']}",
             f"Capital sought: {cap.get('amount')} {cap.get('currency')} "
             f"(USD {cap.get('amount_usd')})",
             f"Use of proceeds defined: {cap.get('use_of_funds_defined')}",
             f"Weighted equity value: {der.get('weighted_equity_value')} "
             f"{der.get('valuation_currency') or ''}",
             f"Implied new-money ownership: {der.get('implied_new_money_ownership')}", "",
             "## Ranked shortlist", ""]
    for r in result["shortlist"]:
        lines += [f"### {r['rank']}. {r['name']}",
                  f"Fit {r['fit_score']}/100 (coverage {r['fit_coverage']:.0%}); "
                  f"confidence {r['confidence_score']}/100; readiness {r['readiness']}; "
                  f"data {r['data_freshness']} ({r['data_age_days']} days, "
                  f"last checked {r['last_checked']}); needs human review: "
                  f"{r['needs_human_review']}."]
        lines += [f"- {k}: {v['points']}/{v['max']} — {v['why']}"
                  for k, v in r["score_breakdown"].items()]
        lines += [f"- Objection: {o['finding']}" for o in r["likely_objections"]]
        lines += [f"- Gap: {g['requirement']} — {g.get('unlock') or g['status']}"
                  for g in r["gaps"] if g["status"] != "met"]
        lines.append("")
    lines += ["## Excluded", ""] + [f"- {x['name']}: {x['reason']} — {x['detail']}"
                                     for x in result["excluded"]]
    lines += ["", "## Unconfirmed (unknown criteria, not scored)", ""] + \
             [f"- {x['name']}: {', '.join(x['unknown_fields'])}" for x in result["unconfirmed"]]
    lines += ["", "## Flags", ""] + [f"- [{f['severity']}] {f['issue']}: {f['detail']}"
                                      for f in result["flags"]]
    lines += ["", result["method"], "", result["disclaimer"], ""]
    Path(path).write_text("\n".join(lines), encoding="utf-8")


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Run local Investor Fit Phase 5 link")
    p.add_argument("file"); p.add_argument("--funders"); p.add_argument("--as-of")
    p.add_argument("--top-n", type=int, default=10); p.add_argument("--out"); p.add_argument("--report")
    a = p.parse_args(argv)
    data = json.loads(Path(a.file).read_text(encoding="utf-8"))
    funders = json.loads(Path(a.funders).read_text(encoding="utf-8")) if a.funders else None
    result = run_investor_link(data, funders=funders, as_of=a.as_of, top_n=a.top_n)
    if a.report:
        write_report(result, a.report)
    text = json.dumps(result, indent=2, ensure_ascii=False)
    if a.out:
        Path(a.out).write_text(text + "\n", encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
