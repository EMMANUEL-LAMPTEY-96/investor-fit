# Desktop real-case workbench

For consulting documents you actually receive. No investor matching, no
fictional default company, no external calls.

## Start

```bash
pip install -r requirements.txt
python -m investor_fit.desktop serve
```

Open http://127.0.0.1:8765, create a case by name or codename, import
PDF/DOCX/XLSX/CSV/JSON, approve/correct/reject extracted figures as named
reviewer, edit `cases/<codename>/inputs/model.json` and
`inputs/valuation.json`, approve judgement inputs with evidence, then Run.

Outputs in `cases/<codename>/outputs/`: summary, case report, model,
valuation JSON/Excel/report when inputs are ready, and mind maps
(HTML/Markdown/JSON). Blockers stay visible until documents, review,
opening balance sheet, forecast and valuation approvals are complete.

## CLI

```bash
python -m investor_fit.desktop create "Project Falcon" --currency EUR
python -m investor_fit.desktop import "Project Falcon" accounts.pdf forecast.xlsx
python -m investor_fit.desktop status "Project Falcon"
python -m investor_fit.desktop review "Project Falcon" <candidate_id> approve --reviewer Emmanuel
python -m investor_fit.desktop run "Project Falcon"
```

## Confidentiality

`cases/` is gitignored. Use a codename where needed. Never commit, upload
or share a case folder. Scanned PDFs are flagged for OCR/manual entry;
this tool performs no OCR. Valuation is a reviewed range, not certified.
