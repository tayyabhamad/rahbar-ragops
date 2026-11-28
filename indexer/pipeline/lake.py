"""The data lake: a PersistentVolumeClaim mounted at /lake that outlives every pod.

    /lake/inbox/<batch>/                 landing zone (fetch, kubectl cp)
    /lake/current/<doc_id>/<version>/    verified and indexed, the active version
    /lake/archive/<doc_id>/<version>/    superseded versions (indexed, status=archived)
    /lake/quarantine/<run_id>/           failed verification, with <file>.reason.json
    /lake/deleted/<run_id>/              removed from their batch (audit copy)
    /lake/state.json                     the document registry (below)
    /lake/index/<collection>.json        what one Chroma collection holds (collections.py)
    /lake/reports/                       verification and ingest reports per run

The registry is document-level: which versions of each doc_id exist, which one is
current, their hashes and document vectors. It is written atomically (temp file, then
os.replace), so a Job killed mid-write leaves the previous registry intact.

`lock()` makes the ingestion Job the single writer even when a manual Job and the
CronJob start together: flock on /lake/.lock (released by the kernel if the pod dies).
"""

from __future__ import annotations

import json
import os
import shutil
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path

try:
    import fcntl
except ImportError:            # Windows (unit tests only): an exclusive-create lock file
    fcntl = None  # type: ignore[assignment]

LOCK_TIMEOUT = float(os.environ.get("LAKE_LOCK_TIMEOUT", 1800))


class LakeLocked(RuntimeError):
    """Another ingestion holds the lake lock."""


@dataclass
class VersionRecord:
    sha256: str
    text_sha256: str
    status: str                  # "current" | "archived"
    title: str
    source: str
    pages: int
    origin_batch: str
    file: str                    # path relative to the lake root
    doc_vector: list[float] | None
    verified_run: str
    inferred: list[str] = field(default_factory=list)


@dataclass
class Registry:
    docs: dict[str, dict[str, VersionRecord]]

    def current_version(self, doc_id: str) -> str | None:
        for version, record in self.docs.get(doc_id, {}).items():
            if record.status == "current":
                return version
        return None

    def records(self) -> Iterator[tuple[str, str, VersionRecord]]:
        for doc_id, versions in self.docs.items():
            for version, record in versions.items():
                yield doc_id, version, record


class Lake:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    # -- layout ---------------------------------------------------------------------

    def inbox(self, batch: str) -> Path:
        return self.root / "inbox" / batch

    def current_dir(self, doc_id: str, version: str) -> Path:
        return self.root / "current" / doc_id / version

    def archive_dir(self, doc_id: str, version: str) -> Path:
        return self.root / "archive" / doc_id / version

    def quarantine_dir(self, run_id: str) -> Path:
        return self.root / "quarantine" / run_id

    def deleted_dir(self, run_id: str) -> Path:
        return self.root / "deleted" / run_id

    def reports_dir(self) -> Path:
        return self.root / "reports"

    def index_file(self, collection: str) -> Path:
        return self.root / "index" / f"{collection}.json"

    # -- registry -------------------------------------------------------------------

    def _state(self) -> Path:
        return self.root / "state.json"

    def load_registry(self) -> Registry:
        path = self._state()
        if not path.exists():
            return Registry(docs={})
        raw = json.loads(path.read_text(encoding="utf-8"))
        return Registry(docs={
            doc_id: {version: VersionRecord(**record) for version, record in versions.items()}
            for doc_id, versions in raw.get("docs", {}).items()
        })

    def save_registry(self, registry: Registry) -> None:
        payload = {"docs": {doc_id: {v: asdict(r) for v, r in versions.items()}
                            for doc_id, versions in registry.docs.items()}}
        write_json_atomic(self._state(), payload)

    # -- files ----------------------------------------------------------------------

    def move(self, src: Path, dest_dir: Path) -> Path:
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / src.name
        if dest.exists():
            dest.unlink()
        shutil.move(str(src), str(dest))
        return dest

    def relative(self, path: Path) -> str:
        return path.relative_to(self.root).as_posix()

    # -- single writer --------------------------------------------------------------

    @contextmanager
    def lock(self, timeout: float = LOCK_TIMEOUT) -> Iterator[None]:
        self.root.mkdir(parents=True, exist_ok=True)
        path = self.root / ".lock"
        deadline = time.monotonic() + timeout
        if fcntl is not None:
            handle = open(path, "a+")
            try:
                while True:
                    try:
                        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    except BlockingIOError:
                        if time.monotonic() >= deadline:
                            raise LakeLocked(f"{path} is held by another ingestion") from None
                        time.sleep(0.1)
                yield
            finally:
                handle.close()        # closing the descriptor releases the flock
            return
        while True:
            try:
                fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, str(os.getpid()).encode())
                os.close(fd)
                break
            except FileExistsError:
                if time.monotonic() >= deadline:
                    raise LakeLocked(f"{path} is held by another ingestion") from None
                time.sleep(0.05)
        try:
            yield
        finally:
            path.unlink(missing_ok=True)


def write_json_atomic(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)
