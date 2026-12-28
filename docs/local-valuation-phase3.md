# Phase 3: valuation, sensitivity and outputs

Local-first, deterministic. Builds on Phase 1 intake and Phase 2 model.
No PDF extraction, connectors or autonomous judgement: WACC, terminal
growth, discount timing, bridge items, comps, scenarios and method
weights are reviewer-approved inputs. Unapproved items are flagged;
unsourced/unapproved comps and NAV lines are excluded.

Input: Phase 2 JSON plus a `valuation` section (see
`examples/fictional-valuation.json`). Approved scalars look like
`{"value": 0.12, "approved": true, "rationale": "...", "evidence": "..."}`.

- DCF: FCFF = EBIT(1-tax) + depreciation - capex - change in working
  capital, from the Phase 2 forecast. Gordon terminal value. End-year or
  reviewer-approved mid-year discounting. WACC <= terminal growth blocks
  the DCF (critical). Terminal value above 75% of EV is flagged high.
  An explicit `free_cash_flows` override needs approval + evidence.
- Bridge: cash, debt, minorities, associates, pension deficit, other.
  Cash/debt fall back to the opening balance sheet only with a flag.
- Net asset value: approved, evidenced asset/liability lines only.
- Multiples: user-supplied comps only, each with source and date; median
  enterprise value, then the same bridge. Metric value explicit or from
  normalised historical EBITDA/revenue/EBIT.
- Football field: low/base/high per method using an approved `range_pct`
  (no range is invented). Weighted value only when approved weights
  cover all methods and sum to 1. Per-share value if shares supplied.
- Sensitivity: WACC x terminal-growth equity table; one-way driver shocks
  (price/units/opex_fixed) and named scenarios rerun the Phase 2 model.
- Reverse DCF: implied terminal growth (bisection, non-convergence
  flagged) and implied FCF scale for a target equity value.

Outputs stay local:

    python3 -m investor_fit.valuation examples/fictional-valuation.json \
        --excel pack.xlsx --report pack.md --out result.json

Excel pack: blue approved inputs, live DCF/football-field formulas,
sensitivity table, checks and flags. Markdown pack: football field,
bridge, reverse DCF, scenarios, flags, limitations.

Reviewed range, not a certified valuation. GitHub holds code, docs and
fictional examples/tests only.
