# Investor Fit local valuation workbench — Phase 1

Status: preview-branch Phase 1 only. Not a valuation engine yet.

Phase 1 builds the evidence foundation for rigorous local modelling:

- Structured intake from local Excel (`.xlsx`/`.xlsm`), CSV and JSON files.
- Evidence register with document id/name/type, source file, page/cell/line trace,
  period, raw value, unit multiplier, scaled value, currency, extraction
  confidence and reviewer status.
- Missing, stale, expired, unsigned, inconsistent and low-confidence flags.
- Deterministic input checks: gross-profit identity, balance-sheet balance,
  cash reconciliation, negative asset lines and cross-source mismatches.
- Completeness score against required capital-raising evidence.

It does not extract PDFs, connect to ERP/CRM systems, forecast, or value a
company. Later phases require human approval of mappings, adjustments,
assumptions, valuation methods and final range.

## Input formats

JSON uses the existing evidence shape:

```json
{
  "company": "Fictional Widgets Ltd",
  "currency": "EUR",
  "as_of": "2026-12-28",
  "documents": [
    {"id": "afs2025", "name": "Audited accounts 2025.pdf",
     "type": "audited_accounts", "period_end": "2025-12-31",
     "currency": "EUR", "unit": 1000, "signed": true}
  ],
  "facts": [
    {"metric": "revenue", "period": "2025", "value": 1000,
     "document": "afs2025", "page": 4, "confidence": 0.99}
  ]
}
```

CSV and Excel rows use `record_type=document` or `record_type=fact`.
Excel sheets named `Documents` and `Facts` imply the record type.
Fact values are recorded as printed; `unit` scales them to full currency units.

## Local run

```bash
python -m investor_fit.intake examples/fictional-intake.json --out register.json
```

Keep company documents and generated registers local. GitHub should contain
code and fictional examples/tests only, never client documents.
