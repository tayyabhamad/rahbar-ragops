"""Incremental ingestion (A2): unchanged, changed, deleted, superseded, rollback, reindex."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fakes import FakeClient

from pipeline import collection_index
from pipeline.config import IndexerSettings
from pipeline.ingest import run_batch, run_delete, run_reindex, run_rollback
from pipeline.lake import Lake
from pipeline.releases import Release

BASE = IndexerSettings(embed_model="local-hash-v1", chroma_host="x", chroma_port=1,
                       collection="unused", corpus_dir="/c", chunk_size=120, chunk_overlap=10,
                       ollama_url="http://o", lake_root="/lake", releases_root="/releases")
V1 = Release("release-v1", "rahbar-v1", "local-hash-v1", "local", "hash@1", 120, 10)
V2 = Release("release-v2", "rahbar-v2", "local-hash-v1", "local", "hash@1", 60, 5)

TOPICS = {
    "attendance": "Students must attend every lecture and laboratory session. The Head of "
                  "Department may condone up to twenty percent of absences for documented "
                  "medical reasons. A student below the attendance requirement is barred from "
                  "the final examination of that course.",
    "library": "Undergraduate students may borrow four books at a time for fourteen days. "
               "Reference books stay inside the reading hall. A late return is fined fifty "
               "rupees for every day past the due date, and lost books are charged at the "
               "replacement price.",
    "fees": "The tuition fee is charged per credit hour and is payable before the start of "
            "each semester. A late payment surcharge applies after the due date. Students who "
            "withdraw in the first week receive a full refund of the tuition fee, and those "
            "who withdraw later receive half of it.",
}


def _write(folder: Path, name: str, doc_id: str, version: str, topic: str,
           extra: str = "", title: str | None = None) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    title = title or doc_id.replace("-", " ").title()
    path.write_text(f"---\ndoc_id: {doc_id}\ntitle: {title}\ndoc_version: {version}\n"
                    f"source: https://example.edu/{doc_id}\npages: 1\n---\n"
                    f"# {title}\n\n{TOPICS[topic]} {extra}\n", encoding="utf-8")
    return path


def _ingest(lake: Lake, client: FakeClient, batch: str = "batch-a",
            releases: list[Release] | None = None, run_id: str = "r1"):
    return run_batch(lake, batch, releases or [V1], client, BASE, run_id)


@pytest.fixture(autouse=True)
def _live_release(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LIVE_RELEASE", "release-v1")
    monkeypatch.setenv("NEAR_DUP_THRESHOLD", "0.98")


def _status_of(client: FakeClient, collection: str, doc_id: str) -> set[str]:
    return {m["status"] for _, _, m in client.collections[collection].rows.values()
            if m["doc_id"] == doc_id}


def test_first_run_indexes_and_reports_new(tmp_path: Path) -> None:
    lake, client = Lake(tmp_path), FakeClient()
    inbox = lake.inbox("batch-a")
    _write(inbox, "attendance.md", "attendance", "2026", "attendance")
    _write(inbox, "library.md", "library", "2026", "library")

    report = _ingest(lake, client)

    assert sorted(report.outcomes["new"]) == ["attendance@2026", "library@2026"]
    assert report.chunks_embedded["rahbar-v1"] > 0
    assert report.chunks_by_doc_id["rahbar-v1"].keys() == {"attendance", "library"}
    assert (tmp_path / "current" / "attendance" / "2026" / "attendance.md").exists()
    assert (tmp_path / "reports" / "verification-r1.md").exists()
    assert (tmp_path / "reports" / "ingest-r1.json").exists() is False   # written by the CLI


def test_unchanged_rerun_embeds_zero(tmp_path: Path) -> None:
    lake, client = Lake(tmp_path), FakeClient()
    inbox = lake.inbox("batch-a")
    _write(inbox, "attendance.md", "attendance", "2026", "attendance")
    _write(inbox, "library.md", "library", "2026", "library")
    _ingest(lake, client, run_id="r1")

    report = _ingest(lake, client, run_id="r2")

    assert report.chunks_embedded == {"rahbar-v1": 0}
    assert sorted(report.outcomes["unchanged"]) == ["attendance@2026", "library@2026"]
    assert report.outcomes["new"] == [] and report.outcomes["changed"] == []


def test_changed_document_replaces_only_its_chunks(tmp_path: Path) -> None:
    lake, client = Lake(tmp_path), FakeClient()
    inbox = lake.inbox("batch-a")
    _write(inbox, "attendance.md", "attendance", "2026", "attendance")
    _write(inbox, "library.md", "library", "2026", "library")
    _ingest(lake, client, run_id="r1")
    library_rows = {i: r for i, r in client.collections["rahbar-v1"].rows.items()
                    if i.startswith("library@")}

    _write(inbox, "attendance.md", "attendance", "2026", "attendance",
           extra="Absences during an approved university event are not counted.")
    report = _ingest(lake, client, run_id="r2")

    after = client.collections["rahbar-v1"].rows
    assert report.outcomes["changed"] == ["attendance@2026"]
    assert report.chunks_embedded["rahbar-v1"] == report.chunks_by_doc_id["rahbar-v1"]["attendance"]
    assert {i: r for i, r in after.items() if i.startswith("library@")} == library_rows
    assert any("approved university event" in doc for doc, _, _ in after.values())


def test_deleted_document_leaves_no_orphans(tmp_path: Path) -> None:
    lake, client = Lake(tmp_path), FakeClient()
    inbox = lake.inbox("batch-a")
    _write(inbox, "attendance.md", "attendance", "2026", "attendance")
    library = _write(inbox, "library.md", "library", "2026", "library")
    _ingest(lake, client, run_id="r1")

    library.unlink()
    report = _ingest(lake, client, run_id="r2")

    assert report.outcomes["deleted"] == ["library@2026"]
    assert report.chunks_by_doc_id["rahbar-v1"].get("library", 0) == 0
    assert report.orphans == {"rahbar-v1": []}
    assert (tmp_path / "deleted" / "r2" / "library.md").exists()
    assert "library" not in lake.load_registry().docs


def test_delete_by_doc_id(tmp_path: Path) -> None:
    lake, client = Lake(tmp_path), FakeClient()
    inbox = lake.inbox("batch-b")
    _write(inbox, "library.md", "library", "2026", "library")
    _write(inbox, "fees.md", "fees", "2026", "fees")
    _ingest(lake, client, batch="batch-b", run_id="r1")

    report = run_delete(lake, "library", [V1], client, BASE, "r2")

    assert report.outcomes["deleted"] == ["library@2026"]
    assert report.chunks_by_doc_id["rahbar-v1"] == {"fees": report.chunks_by_doc_id["rahbar-v1"]["fees"]}
    assert not (inbox / "library.md").exists()            # it will not come back next run
    rerun = _ingest(lake, client, batch="batch-b", run_id="r3")
    assert rerun.outcomes["new"] == []


def test_newer_version_archives_old_and_filters_by_status(tmp_path: Path) -> None:
    lake, client = Lake(tmp_path), FakeClient()
    _write(lake.inbox("batch-a"), "fees.md", "fee-structure", "2026-27", "fees")
    _ingest(lake, client, run_id="r1")

    _write(lake.inbox("batch-b"), "fees-2027.md", "fee-structure", "2027-28", "fees",
           extra="From Fall 2027 the per credit hour fee is 13,500 rupees.")
    report = _ingest(lake, client, batch="batch-b", run_id="r2")

    rows = client.collections["rahbar-v1"].rows
    old = {m["status"] for i, (_, _, m) in rows.items() if i.startswith("fee-structure@2026-27")}
    new = {m["status"] for i, (_, _, m) in rows.items() if i.startswith("fee-structure@2027-28")}
    assert report.outcomes["superseded"] == ["fee-structure@2026-27"]
    assert old == {"archived"} and new == {"active"}
    assert (tmp_path / "archive" / "fee-structure" / "2026-27" / "fees.md").exists()
    assert not (tmp_path / "current" / "fee-structure" / "2026-27").exists()
    registry = lake.load_registry()
    assert registry.current_version("fee-structure") == "2027-28"
    # the archived version stays unchanged on the next run of its own batch
    again = _ingest(lake, client, batch="batch-a", run_id="r3")
    assert again.outcomes["unchanged"] == ["fee-structure@2026-27"]
    assert lake.load_registry().current_version("fee-structure") == "2027-28"


def test_older_version_is_quarantined_as_stale(tmp_path: Path) -> None:
    lake, client = Lake(tmp_path), FakeClient()
    _write(lake.inbox("batch-a"), "rules.md", "academic-rules", "2026-06", "attendance")
    _ingest(lake, client, run_id="r1")
    _write(lake.inbox("batch-b"), "rules-2022.md", "academic-rules", "2022-08", "attendance",
           extra="The 2022 rules allowed thirty percent.")

    report = _ingest(lake, client, batch="batch-b", run_id="r2")

    assert report.outcomes["quarantined"] == ["academic-rules@2022-08"]
    reason = json.loads((tmp_path / "quarantine" / "r2" / "rules-2022.md.reason.json")
                        .read_text(encoding="utf-8"))
    assert reason["checks"]["recency"]["passed"] is False


def test_rollback_restores_archived_version(tmp_path: Path) -> None:
    lake, client = Lake(tmp_path), FakeClient()
    _write(lake.inbox("batch-a"), "fees.md", "fee-structure", "2026-27", "fees")
    _ingest(lake, client, run_id="r1")
    _write(lake.inbox("batch-b"), "fees-2027.md", "fee-structure", "2027-28", "fees",
           extra="From Fall 2027 the per credit hour fee is 13,500 rupees.")
    _ingest(lake, client, batch="batch-b", run_id="r2")

    report = run_rollback(lake, "fee-structure", None, [V1], client, BASE, "r3")

    rows = client.collections["rahbar-v1"].rows
    by_version = {v: {m["status"] for i, (_, _, m) in rows.items()
                      if i.startswith(f"fee-structure@{v}")} for v in ("2026-27", "2027-28")}
    assert report.outcomes["restored"] == ["fee-structure@2026-27"]
    assert by_version == {"2026-27": {"active"}, "2027-28": {"archived"}}
    assert lake.load_registry().current_version("fee-structure") == "2026-27"
    assert (tmp_path / "current" / "fee-structure" / "2026-27" / "fees.md").exists()
    assert (tmp_path / "archive" / "fee-structure" / "2027-28" / "fees-2027.md").exists()

    forward = run_rollback(lake, "fee-structure", "2027-28", [V1], client, BASE, "r4")
    assert forward.outcomes["restored"] == ["fee-structure@2027-28"]
    assert lake.load_registry().current_version("fee-structure") == "2027-28"


def test_quarantined_file_moves_with_reason_json(tmp_path: Path) -> None:
    lake, client = Lake(tmp_path), FakeClient()
    inbox = lake.inbox("batch-b")
    _write(inbox, "library.md", "library", "2026", "library")
    (inbox / "notice.md").write_text(TOPICS["fees"] + "\n", encoding="utf-8")   # no metadata

    report = _ingest(lake, client, batch="batch-b", run_id="r1")

    assert report.outcomes["quarantined"] == [f"{_slug('notice.md')}@None"]
    assert (tmp_path / "quarantine" / "r1" / "notice.md").exists()
    reason = json.loads((tmp_path / "quarantine" / "r1" / "notice.md.reason.json")
                        .read_text(encoding="utf-8"))
    assert reason["checks"]["completeness"]["passed"] is False
    assert "notice" not in report.chunks_by_doc_id["rahbar-v1"]


def _slug(name: str) -> str:
    from pipeline.meta import slug_doc_id
    return slug_doc_id(name)


def test_exact_duplicate_under_another_name_is_quarantined(tmp_path: Path) -> None:
    lake, client = Lake(tmp_path), FakeClient()
    inbox = lake.inbox("batch-b")
    _write(inbox, "library.md", "library", "2026", "library")
    _write(inbox, "library-copy.md", "library-copy", "2026", "library",
           title="Library")         # same title and body; only the doc_id differs

    report = _ingest(lake, client, batch="batch-b", run_id="r1")

    assert report.outcomes["new"] == ["library@2026"]
    assert report.outcomes["quarantined"] == ["library-copy@2026"]


def test_all_registered_collections_stay_in_sync(tmp_path: Path) -> None:
    lake, client = Lake(tmp_path), FakeClient()
    _write(lake.inbox("batch-a"), "attendance.md", "attendance", "2026", "attendance")
    _ingest(lake, client, releases=[V1, V2], run_id="r1")
    assert "rahbar-v2" not in client.collections        # only the live release is registered
    run_reindex(lake, "release-v2", [V1, V2], client, BASE, "r2")

    _write(lake.inbox("batch-b"), "library.md", "library", "2026", "library")
    report = _ingest(lake, client, batch="batch-b", releases=[V1, V2], run_id="r3")

    assert report.chunks_embedded["rahbar-v1"] > 0 and report.chunks_embedded["rahbar-v2"] > 0
    assert set(report.chunks_by_doc_id["rahbar-v2"]) == {"attendance", "library"}


def test_reindex_builds_and_registers_a_release_collection(tmp_path: Path) -> None:
    lake, client = Lake(tmp_path), FakeClient()
    _write(lake.inbox("batch-a"), "fees.md", "fee-structure", "2026-27", "fees")
    _ingest(lake, client, run_id="r1")
    _write(lake.inbox("batch-b"), "fees-2027.md", "fee-structure", "2027-28", "fees",
           extra="From Fall 2027 the per credit hour fee is 13,500 rupees.")
    _ingest(lake, client, batch="batch-b", run_id="r2")

    report = run_reindex(lake, "release-v2", [V1, V2], client, BASE, "r3")

    assert lake.index_file("rahbar-v2").exists()
    assert report.chunks_embedded["rahbar-v2"] > 0
    assert _status_of(client, "rahbar-v2", "fee-structure") == {"active", "archived"}
    meta = client.collections["rahbar-v2"].metadata
    assert meta["release"] == "release-v2" and meta["chunk_size"] == 60


def test_retry_after_crash_converges(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    clean_lake, clean_client = Lake(tmp_path / "clean"), FakeClient()
    crash_lake, crash_client = Lake(tmp_path / "crash"), FakeClient()
    for lake in (clean_lake, crash_lake):
        _write(lake.inbox("batch-a"), "attendance.md", "attendance", "2026", "attendance")
        _write(lake.inbox("batch-a"), "library.md", "library", "2026", "library")
    clean = _ingest(clean_lake, clean_client, run_id="r1")

    original = collection_index.CollectionIndex._save
    calls = {"n": 0}

    def crash_on_second_save(self: collection_index.CollectionIndex) -> None:
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("pod killed after the upsert, before the index file")
        original(self)

    monkeypatch.setattr(collection_index.CollectionIndex, "_save", crash_on_second_save)
    with pytest.raises(RuntimeError):
        _ingest(crash_lake, crash_client, run_id="r1")
    monkeypatch.setattr(collection_index.CollectionIndex, "_save", original)
    retried = _ingest(crash_lake, crash_client, run_id="r2")

    assert retried.chunks_by_doc_id == clean.chunks_by_doc_id
    assert retried.orphans == {"rahbar-v1": []}
    assert sorted(crash_client.collections["rahbar-v1"].rows) == \
        sorted(clean_client.collections["rahbar-v1"].rows)
