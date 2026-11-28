"""One Chroma collection plus the lake file that says what it holds.

    /lake/index/<collection>.json
    {"collection": "rahbar-v1", "release": "release-v1",
     "docs": {"<doc_id>@<version>": {"doc_id", "version", "sha256", "status", "chunk_ids"}}}

A collection is *registered* once that file exists; every ingestion keeps all registered
collections in sync with the lake (spec 5.3), so a rollout undo never lands on a
collection that is missing documents.

Crash safety. The index file is written only after Chroma accepted the upsert, and every
write first deletes whatever Chroma holds for that doc_id@version *by metadata*, not by
the ids the file remembers. A Job killed between the upsert and the file save therefore
re-embeds the document on its retry and leaves no duplicate or orphan chunk behind.

Counts by doc_id are read from Chroma itself, so they prove what the store holds rather
than what the file believes.
"""

from __future__ import annotations

import json
import time
from collections import Counter
from pathlib import Path
from typing import Any

from .lake import write_json_atomic
from .models import Chunk
from .releases import Release

BATCH = 100
PAGE = 1000


class CollectionIndex:
    def __init__(self, client: Any, release: Release, index_path: Path) -> None:
        self.client = client
        self.release = release
        self.index_path = Path(index_path)
        self._collection: Any | None = None
        self.state: dict[str, Any] = self._load()

    # -- state file -------------------------------------------------------------------

    def _load(self) -> dict[str, Any]:
        if self.index_path.exists():
            return json.loads(self.index_path.read_text(encoding="utf-8"))
        return {"collection": self.release.collection, "release": self.release.name, "docs": {}}

    def _save(self) -> None:
        write_json_atomic(self.index_path, self.state)

    @property
    def registered(self) -> bool:
        return self.index_path.exists()

    @staticmethod
    def _key(doc_id: str, version: str) -> str:
        return f"{doc_id}@{version}"

    def has(self, doc_id: str, version: str, sha256: str) -> bool:
        entry = self.state["docs"].get(self._key(doc_id, version))
        return bool(entry) and entry.get("sha256") == sha256

    def entries(self) -> dict[str, dict[str, Any]]:
        return dict(self.state["docs"])

    # -- chroma -----------------------------------------------------------------------

    def collection(self) -> Any:
        if self._collection is None:
            try:
                self._collection = self.client.get_collection(self.release.collection)
            except Exception:
                self._collection = self.client.create_collection(
                    name=self.release.collection,
                    metadata={"hnsw:space": "cosine", "embed_model": self.release.embed_model,
                              "embed_version": self.release.embed_version,
                              "release": self.release.name})
        return self._collection

    def _ids_where(self, where: dict[str, Any]) -> list[str]:
        return list(self.collection().get(where=where, include=[]).get("ids") or [])

    @staticmethod
    def _version_filter(doc_id: str, version: str | None) -> dict[str, Any]:
        if version is None:
            return {"doc_id": doc_id}
        return {"$and": [{"doc_id": doc_id}, {"doc_version": version}]}

    def write_version(self, doc_id: str, version: str, sha256: str, chunks: list[Chunk],
                      vectors: list[list[float]]) -> int:
        """Replace exactly this doc_id@version's chunks; return how many were written."""
        if len(chunks) != len(vectors):
            raise ValueError(f"{len(chunks)} chunks but {len(vectors)} vectors")
        col = self.collection()
        stale = self._ids_where(self._version_filter(doc_id, version))
        for start in range(0, len(stale), BATCH):
            col.delete(ids=stale[start:start + BATCH])
        for start in range(0, len(chunks), BATCH):
            batch = chunks[start:start + BATCH]
            col.upsert(ids=[c.id for c in batch], documents=[c.text for c in batch],
                       embeddings=vectors[start:start + BATCH],
                       metadatas=[c.metadata() for c in batch])
        status = chunks[0].status if chunks else "active"
        self.state["docs"][self._key(doc_id, version)] = {
            "doc_id": doc_id, "version": version, "sha256": sha256, "status": status,
            "chunk_ids": [c.id for c in chunks]}
        self._save()
        return len(chunks)

    def delete_doc(self, doc_id: str, version: str | None = None) -> int:
        col = self.collection()
        ids = self._ids_where(self._version_filter(doc_id, version))
        for start in range(0, len(ids), BATCH):
            col.delete(ids=ids[start:start + BATCH])
        for key in [k for k, e in self.state["docs"].items()
                    if e["doc_id"] == doc_id and (version is None or e["version"] == version)]:
            del self.state["docs"][key]
        self._save()
        return len(ids)

    def set_status(self, doc_id: str, version: str, status: str) -> int:
        """active <-> archived for one version. Chroma's update replaces a row's metadata,
        so the existing metadata is read and written back with the new status."""
        col = self.collection()
        found = col.get(where=self._version_filter(doc_id, version), include=["metadatas"])
        ids = list(found.get("ids") or [])
        metas = [{**(m or {}), "status": status, "superseded": status == "archived"}
                 for m in (found.get("metadatas") or [])]
        for start in range(0, len(ids), BATCH):
            col.update(ids=ids[start:start + BATCH], metadatas=metas[start:start + BATCH])
        entry = self.state["docs"].get(self._key(doc_id, version))
        if entry is not None:
            entry["status"] = status
            self._save()
        return len(ids)

    def counts_by_doc_id(self) -> dict[str, int]:
        counts: Counter[str] = Counter()
        offset = 0
        while True:
            page = self.collection().get(include=["metadatas"], limit=PAGE, offset=offset)
            metas = page.get("metadatas") or []
            for meta in metas:
                counts[str((meta or {}).get("doc_id", ""))] += 1
            offset += len(metas)
            if len(metas) < PAGE:
                break
        return dict(sorted(counts.items()))

    def orphans(self, known_doc_ids: set[str]) -> list[str]:
        return sorted(d for d in self.counts_by_doc_id() if d not in known_doc_ids)

    def touch_generation(self, extra: dict[str, Any]) -> None:
        """A new index_generation (the api's cache namespaces entries by it) plus the
        release identity that the api's readiness check and every trace report."""
        col = self.collection()
        metadata = {k: v for k, v in (col.metadata or {}).items() if not k.startswith("hnsw:")}
        metadata.update({
            "index_generation": time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()),
            "embed_model": self.release.embed_model,
            "embed_version": self.release.embed_version,
            "release": self.release.name,
            "chunk_size": self.release.chunk_size,
            "chunk_overlap": self.release.chunk_overlap,
            **extra,
        })
        col.modify(metadata=metadata)
