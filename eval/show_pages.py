#!/usr/bin/env python3
"""Find the ground-truth page for a golden question, the way the pipeline sees the page.

    python eval/show_pages.py --list                         # documents and page counts
    python eval/show_pages.py academic-rules --grep "academic warning"
    python eval/show_pages.py academic-rules --page 21       # one page, cleaned text
    python eval/show_pages.py library-rules --page 1         # Batch B works the same way

Pages are the 1-based page index as extracted (what the chunker records in `page`), which
can differ from the number printed on the page. Batch A comes from corpus/raw (run
`python corpus/fetch.py` once); Batch B from batches/batch-b. Extraction uses the
indexer's own extract and clean stages, so the text is what the chunks are made from.
Scanned PDFs need OCR (tesseract), which the cluster image has; on a laptop without it
they show no text. Extracted pages are cached in eval/.page-cache/.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "indexer"))
CACHE = ROOT / "eval" / ".page-cache"


def documents() -> dict[str, list[Path]]:
    """doc_id -> files (two versions of one doc_id are two files)."""
    out: dict[str, list[Path]] = {}
    raw = ROOT / "corpus" / "raw"
    index = raw / "_index.json"
    if index.exists():
        for entry in json.loads(index.read_text(encoding="utf-8")):
            if entry.get("doc_id"):
                out.setdefault(entry["doc_id"], []).append(raw / entry["file"])
    batch_b = ROOT / "batches" / "batch-b"
    for side in sorted(batch_b.glob("*.meta.json")):
        doc_id = json.loads(side.read_text(encoding="utf-8"))["doc_id"]
        out.setdefault(doc_id, []).append(side.with_name(side.name[: -len(".meta.json")]))
    for md in sorted(batch_b.glob("*.md")):
        found = re.search(r"^doc_id:\s*(\S+)", md.read_text(encoding="utf-8"), re.M)
        if found:
            out.setdefault(found.group(1), []).append(md)
    return out


def pages_of(path: Path) -> list[str]:
    key = hashlib.sha256(path.read_bytes()).hexdigest()[:16]
    cached = CACHE / f"{path.name}.{key}.json"
    if cached.exists():
        return json.loads(cached.read_text(encoding="utf-8"))
    from pipeline.clean import clean
    from pipeline.extract import extract

    os.environ.setdefault("OCR_ENABLED", "false")
    doc = clean(extract(str(path), "unknown", False))
    texts = [p.text for p in doc.pages]
    CACHE.mkdir(parents=True, exist_ok=True)
    cached.write_text(json.dumps(texts), encoding="utf-8")
    return texts


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("doc", nargs="?", help="a doc_id (see --list) or a file path")
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--page", type=int)
    parser.add_argument("--grep", help="case-insensitive text to find; prints page numbers")
    args = parser.parse_args()
    docs = documents()
    if args.list or not args.doc:
        for doc_id, files in sorted(docs.items()):
            for f in files:
                try:
                    n: object = len(pages_of(f)) if f.exists() else "missing (run fetch.py)"
                except Exception as exc:      # Batch B plants a truncated PDF
                    n = f"does not extract ({type(exc).__name__})"
                print(f"{doc_id:32} {f.name:58} pages: {n}")
        return 0
    files = docs.get(args.doc) or [Path(args.doc)]
    for f in files:
        if not f.exists():
            print(f"{f} not found")
            continue
        texts = pages_of(f)
        print(f"== {args.doc}  {f.name}  ({len(texts)} pages)")
        if args.page:
            if not 1 <= args.page <= len(texts):
                print(f"   page {args.page} out of range")
                continue
            print(texts[args.page - 1])
        if args.grep:
            needle = args.grep.lower()
            for number, text in enumerate(texts, start=1):
                for line in text.splitlines():
                    if needle in line.lower():
                        print(f"  p.{number:<4} {line.strip()[:150]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
