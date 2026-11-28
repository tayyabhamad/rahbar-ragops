#!/usr/bin/env python3
"""Build report/report.pdf: report.md (at most 8 pages) plus the screenshot appendix.

    python report/build.py            # writes report/report.html, report-body.pdf, report.pdf

Markdown is converted to HTML with print CSS (A4), then printed to PDF by headless
Microsoft Edge. The body is also printed on its own, to check the 8-page limit. The
appendix takes the screenshots in report/screenshots/<label>.png in the order of
report/SCREENSHOTS.md, each with its label as a caption. Placeholders still marked
⟦TBD⟧ are listed at the end, so nothing unfinished goes out unnoticed.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import markdown

HERE = Path(__file__).resolve().parent
EDGE = next((p for p in (Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
                         Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"))
             if p.exists()), None)

CSS = """
@page { size: A4; margin: 14mm 14mm 14mm 14mm; }
body { font-family: "Segoe UI", Arial, sans-serif; font-size: 9.6pt; line-height: 1.32; color: #111; }
h1 { font-size: 15pt; margin: 0 0 4pt; }
h2 { font-size: 12pt; margin: 10pt 0 4pt; border-bottom: 1px solid #999; }
h3 { font-size: 10.5pt; margin: 8pt 0 3pt; }
p { margin: 3pt 0; }
table { border-collapse: collapse; width: 100%; margin: 4pt 0 6pt; font-size: 8.4pt; }
th, td { border: 1px solid #aaa; padding: 2pt 4pt; vertical-align: top; text-align: left; }
th { background: #eee; }
code { font-family: Consolas, monospace; font-size: 8.2pt; }
img.figure { max-width: 100%; max-height: 70mm; display: block; margin: 4pt auto; }
.appendix { page-break-before: always; }
.shot { page-break-inside: avoid; margin-bottom: 8pt; }
.shot img { max-width: 100%; max-height: 240mm; border: 1px solid #ccc; }
.shot p { font-weight: bold; }
"""


def _html(body: str, title: str) -> str:
    return (f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>{title}</title>"
            f"<style>{CSS}</style></head><body>{body}</body></html>")


def _labels() -> list[str]:
    text = (HERE / "SCREENSHOTS.md").read_text(encoding="utf-8")
    return re.findall(r"^\| ([A-F][A-Za-z0-9-]*) \|", text, re.M)


def _appendix() -> str:
    shots = []
    folder = HERE / "screenshots"
    for label in _labels():
        for path in sorted(folder.glob(f"{label}*.png")) if folder.exists() else []:
            rel = path.relative_to(HERE).as_posix()
            shots.append(f"<div class='shot'><p>{path.stem}</p><img src='{rel}'></div>")
    if not shots:
        shots.append("<p>⟦TBD: screenshots in report/screenshots/ (see SCREENSHOTS.md)⟧</p>")
    return "<div class='appendix'><h2>Appendix: screenshots</h2>" + "".join(shots) + "</div>"


def _pdf(html_path: Path, pdf_path: Path) -> None:
    if EDGE is None:
        raise SystemExit("Microsoft Edge not found; open report.html in a browser and print it")
    subprocess.run([str(EDGE), "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
                    f"--print-to-pdf={pdf_path}", html_path.resolve().as_uri()],
                   check=True, capture_output=True, timeout=180)


def _pages(pdf_path: Path) -> int:
    import pdfplumber

    with pdfplumber.open(str(pdf_path)) as pdf:
        return len(pdf.pages)


def main() -> int:
    source = (HERE / "report.md").read_text(encoding="utf-8")
    body = markdown.markdown(source, extensions=["tables", "fenced_code", "sane_lists"])
    (HERE / "report-body.html").write_text(_html(body, "RAHBAR-RAGOps report"), encoding="utf-8")
    (HERE / "report.html").write_text(_html(body + _appendix(), "RAHBAR-RAGOps report"),
                                      encoding="utf-8")
    _pdf(HERE / "report-body.html", HERE / "report-body.pdf")
    _pdf(HERE / "report.html", HERE / "report.pdf")
    body_pages = _pages(HERE / "report-body.pdf")
    print(f"report body: {body_pages} pages ({'OK' if body_pages <= 8 else 'OVER the 8-page limit'})")
    print(f"report with appendix: {_pages(HERE / 'report.pdf')} pages -> {HERE / 'report.pdf'}")
    todo = re.findall(r"⟦TBD[^⟧]*⟧", source)
    if todo:
        print(f"{len(todo)} placeholders still open:")
        for item in todo:
            print(f"  {item[:110]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
