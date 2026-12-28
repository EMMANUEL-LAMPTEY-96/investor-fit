# Phase 4: PDF/Word extraction assistance

Local, deterministic, standard library only. No OCR, no external service.

- `investor_fit/extract.py` extracts candidate figures from text-based PDF
  (page trace) and DOCX (paragraph/table-row trace) with detected label,
  period, unit scale, currency, confidence and ambiguity notes.
- Candidates are **pending** in a review queue. Only a named reviewer's
  approve/correct decision turns a candidate into a Phase 1 fact;
  unreviewed or rejected candidates never reach the register or model.
- Duplicate/conflict checks run against the Phase 1 evidence register and
  within the queue. Low-confidence candidates are flagged.
- Scanned/image PDFs (no text layer) are flagged as needing external OCR
  or manual entry. Encrypted/corrupt/legacy files are flagged, not guessed.

Run locally:

```bash
python -m investor_fit.extract data-room/accounts.pdf data-room/mgmt.docx \
  --register register.json --out queue.json
# reviewer writes decisions.json: {candidate_id: {action, reviewer, ...}}
python -m investor_fit.extract data-room/accounts.pdf \
  --decisions decisions.json --out reviewed.json
```

Company documents and queues stay local; GitHub holds code and fictional
tests only. Extraction assistance is not autonomous acceptance and not a
certified valuation.
