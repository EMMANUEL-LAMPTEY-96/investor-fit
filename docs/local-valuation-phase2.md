# Phase 2: historical normalisation and integrated model

Local-first, deterministic. No valuation yet.

Input is one JSON file (see `examples/fictional-model.json`):

- `opening`: cash, receivables, inventory, ppe_net, payables, debt,
  tax_payable, share_capital, retained_earnings. Must balance; imbalance is
  flagged critical and never plugged.
- `historical`: per period, chart-of-accounts `lines`, reviewer `mappings`
  (account -> revenue/cogs/opex/other_income/depreciation/interest/tax,
  `approved` required) and `adjustments` (target, amount, approved,
  evidence, reason). Unapproved mappings/adjustments are excluded and flagged.
  Output shows reported vs normalised EBITDA/EBIT/net income.
- `assumptions`: register entries with name, value, approved, owner,
  rationale, evidence. Unapproved assumptions are flagged high.
- `forecast`: per year drivers. Revenue by units x price or revenue_growth;
  COGS by unit_cost or cogs_pct_revenue; opex fixed + variable % revenue;
  working-capital days (receivable/inventory/payable); capex and
  depreciation_rate on opening PPE + capex; debt drawdown/repayment;
  interest_rate on average debt; tax_rate with loss carryforward (tax paid
  the following year via tax_payable); equity_raise, dividends, optional
  cash_sweep to minimum_cash solved by fixed-point iteration.

Checks every year: balance sheet balances, cash continuity, equity
roll-forward; flags for imbalance, negative cash, negative debt,
unapproved items and sweep non-convergence.

Run locally:

    python3 -m investor_fit.model examples/fictional-model.json

Company files and outputs stay local. GitHub holds code, docs and fictional
examples/tests only. Valuation/DCF/multiples are Phase 3.
