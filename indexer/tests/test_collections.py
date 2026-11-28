"""Releases (one immutable ConfigMap each) and per-collection index state."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fakes import FakeClient

from pipeline.collection_index import CollectionIndex
from pipeline.config import IndexerSettings
from pipeline.models import Chunk
from pipeline.releases import Release, load_releases

V1 = Release(name="release-v1", collection="rahbar-v1", embed_model="baai/bge-m3",
             embed_provider="hosted", embed_version="bge-m3@openrouter", chunk_size=250,
             chunk_overlap=40)


def _chunks(doc_id: str, version: str, n: int) -> list[Chunk]:
    return [Chunk(id=f"{doc_id}@{version}#{i:04d}", text=f"{doc_id} {version} text {i}",
                  source=f"{doc_id}.md", section="S", page=1, doc_version=version,
                  superseded=False, doc_id=doc_id) for i in range(n)]


def _index(tmp_path: Path, client: FakeClient | None = None) -> CollectionIndex:
    return CollectionIndex(client or FakeClient(), V1, tmp_path / "index" / "rahbar-v1.json")


def test_load_releases_reads_configmap_files(tmp_path: Path) -> None:
    files = {"RELEASE": "release-v1", "CHROMA_COLLECTION": "rahbar-v1",
             "EMBED_MODEL": "baai/bge-m3", "EMBED_PROVIDER": "hosted",
             "EMBED_VERSION": "bge-m3@openrouter", "CHUNK_SIZE": "250", "CHUNK_OVERLAP": "40",
             "TOP_K": "5"}
    folder = tmp_path / "release-v1"
    folder.mkdir()
    for key, value in files.items():
        (folder / key).write_text(value + "\n", encoding="utf-8")
    (tmp_path / "..data").mkdir()                  # what a ConfigMap volume also contains
    bad = tmp_path / "release-bad"
    bad.mkdir()
    (bad / "CHROMA_COLLECTION").write_text("rahbar-bad", encoding="utf-8")
    (bad / "EMBED_MODEL").write_text("local-hash-v1", encoding="utf-8")

    releases = {r.name: r for r in load_releases(tmp_path)}

    assert releases["release-v1"] == V1
    assert releases["release-bad"].collection == "rahbar-bad"
    assert releases["release-bad"].embed_version == "local-hash-v1"      # defaults to the model
    assert set(releases) == {"release-v1", "release-bad"}


def test_release_settings_override_the_base() -> None:
    base = IndexerSettings(embed_model="x", chroma_host="chroma", chroma_port=8000,
                           collection="rahbar", corpus_dir="/c", chunk_size=400,
                           chunk_overlap=50, ollama_url="http://o", embed_provider="ollama")
    s = V1.settings(base)
    assert (s.collection, s.embed_model, s.embed_provider, s.chunk_size, s.chunk_overlap) == \
        ("rahbar-v1", "baai/bge-m3", "hosted", 250, 40)
    assert s.chroma_host == "chroma"


def test_write_version_replaces_only_its_own_ids(tmp_path: Path) -> None:
    index = _index(tmp_path)
    index.write_version("a", "1", "sha-a", _chunks("a", "1", 3), [[1.0, 0.0]] * 3)
    index.write_version("b", "1", "sha-b", _chunks("b", "1", 2), [[0.0, 1.0]] * 2)

    written = index.write_version("a", "1", "sha-a2", _chunks("a", "1", 1), [[1.0, 0.0]])

    rows = index.collection().rows
    assert written == 1
    assert sorted(rows) == ["a@1#0000", "b@1#0000", "b@1#0001"]
    assert index.has("a", "1", "sha-a2") and not index.has("a", "1", "sha-a")


def test_delete_doc_leaves_zero_by_doc_id(tmp_path: Path) -> None:
    index = _index(tmp_path)
    index.write_version("a", "1", "s1", _chunks("a", "1", 2), [[1.0, 0.0]] * 2)
    index.write_version("a", "2", "s2", _chunks("a", "2", 2), [[1.0, 0.0]] * 2)
    index.write_version("b", "1", "s3", _chunks("b", "1", 1), [[0.0, 1.0]])

    assert index.delete_doc("a") == 4
    assert index.counts_by_doc_id() == {"b": 1}
    assert not index.has("a", "1", "s1")


def test_set_status_flips_metadata(tmp_path: Path) -> None:
    index = _index(tmp_path)
    index.write_version("fee", "2026-27", "s", _chunks("fee", "2026-27", 2), [[1.0, 0.0]] * 2)

    assert index.set_status("fee", "2026-27", "archived") == 2

    metas = [m for _, _, m in index.collection().rows.values()]
    assert all(m["status"] == "archived" and m["superseded"] is True for m in metas)
    assert all(m["doc_id"] == "fee" for m in metas)       # the rest of the metadata is kept
    saved = json.loads((tmp_path / "index" / "rahbar-v1.json").read_text(encoding="utf-8"))
    assert saved["docs"]["fee@2026-27"]["status"] == "archived"


def test_counts_by_doc_id_reads_chroma(tmp_path: Path) -> None:
    client = FakeClient()
    index = _index(tmp_path, client)
    index.write_version("a", "1", "s", _chunks("a", "1", 3), [[1.0, 0.0]] * 3)
    stray = client.collections["rahbar-v1"]
    stray.upsert(["ghost@1#0000"], ["t"], [[0.0, 1.0]], [{"doc_id": "ghost"}])

    assert index.counts_by_doc_id() == {"a": 3, "ghost": 1}


def test_orphans_reports_unknown_doc_ids(tmp_path: Path) -> None:
    client = FakeClient()
    index = _index(tmp_path, client)
    index.write_version("a", "1", "s", _chunks("a", "1", 1), [[1.0, 0.0]])
    client.collections["rahbar-v1"].upsert(["ghost@1#0000"], ["t"], [[0.0, 1.0]],
                                           [{"doc_id": "ghost"}])

    assert index.orphans({"a"}) == ["ghost"]
    assert index.orphans({"a", "ghost"}) == []


def test_index_file_saved_after_upsert(tmp_path: Path) -> None:
    client = FakeClient()
    index = _index(tmp_path, client)
    assert not index.registered

    class Boom(RuntimeError):
        pass

    def exploding_upsert(*args, **kwargs):
        raise Boom()

    index.write_version("a", "1", "s", _chunks("a", "1", 1), [[1.0, 0.0]])
    assert index.registered
    client.collections["rahbar-v1"].upsert = exploding_upsert   # type: ignore[method-assign]
    with pytest.raises(Boom):
        index.write_version("b", "1", "s", _chunks("b", "1", 1), [[0.0, 1.0]])
    saved = json.loads((tmp_path / "index" / "rahbar-v1.json").read_text(encoding="utf-8"))
    assert "b@1" not in saved["docs"]              # the failed write never reached the file


def test_rewrite_after_crash_removes_chroma_ids_the_index_never_saw(tmp_path: Path) -> None:
    client = FakeClient()
    index = _index(tmp_path, client)
    index.write_version("a", "1", "s", _chunks("a", "1", 1), [[1.0, 0.0]])
    # A crash left chunks of b@1 in Chroma without an index entry (ids from a longer run).
    client.collections["rahbar-v1"].upsert(
        ["b@1#0000", "b@1#0001", "b@1#0002"], ["x"] * 3, [[0.0, 1.0]] * 3,
        [{"doc_id": "b", "doc_version": "1"}] * 3)

    index.write_version("b", "1", "s", _chunks("b", "1", 1), [[0.0, 1.0]])

    assert index.counts_by_doc_id() == {"a": 1, "b": 1}


def test_touch_generation_records_release_and_strips_hnsw(tmp_path: Path) -> None:
    index = _index(tmp_path)
    index.write_version("a", "1", "s", _chunks("a", "1", 1), [[1.0, 0.0]])

    index.touch_generation({"dimension": 2})

    col = index.collection()
    assert col.metadata["release"] == "release-v1"
    assert col.metadata["embed_model"] == "baai/bge-m3"
    assert col.metadata["embed_version"] == "bge-m3@openrouter"
    assert col.metadata["dimension"] == 2 and col.metadata["index_generation"]
    assert not any(k.startswith("hnsw:") for k in col.last_modify)
