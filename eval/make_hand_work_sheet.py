#!/usr/bin/env python3
"""Print the group's hand-work sheet: eval/hand-work-sheet.pdf.

    python eval/make_hand_work_sheet.py

Blank forms only for what the group must write by hand (8 golden questions, the review of
synthetic questions, 8 judge labels, contributions, AI statement). The synthetic questions
to review are read from eval/golden.jsonl, so the sheet always matches the file.
"""

from __future__ import annotations

import html
import json
import subprocess
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "hand-work-sheet.pdf"
EDGE = next((p for p in (Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
                         Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"))
             if p.exists()), None)

DOCS = [
    ("academic-rules", "Academic Rules Handbook (Jun 2026), current version", "58"),
    ("prospectus-academic-rules", "Prospectus 2026: Academic Rules and Regulations", "5"),
    ("student-handbook", "Student Handbook (Jun 2026)", "64"),
    ("grading-page", "Grading page (web page)", "1"),
    ("fee-structure", "Fee Structure page 2026-27 (web page)", "1"),
    ("annual-report-2019-20", "Annual Report 2019-20", "33"),
    ("annual-report-2023-24", "Annual Report 2023-24", "85"),
    ("startup-policy", "Faculty Entrepreneurship and Technical Start-ups Policy (scanned)", "8"),
    ("library-rules", "Batch B: Library Borrowing Rules 2026 (synthetic)", "1"),
    ("scholarship-renewal", "Batch B: Scholarship Renewal Policy 2026 (synthetic)", "3"),
    ("conduct-addendum", "Batch B: Student Conduct Addendum 2026 (synthetic)", "1"),
]

CSS = """
@page { size: A4; margin: 12mm; }
body { font-family: "Segoe UI", Arial, sans-serif; font-size: 9.5pt; color: #000; }
h1 { font-size: 15pt; margin: 0 0 2pt; }
h2 { font-size: 12pt; margin: 12pt 0 4pt; border-bottom: 1.5px solid #000; page-break-after: avoid; }
.sub { margin: 0 0 6pt; }
table { border-collapse: collapse; width: 100%; margin-bottom: 6pt; }
th, td { border: 1px solid #555; padding: 3pt 4pt; vertical-align: top; text-align: left; }
th { background: #e8e8e8; font-size: 8.5pt; }
.q { page-break-inside: avoid; margin-bottom: 7pt; }
.q td.label { width: 27%; font-weight: 600; background: #f6f6f6; }
.q td.blank { height: 22pt; }
.q td.tall { height: 40pt; }
.review td { font-size: 8pt; }
.review td.w { width: 9%; }
.lines td { height: 20pt; }
.box { display: inline-block; width: 9pt; height: 9pt; border: 1px solid #000; margin: 0 3pt 0 8pt;
       vertical-align: middle; }
.pb { page-break-before: always; }
.small { font-size: 8pt; }
"""


def esc(text: object) -> str:
    return html.escape(str(text or ""))


def question_form(n: int) -> str:
    qid = f"h{n:02d}"
    boxes = "".join(f"<span class='box'></span>{t}" for t in
                    ("answerable", "unanswerable", "hard"))
    hard = "".join(f"<span class='box'></span>{t}" for t in
                   ("paraphrase", "multi-chunk", "Batch B"))
    return f"""
<table class="q">
  <tr><th colspan="2">Question {qid}</th></tr>
  <tr><td class="label">Question</td><td class="tall"></td></tr>
  <tr><td class="label">Type</td><td>{boxes}</td></tr>
  <tr><td class="label">If hard</td><td>{hard}</td></tr>
  <tr><td class="label">Document (doc_id) and page(s)</td><td class="blank"></td></tr>
  <tr><td class="label">Expected answer (key fact)</td><td class="blank"></td></tr>
  <tr><td class="label">Written by</td><td class="blank"></td></tr>
</table>"""


def main() -> int:
    golden = [json.loads(line) for line in (HERE / "golden.jsonl").read_text(
        encoding="utf-8").splitlines() if line.strip()]
    synthetic = [q for q in golden if q.get("author") == "synthetic"]

    parts = [
        "<h1>Assignment 03: hand-written work</h1>",
        "<p class='sub'>Tayyab Hamad (23i-0053) · Shayed Zain Ali (24i-3061)</p>",
        "<h2>1. Golden questions written by hand (8)</h2>",
        "<table><tr><th>doc_id</th><th>Document</th><th>Pages</th></tr>"
        + "".join(f"<tr><td>{d}</td><td>{t}</td><td>{p}</td></tr>" for d, t, p in DOCS)
        + "</table>",
    ]
    parts += [question_form(n) for n in range(1, 9)]

    rows = []
    for q in synthetic:
        where = "; ".join(f"{r['doc_id']} p.{r['page']}"
                          + (f" (or {', '.join(map(str, r['alt_pages']))})"
                             if r.get("alt_pages") else "")
                          for r in q.get("relevant") or []) or "none (must abstain)"
        rows.append(f"<tr><td>{esc(q['id'])}</td><td>{esc(q['question'])}</td>"
                    f"<td>{esc(q['type'])}</td><td>{esc(where)}</td>"
                    f"<td>{esc(q.get('note'))}</td><td class='w'></td><td class='w'></td>"
                    f"<td class='w'></td></tr>")
    parts += [
        "<h2 class='pb'>2. Review of synthetic questions (at least 8)</h2>",
        "<table class='review'><tr><th>id</th><th>Question</th><th>Type</th>"
        "<th>Document and page</th><th>Expected answer</th><th>Correct? Y/N</th>"
        "<th>Correction</th><th>Reviewed by</th></tr>" + "".join(rows) + "</table>",
        "<h2 class='pb'>3. Judge labels (after the first baseline run, at least 8)</h2>",
        "<table class='lines'><tr><th style='width:12%'>Question id</th>"
        "<th style='width:26%'>Every claim supported by the passages? Y/N</th>"
        "<th style='width:22%'>Labelled by</th><th>Remark</th></tr>"
        + "<tr><td></td><td></td><td></td><td></td></tr>" * 10 + "</table>",
        "<h2>4. For the report</h2>",
        "<p><b>Contribution table</b></p>",
        "<table class='lines'><tr><th style='width:25%'>Member</th><th>What they did</th></tr>"
        "<tr><td>Tayyab Hamad</td><td></td></tr><tr><td></td><td></td></tr>"
        "<tr><td>Shayed Zain Ali</td><td></td></tr><tr><td></td><td></td></tr></table>",
        "<p><b>AI statement (2 to 3 lines)</b></p>",
        "<table class='lines'>" + "<tr><td></td></tr>" * 3 + "</table>",
    ]
    page = (f"<!DOCTYPE html><html><head><meta charset='utf-8'><style>{CSS}</style></head>"
            f"<body>{''.join(parts)}</body></html>")
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "sheet.html"
        src.write_text(page, encoding="utf-8")
        if EDGE is None:
            raise SystemExit("Microsoft Edge not found")
        subprocess.run([str(EDGE), "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
                        f"--print-to-pdf={OUT}", src.as_uri()], check=True,
                       capture_output=True, timeout=180)
    print(f"written: {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
