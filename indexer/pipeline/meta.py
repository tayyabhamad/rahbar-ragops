"""Document metadata: what a document says about itself, and what we infer when it does not.

Every document that reaches the lake needs a `doc_id` (its lineage: two versions of one
policy share it), a title, a source, a version or a date, and a page count; the
completeness check (verify.py) fails a document that lacks any of them.

Declared metadata comes from three places; for each field the first one that has it wins:

1. a sidecar `<file>.meta.json` next to the document (Batch B, uploaded batches);
2. the `_index.json` that `corpus/fetch.py` writes for Batch A, keyed by file name;
3. Markdown front matter (`---` / `key: value` / `---`).

An examiner's batch may be plain files with no metadata at all, so `infer_missing` fills
what can be read from the document itself, and records each filled field in `inferred`
so the verification report can say which values were guessed:

* title: the PDF info dictionary, else the first line when it reads like a heading;
* version: a year or year range in the title ("Annual Report 2023-24" -> "2023-24");
* date: an "Effective / Updated / Version ... <date>" line in the text, else the PDF's
  CreationDate;
* pages: the extracted page count for a PDF, 1 for HTML, Markdown and text;
* source: `upload:<batch>/<file name>`.

A field that is neither declared nor inferable stays None, and completeness fails on it.
"""

from __future__ import annotations

import io
import json
import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from .models import Document

_EXTENSION = re.compile(r"\.(pdf|md|markdown|html?|txt)$", re.I)
_YEAR = re.compile(r"\b(?:19|20)\d\d(?:-\d\d)?\b")
_NOISE_WORDS = re.compile(r"\b(?:v\d+|version|draft|final|rev(?:ised|ision)?\d*|copy)\b")
_NON_ALNUM = re.compile(r"[^a-z0-9]+")
_INTS = re.compile(r"\d+")

_MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august",
     "september", "october", "november", "december"], start=1)}
_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
_DATE_LABEL = re.compile(
    r"\b(?:effective|version|updated|revised|dated|issued|w\.e\.f\.?)\b"
    r"(?:\s+(?:date|from|on|as of))?\s*[:\-–]?\s*"
    r"(?P<date>\d{4}-\d{2}-\d{2}|\d{4}-\d{2}|\d{1,2}\s+" + _MONTH + r",?\s+\d{4}|"
    + _MONTH + r"\s+\d{1,2},?\s+\d{4}|" + _MONTH + r"\s+\d{4}|(?:19|20)\d\d)\b", re.I)
_TITLE_YEAR = re.compile(r"\b((?:19|20)\d\d(?:-\d\d)?)\b")
_MD_HEADING = re.compile(r"^#{1,6}\s+(.+?)\s*#*$")
_PDF_DATE = re.compile(r"D:(\d{4})(\d{2})?(\d{2})?")
_SMALL = {"of", "and", "the", "a", "an", "for", "in", "on", "to", "or", "by", "with", "at", "&"}


@dataclass
class DocMeta:
    file: Path
    origin_batch: str
    doc_id: str
    title: str | None
    source: str | None
    version: str | None
    date: str | None
    pages: int | None
    synthetic: bool = False
    inferred: list[str] = field(default_factory=list)

    @property
    def effective_version(self) -> str | None:
        """What versions are compared by: the declared version, else the date."""
        return self.version or self.date


def slug_doc_id(text: str) -> str:
    """A lineage key from a title or file name: years and version words removed, so
    'Fee Notice (Final) 2026.pdf' and 'Fee Notice 2027' share 'fee-notice'."""
    s = _EXTENSION.sub("", text.strip()).lower()
    s = _YEAR.sub(" ", s)
    s = _NOISE_WORDS.sub(" ", s)
    return _NON_ALNUM.sub("-", s).strip("-")


def version_key(v: str) -> tuple[int, ...]:
    """'2026-06' -> (2026, 6). Tuples compare element by element, so '2026' sorts
    before '2026-06' and '2026-27' before '2027-28'."""
    return tuple(int(n) for n in _INTS.findall(v))


def _front_matter(path: Path) -> dict[str, str]:
    if path.suffix.lower() not in {".md", ".markdown"}:
        return {}
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    meta: dict[str, str] = {}
    for line in lines[1:]:
        if line.strip() == "---":
            return meta
        key, sep, value = line.partition(":")
        if sep:
            meta[key.strip().lower()] = value.strip().strip('"').strip("'")
    return {}          # no closing marker: not front matter


def _sidecar(path: Path) -> dict[str, Any]:
    side = path.with_name(path.name + ".meta.json")
    if not side.exists():
        return {}
    data = json.loads(side.read_text(encoding="utf-8"))
    return {str(k).lower(): v for k, v in data.items()} if isinstance(data, dict) else {}


def _from_index(entry: dict[str, Any]) -> dict[str, Any]:
    """fetch.py's _index.json uses name/url; map them onto the metadata field names."""
    out = {k: v for k, v in entry.items() if k in {"doc_id", "title", "doc_version",
                                                  "version", "date", "pages", "synthetic"}}
    if entry.get("name"):
        out.setdefault("title", entry["name"])
    if entry.get("url"):
        out.setdefault("source", entry["url"])
    if entry.get("source"):
        out["source"] = entry["source"]
    return out


def _first(sources: list[dict[str, Any]], *keys: str) -> Any:
    for src in sources:
        for key in keys:
            value = src.get(key)
            if value not in (None, ""):
                return value
    return None


def load_declared(path: Path, batch: str, index_entries: dict[str, dict]) -> DocMeta:
    """Declared metadata only (nothing inferred): sidecar, then _index.json, then front matter."""
    sources = [_sidecar(path), _from_index(index_entries.get(path.name, {})), _front_matter(path)]
    title = _first(sources, "title")
    pages = _first(sources, "pages")
    synthetic = _first(sources, "synthetic")
    doc_id = _first(sources, "doc_id") or slug_doc_id(str(title) if title else path.name)
    return DocMeta(
        file=path,
        origin_batch=batch,
        doc_id=str(doc_id),
        title=str(title) if title else None,
        source=_str_or_none(_first(sources, "source")),
        version=_str_or_none(_first(sources, "doc_version", "version")),
        date=_str_or_none(_first(sources, "date")),
        pages=int(pages) if pages not in (None, "") else None,
        synthetic=str(synthetic).lower() in {"true", "1", "yes"} if synthetic is not None
        else False,
    )


def _str_or_none(value: Any) -> str | None:
    return str(value) if value not in (None, "") else None


def _pdf_info(raw: bytes) -> dict[str, Any]:
    try:
        import pdfplumber

        with pdfplumber.open(io.BytesIO(raw)) as pdf:
            return dict(pdf.metadata or {})
    except Exception:          # corrupt or truncated: nothing to infer from
        return {}


def _looks_like_heading(line: str) -> bool:
    words = line.split()
    if not words or len(words) > 12 or len(line) > 90:
        return False
    if line.endswith((".", ",", ";", ":")) or not line[0].isupper():
        return False
    if line.isupper():
        return True
    capitalised = sum(1 for w in words if w.lower() in _SMALL or not w[0].isalpha()
                      or w[0].isupper())
    return capitalised / len(words) >= 0.6


def _title_from_text(doc: Document | None) -> str | None:
    if doc is None:
        return None
    for page in doc.pages:
        for line in page.text.splitlines():
            line = line.strip()
            if not line:
                continue
            heading = _MD_HEADING.match(line)
            if heading:
                return heading.group(1).strip()
            return line if _looks_like_heading(line) else None
    return None


def _normalise_date(text: str) -> str:
    text = text.strip().rstrip(".")
    if re.fullmatch(r"\d{4}(-\d{2}){0,2}", text):
        return text
    year = re.search(r"\d{4}", text)
    month_word = re.search(r"[a-z]{3,}", text.lower())
    month = next((n for name, n in _MONTHS.items()
                  if month_word and name.startswith(month_word.group(0)[:3])), None)
    day = re.match(r"(\d{1,2})\s", text) or re.search(r"\s(\d{1,2}),?\s+\d{4}", text)
    if year and month and day:
        return f"{year.group(0)}-{month:02d}-{int(day.group(1)):02d}"
    if year and month:
        return f"{year.group(0)}-{month:02d}"
    return year.group(0) if year else text


def _date_from_text(doc: Document | None) -> str | None:
    if doc is None:
        return None
    head = "\n".join(p.text for p in doc.pages)[:4000]
    found = _DATE_LABEL.search(head)
    return _normalise_date(found.group("date")) if found else None


_ANY_YEAR = re.compile(r"\b((?:19|20)\d\d)\b")


def _year_near_start(doc: Document | None) -> str | None:
    """Last resort for an undated document: the first year in its opening text. Weaker
    than a labelled date, so it is only used when nothing else is found (and reported as
    inferred like every other fallback)."""
    if doc is None or not doc.pages:
        return None
    found = _ANY_YEAR.search(doc.pages[0].text[:1500])
    return found.group(1) if found else None


def _date_from_pdf(info: dict[str, Any]) -> str | None:
    found = _PDF_DATE.match(str(info.get("CreationDate", "")))
    if not found:
        return None
    return "-".join(part for part in found.groups() if part)


def infer_missing(meta: DocMeta, doc: Document | None, raw: bytes) -> DocMeta:
    """Fill title, version/date, pages and source from the document itself; every filled
    field is appended to `inferred`. Fields that cannot be found stay None."""
    is_pdf = meta.file.suffix.lower() == ".pdf"
    info = _pdf_info(raw) if is_pdf and (meta.title is None or meta.date is None) else {}
    inferred = list(meta.inferred)
    updates: dict[str, Any] = {}

    title = meta.title
    if title is None:
        info_title = str(info.get("Title") or "").replace("Microsoft Word - ", "").strip()
        title = info_title or _title_from_text(doc)
        if title:
            updates["title"] = title
            inferred.append("title")

    if meta.version is None and title:
        year = _TITLE_YEAR.search(title)
        if year:
            updates["version"] = year.group(1)
            inferred.append("version")

    if meta.date is None:
        date = _date_from_text(doc) or (_date_from_pdf(info) if is_pdf else None) \
            or (_year_near_start(doc) if meta.version is None and "version" not in updates
                else None)
        if date:
            updates["date"] = date
            inferred.append("date")

    if meta.pages is None:
        pages = (len(doc.pages) if doc is not None else None) if is_pdf else 1
        if pages:
            updates["pages"] = pages
            inferred.append("pages")

    if meta.source is None:
        updates["source"] = f"upload:{meta.origin_batch}/{meta.file.name}"
        inferred.append("source")

    return replace(meta, **updates, inferred=inferred)
