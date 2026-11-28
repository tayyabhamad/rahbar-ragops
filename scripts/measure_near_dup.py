#!/usr/bin/env python3
"""Measure the near-duplicate threshold (A1, uniqueness) with the real embedder.

    python scripts/measure_near_dup.py > eval/results/near-dup-threshold.txt

Computes the verification stage's document vector (indexer/pipeline/verify.py:doc_vector)
with bge-m3 for every text-extractable Batch A and Batch B document, then prints the cosine
of every pair of different lineages (different doc_id). The threshold must sit above the
highest genuine pair (two different documents) and below the planted near-duplicate
(B05 vs B02). Scanned PDFs need OCR and are measured on the cluster instead. The key is
read from .env and never printed.
"""

from __future__ import annotations

import itertools
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "indexer"))
os.environ.setdefault("OCR_ENABLED", "false")

from pipeline.clean import clean  # noqa: E402
from pipeline.config import IndexerSettings  # noqa: E402
from pipeline.embed import embed  # noqa: E402
from pipeline.extract import extract  # noqa: E402
from pipeline.meta import load_declared  # noqa: E402
from pipeline.verify import _cosine, doc_vector  # noqa: E402


def main() -> int:
    key = next(line.split("=", 1)[1].strip() for line in
               (ROOT / ".env").read_text(encoding="utf-8-sig").splitlines()
               if line.startswith("LLM_API_KEY="))
    settings = IndexerSettings(embed_model="baai/bge-m3", chroma_host="-", chroma_port=0,
                               collection="-", corpus_dir="-", chunk_size=250,
                               chunk_overlap=40, ollama_url="-", embed_provider="hosted",
                               hosted_base_url="https://openrouter.ai/api/v1", llm_api_key=key)
    import json
    index = {e["file"]: e for e in json.loads((ROOT / "corpus/raw/_index.json").read_text())}
    files = [ROOT / "corpus/raw" / f for f in index] + sorted(
        p for p in (ROOT / "batches/batch-b").iterdir()
        if p.suffix in {".pdf", ".md", ".html"})
    vectors: dict[str, tuple[str, list[float]]] = {}
    for path in files:
        meta = load_declared(path, "x", index)
        try:
            doc = clean(extract(str(path), "v", False))
        except Exception:
            continue
        if sum(len(p.text) for p in doc.pages) < 200:
            continue
        vectors[path.name] = (meta.doc_id, doc_vector(doc, lambda t: embed(t, settings)))
    pairs = []
    for (a, (da, va)), (b, (db, vb)) in itertools.combinations(vectors.items(), 2):
        if da != db:
            pairs.append((_cosine(va, vb), a, b))
    pairs.sort(reverse=True)
    print(f"bge-m3 document vectors for {len(vectors)} documents; pairs of different doc_id, "
          "highest first:")
    for score, a, b in pairs[:15]:
        print(f"  {score:.4f}  {a}  <->  {b}")
    planted = {frozenset({"scholarship-renewal-policy-2026.pdf",
                          "scholarship-renewal-policy-2026-draft.pdf"})}
    genuine = [p for p in pairs if frozenset({p[1], p[2]}) not in planted
               and not ({p[1], p[2]} & {"library-borrowing-rules-2026-copy.md",
                                         "scholarship-renewal-policy-mirror.pdf"})]
    near = [p for p in pairs if frozenset({p[1], p[2]}) in planted]
    print(f"highest genuine pair: {genuine[0][0]:.4f} ({genuine[0][1]} / {genuine[0][2]})")
    print(f"planted near-duplicate B05 vs B02: {near[0][0]:.4f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
