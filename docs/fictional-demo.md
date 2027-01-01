# Fictional end-to-end demo

One invented company — Fictional Volta Agro Processing Ltd — chained
through the desktop modelling workflow, so the whole workbench can be checked before
any real company documents are used.

```bash
python -m investor_fit.demo --out demo-output
```

Everything runs locally and deterministically. The demo generates its
own fictional data room (a text-based PDF, a DOCX and a scanned PDF with
no text layer) inside the output folder, then runs:

1. **Phase 4 extraction** into a pending review queue. Nothing is
   accepted automatically; the demo records explicit named-reviewer
   decisions (approve / correct / reject / leave pending).
2. **Phase 1 evidence register**, twice: first with the figures exactly
   as extracted, so the planted errors are caught, then after the
   reviewer's explicit corrections.
3. **Phase 2 normalisation and integrated model** (reported vs
   normalised EBITDA, five forecast years, balance/cash/equity checks).
4. **Phase 3 valuation**: DCF, net asset value and reviewer-supplied
   fictional comps, football field, WACC/growth sensitivity, downside
   and upside scenarios, reverse DCF, Excel pack and markdown report.
5. **Desktop mind maps**: company, model, valuation, brainstorm and issue
   maps with evidence/model references. No investor matching is performed in
   the desktop workflow; matching remains in the plugin.

## Planted errors and gaps

- Gross profit printed as USD 500k where revenue 900k − COGS 360k = 540k.
- Total equity printed as USD 190k, breaking the balance sheet.
- Management-accounts revenue of USD 950k conflicting with the audited
  900k; the reviewer rejects it.
- A cash figure with no period; left pending, it never enters the
  register or model.
- A scanned bank statement with no text layer, flagged as needing
  OCR/manual entry. **No OCR is performed or claimed.**
- Missing tax return and readable bank statement: evidence completeness
  5/7, carried into the issue mind map.

## Outputs (all local, all fictional)

- `data-room/` — the generated fictional PDF/DOCX sources.
- `demo-summary.json` — every stage's flags, checks and headline numbers.
- `fictional-demo-report.md` — caught / missed / assumed / still-missing
  review. The committed copy is `examples/fictional-demo-report.md`.
- `fictional-valuation.xlsx` — blue approved inputs, live DCF and
  football-field formulas, sensitivity and checks sheets.
- `fictional-valuation-report.md`.
- `mind-maps.html` (interactive), `mind-maps.md` (Mermaid plus outline),
  `mind-maps.json` (node data with references).

## Limits

The demo proves the chain and its checks on invented data; it does not
prove accuracy on real documents. WACC, terminal growth, comps, method
weights and forecast drivers are fictional reviewer-approved inputs —
never chosen autonomously. The output is a
reviewed range for demonstration only: not a certified valuation and
not financial or investment advice. Company documents for real work
stay in a local folder; GitHub holds code, docs and fictional examples
only.
