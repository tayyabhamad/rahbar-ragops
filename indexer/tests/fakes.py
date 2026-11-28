"""An in-memory stand-in for the Chroma HTTP client, enough for the indexer's calls."""

from __future__ import annotations

from typing import Any


def _matches(meta: dict[str, Any], where: dict[str, Any] | None) -> bool:
    if not where:
        return True
    if "$and" in where:
        return all(_matches(meta, clause) for clause in where["$and"])
    return all(meta.get(key) == value for key, value in where.items())


class FakeCollection:
    def __init__(self, metadata: dict | None = None) -> None:
        self.metadata = dict(metadata or {})
        self.rows: dict[str, tuple[str, list[float], dict[str, Any]]] = {}
        self.upserts = 0

    def upsert(self, ids, documents, embeddings, metadatas) -> None:
        self.upserts += len(ids)
        for i, d, e, m in zip(ids, documents, embeddings, metadatas):
            self.rows[i] = (d, e, dict(m))

    def update(self, ids, metadatas) -> None:
        for i, m in zip(ids, metadatas):
            doc, emb, _ = self.rows[i]
            self.rows[i] = (doc, emb, dict(m))

    def get(self, ids=None, where=None, include=None, limit=None, offset=None) -> dict:
        selected = [i for i, (_, _, m) in self.rows.items()
                    if (ids is None or i in ids) and _matches(m, where)]
        start = offset or 0
        selected = selected[start:start + limit] if limit is not None else selected[start:]
        out: dict[str, Any] = {"ids": selected}
        if include and "metadatas" in include:
            out["metadatas"] = [dict(self.rows[i][2]) for i in selected]
        if include and "documents" in include:
            out["documents"] = [self.rows[i][0] for i in selected]
        return out

    def delete(self, ids=None, where=None) -> None:
        doomed = [i for i, (_, _, m) in self.rows.items()
                  if (ids is None or i in ids) and _matches(m, where)]
        for i in doomed:
            self.rows.pop(i, None)

    def modify(self, metadata) -> None:
        self.last_modify = dict(metadata)
        self.metadata = {**self.metadata, **metadata}

    def count(self) -> int:
        return len(self.rows)


class FakeClient:
    def __init__(self) -> None:
        self.collections: dict[str, FakeCollection] = {}
        self.deleted: list[str] = []

    def get_collection(self, name):
        if name not in self.collections:
            raise ValueError(f"collection {name} does not exist")
        return self.collections[name]

    def delete_collection(self, name) -> None:
        self.deleted.append(name)
        del self.collections[name]

    def create_collection(self, name, metadata=None):
        self.collections[name] = FakeCollection(metadata)
        return self.collections[name]
