"""Releases: each one an immutable ConfigMap naming a collection and how it is built.

The api Deployment points at one release with envFrom; the ingestion Job mounts every
release ConfigMap as a directory under /releases/<name>/ (one file per key), so it can
keep every registered collection in sync without a Kubernetes API token.

    RELEASE             release-v1
    CHROMA_COLLECTION   rahbar-v1
    EMBED_MODEL         baai/bge-m3
    EMBED_PROVIDER      hosted
    EMBED_VERSION       bge-m3@openrouter-2026-11
    CHUNK_SIZE          250
    CHUNK_OVERLAP       40

The api-only keys in the same ConfigMap (TOP_K, RELEVANCE_FLOOR, PROMPT_VERSION) are
ignored here.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

from .config import IndexerSettings


@dataclass(frozen=True)
class Release:
    name: str
    collection: str
    embed_model: str
    embed_provider: str
    embed_version: str
    chunk_size: int
    chunk_overlap: int

    def settings(self, base: IndexerSettings) -> IndexerSettings:
        """The base (shared ConfigMap) settings with this release's collection, embedder
        and chunking."""
        return replace(base, collection=self.collection, embed_model=self.embed_model,
                       embed_provider=self.embed_provider, chunk_size=self.chunk_size,
                       chunk_overlap=self.chunk_overlap)


def _read(folder: Path, key: str) -> str | None:
    path = folder / key
    return path.read_text(encoding="utf-8").strip() if path.is_file() else None


def load_releases(root: Path) -> list[Release]:
    """Every subdirectory of `root` that holds a CHROMA_COLLECTION and an EMBED_MODEL.
    Entries starting with '.' are the volume's own bookkeeping (..data) and are skipped."""
    releases: list[Release] = []
    if not root.is_dir():
        return releases
    for folder in sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".")):
        collection = _read(folder, "CHROMA_COLLECTION")
        model = _read(folder, "EMBED_MODEL")
        if not collection or not model:
            continue
        releases.append(Release(
            name=_read(folder, "RELEASE") or folder.name,
            collection=collection,
            embed_model=model,
            embed_provider=_read(folder, "EMBED_PROVIDER") or "hosted",
            embed_version=_read(folder, "EMBED_VERSION") or model,
            chunk_size=int(_read(folder, "CHUNK_SIZE") or 250),
            chunk_overlap=int(_read(folder, "CHUNK_OVERLAP") or 40),
        ))
    return releases
