"""Phase 4 golden tests: fictional PDF/DOCX fixtures generated in-test."""
import zipfile
import zlib

from investor_fit.extract import apply_review, extract_file, extract_files


def make_pdf(path, page_lines, compress=False):
    objects = []
    content_ids = []
    next_id = 4
    pages = []
    for lines in page_lines:
        stream = "BT /F1 12 Tf 50 800 Td " + " ".join(
            f"({line.replace(chr(92), chr(92)*2).replace(chr(40), chr(92)+chr(40)).replace(chr(41), chr(92)+chr(41))}) Tj 0 -20 Td" for line in lines) + " ET"
        raw = stream.encode("latin-1")
        if compress:
            objects.append((next_id, b"<< /Length %d /Filter /FlateDecode >>\nstream\n"
                            % len(zlib.compress(raw)) + zlib.compress(raw) + b"\nendstream"))
        else:
            objects.append((next_id, b"<< /Length %d >>\nstream\n" % len(raw) + raw + b"\nendstream"))
        content_ids.append(next_id); next_id += 1
        pages.append(next_id); next_id += 1
    kids = " ".join(f"{p} 0 R" for p in pages)
    objs = {1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode(),
            3: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"}
    for page_id, content_id in zip(pages, content_ids):
        objs[page_id] = (f"<< /Type /Page /Parent 2 0 R /Contents {content_id} 0 R "
                         f"/Resources << /Font << /F1 3 0 R >> >> >>").encode()
    objs.update(dict(objects))
    out = bytearray(b"%PDF-1.4\n")
    offsets = {}
    for num in sorted(objs):
        offsets[num] = len(out)
        out += f"{num} 0 obj\n".encode() + objs[num] + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {max(objs) + 1}\n0000000000 65535 f \n".encode()
    for num in range(1, max(objs) + 1):
        out += f"{offsets[num]:010d} 00000 n \n".encode()
    out += f"trailer << /Size {max(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()
    path.write_bytes(bytes(out))
    return path


def make_docx(path, paragraphs, table=None):
    def para(text):
        return f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>"
    body = "".join(para(p) for p in paragraphs)
    if table:
        rows = "".join("<w:tr>" + "".join(
            f"<w:tc>{para(cell)}</w:tc>" for cell in row) + "</w:tr>" for row in table)
        body += f"<w:tbl>{rows}</w:tbl>"
    xml = ('<?xml version="1.0"?><w:document '
           'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
           f"<w:body>{body}</w:body></w:document>")
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("word/document.xml", xml)
    return path


def test_pdf_extraction_golden(tmp_path):
    pdf = make_pdf(tmp_path / "accounts.pdf", [[
        "Fictional Ltd financial statements",
        "(EUR thousands)",
        "Revenue FY2025 1,250",
        "Gross profit FY2025 500",
        "EBITDA FY2025 (40)",
    ]], compress=True)
    result = extract_file(pdf)
    by_metric = {c["metric"]: c for c in result["candidates"]}
    assert by_metric["revenue"]["value"] == 1_250_000
    assert by_metric["revenue"]["period"] == "FY2025"
    assert by_metric["revenue"]["currency"] == "EUR"
    assert by_metric["revenue"]["source_ref"] == "page 1"
    assert by_metric["gross_profit"]["value"] == 500_000
    assert by_metric["ebitda"]["value"] == -40_000  # parentheses = negative
    assert all(c["reviewer_status"] == "pending" for c in result["candidates"])


def test_docx_table_year_columns(tmp_path):
    docx = make_docx(tmp_path / "mgmt.docx", ["Management accounts (EUR thousands)"], table=[
        ["", "FY2024", "FY2025"],
        ["Revenue", "900", "1,250"],
        ["Net income", "90", "140"],
    ])
    result = extract_file(docx)
    rev = sorted((c for c in result["candidates"] if c["metric"] == "revenue"),
                 key=lambda c: c["period"])
    assert [(c["period"], c["value"]) for c in rev] == [("FY2024", 900_000), ("FY2025", 1_250_000)]
    assert rev[0]["source_ref"].startswith("table 1 row 2")
    assert rev[0]["confidence"] >= 0.9


def test_scanned_pdf_flagged_no_ocr_claim(tmp_path):
    pdf = make_pdf(tmp_path / "scan.pdf", [[]])
    result = extract_file(pdf)
    assert result["candidates"] == []
    assert any("no extractable text" in f["issue"] and "OCR" in f["detail"]
               for f in result["flags"])


def test_encrypted_and_corrupt_flagged(tmp_path):
    enc = tmp_path / "enc.pdf"
    enc.write_bytes(b"%PDF-1.4\n1 0 obj << /Encrypt 2 0 R >> endobj\n%%EOF")
    assert any("encrypted" in f["issue"] for f in extract_file(enc)["flags"])
    bad = tmp_path / "bad.docx"
    bad.write_bytes(b"not a zip")
    assert any("corrupt" in f["issue"] for f in extract_file(bad)["flags"])
    ole = tmp_path / "old.docx"
    ole.write_bytes(b"\xd0\xcf\x11\xe0" + b"\x00" * 32)
    assert any("not a readable DOCX" in f["issue"] for f in extract_file(ole)["flags"])


def test_review_queue_gate_and_correction(tmp_path):
    pdf = make_pdf(tmp_path / "a.pdf", [["Revenue FY2025 EUR 1,250,000",
                                         "Cash FY2025 EUR 80,000"]])
    queue = extract_files([pdf])
    assert queue["pending"] == 2
    rev = next(c for c in queue["queue"] if c["metric"] == "revenue")
    # No decisions: nothing becomes a fact.
    assert apply_review(queue, {})["facts"] == []
    # Approval without reviewer is refused.
    refused = apply_review(queue, {rev["candidate_id"]: {"action": "approve"}})
    assert refused["facts"] == []
    # Named approval passes; correction overrides value.
    cash = next(c for c in queue["queue"] if c["metric"] == "cash")
    done = apply_review(queue, {
        rev["candidate_id"]: {"action": "approve", "reviewer": "Emmanuel"},
        cash["candidate_id"]: {"action": "correct", "reviewer": "Emmanuel", "value": 75_000},
    })
    assert done["approved"] == 2 and done["pending"] == 0
    facts = {f["metric"]: f for f in done["facts"]}
    assert facts["revenue"]["value"] == 1_250_000
    assert facts["cash"]["value"] == 75_000
    assert facts["revenue"]["source_ref"] == "page 1"


def test_duplicate_and_conflict_vs_register(tmp_path):
    pdf = make_pdf(tmp_path / "a.pdf", [["Revenue FY2025 EUR 1,250,000",
                                         "EBITDA FY2025 EUR 200,000"]])
    register = [{"metric": "revenue", "period": "FY2025", "value": 1_250_000},
                {"metric": "ebitda", "period": "FY2025", "value": 180_000}]
    queue = extract_files([pdf], register=register)
    rev = next(c for c in queue["queue"] if c["metric"] == "revenue")
    ebitda = next(c for c in queue["queue"] if c["metric"] == "ebitda")
    assert any("already in evidence register" in a for a in rev["ambiguity"])
    assert any("conflicts with evidence register" in a for a in ebitda["ambiguity"])
    assert any("conflicts with register" in f["issue"] for f in queue["flags"])


def test_ambiguity_low_confidence(tmp_path):
    pdf = make_pdf(tmp_path / "a.pdf", [["Revenue 1,250 900"]])
    result = extract_files([pdf])
    assert len(result["queue"]) == 2
    assert all(c["period"] is None for c in result["queue"])
    assert all(any("multiple figures" in a for a in c["ambiguity"]) for c in result["queue"])
    assert any("Low-confidence" in f["issue"] for f in result["flags"])
