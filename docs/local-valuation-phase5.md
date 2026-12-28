# Phase 5: investor-fit link

Local, deterministic link from Phase 1-4 outputs to dated funder records.

- Capital sought, approved use of proceeds, instruments, derived revenue
  growth, DSCR, leverage, minimum forecast cash and implied new-money
  ownership feed readiness and objection checks.
- Geography, sector, stage, ticket and impact are checked only where the
  funder record states them. Unknown criteria earn **zero fit points**,
  reduce fit coverage, and unknown geography/sector/instrument records are
  listed as unconfirmed rather than shortlisted.
- Fit and confidence are separate. `last_checked` age is fresh up to 90
  days, stale at 91-180 days and very stale after 180 days; staleness and
  `needs_human_review` lower confidence, never fit.
- Evidence/model/valuation critical and high flags become readiness gaps.
- No funder criteria are inferred from memory, no FX rate is invented, and
  no external calls are made.

Run locally:

```bash
python -m investor_fit.link examples/fictional-investor-link.json \
  --out link.json --report link.md
```

Company data stays local; GitHub holds code and fictional tests only.
Confirm every funder criterion directly before applying.
