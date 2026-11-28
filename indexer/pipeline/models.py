"""The shapes passed between stages. Metadata fields are required (section 3.1).

A3: a chunk id is `<doc_id>@<doc_version>#<ordinal>`, so two versions of one document never
share an id (the archived version keeps its chunks), and every chunk carries the doc_id,
its page range and a `status` (active | archived) that the api filters on.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field


@dataclass
class Page:
    """Text of one page, as extraction produced it."""

    source: str              # file name, e.g. Academic_Rules_Handbook_2026.pdf
    page: int                # 1-based
    text: str
    ocr: bool = False        # True when this page had no text layer and was OCR'd


@dataclass
class Document:
    source: str
    doc_version: str         # e.g. "2026-06"; from corpus/sources.yaml
    superseded: bool         # True for an older version of a policy
    pages: list[Page] = field(default_factory=list)
    doc_id: str = ""         # lineage key (meta.py); empty: derived from the file name
    title: str = ""


@dataclass
class Chunk:
    id: str                  # stable: same document + same position gives the same id
    text: str
    source: str
    section: str             # the heading this chunk sits under, e.g. "5.4 Academic Warning"
    page: int
    doc_version: str
    superseded: bool
    doc_id: str = ""
    title: str = ""
    page_end: int = 0        # last page the chunk covers; 0 means the same as `page`
    status: str = "active"   # active | archived; the single source of truth for filtering
    content_sha256: str = ""
    ingest_run: str = ""

    def __post_init__(self) -> None:
        if not self.page_end:
            self.page_end = self.page
        if not self.content_sha256:
            self.content_sha256 = hashlib.sha256(self.text.encode("utf-8")).hexdigest()

    def metadata(self) -> dict[str, str | int | bool]:
        """Chroma metadata values must be str, int, float or bool. `superseded` is kept for
        the A2 api code path and always equals status == "archived"."""
        return {
            "source": self.source,
            "title": self.title,
            "section": self.section,
            "page": self.page,
            "page_end": self.page_end,
            "doc_id": self.doc_id,
            "doc_version": self.doc_version,
            "status": self.status,
            "superseded": self.status == "archived",
            "content_sha256": self.content_sha256,
            "ingest_run": self.ingest_run,
        }
