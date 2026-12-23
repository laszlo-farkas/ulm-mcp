"""Create a private SQLite snapshot without starting the memory server."""
from __future__ import annotations

import argparse
from contextlib import closing
import json
import math
import os
from pathlib import Path
import sqlite3
import stat
from tempfile import TemporaryDirectory
import time


def _private(directory: Path) -> Path:
    metadata = directory.lstat()
    if (not stat.S_ISDIR(metadata.st_mode) or metadata.st_uid != os.getuid()
            or metadata.st_mode & 0o077):
        raise ValueError("Use an existing private directory owned by the current user")
    return directory.resolve(strict=True)


def snapshot(store: Path, destination: Path, *, timeout: float = 30) -> dict:
    """Copy one committed snapshot, verify it, and publish without replacing any file."""
    source = _private(store) / "memory.sqlite3"
    return _copy_database(source, destination, timeout=timeout)


def _copy_database(source: Path, destination: Path, *, timeout: float,
                   expected_space: str | None = None, before_publish=None) -> dict:
    if not math.isfinite(timeout) or not 0 < timeout <= 120:
        raise ValueError("Invalid snapshot timeout")
    if not stat.S_ISREG(source.lstat().st_mode):
        raise ValueError("Expected a regular memory database")
    target = _private(destination.parent) / destination.name
    if not target.name or os.path.lexists(target):
        raise FileExistsError("Snapshot destination already exists")
    deadline = time.monotonic() + timeout

    def check_deadline(*_):
        if time.monotonic() >= deadline:
            raise TimeoutError("Snapshot exceeded its deadline")

    with TemporaryDirectory(prefix=".memory-snapshot-", dir=target.parent) as tmp:
        staged = Path(tmp) / "memory.sqlite3"
        with (closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True, timeout=min(timeout, 2))) as reader,
              closing(sqlite3.connect(staged, timeout=min(timeout, 2))) as writer):
            reader.execute("PRAGMA query_only=ON")
            reader.execute("BEGIN")
            manifest = dict(reader.execute("SELECT k,v FROM meta WHERE k IN ('space','revision')"))
            revision = manifest.get("revision", "")
            if (not manifest.get("space") or not 1 <= len(revision) <= 19
                    or not revision.isascii() or not revision.isdigit()):
                raise ValueError("Invalid memory store metadata")
            if expected_space is not None:
                if manifest["space"] != expected_space:
                    raise ValueError("Embedding space differs from the requested recovery space")
                tables = {name for name, in reader.execute(
                    "SELECT name FROM sqlite_schema WHERE type = 'table'")}
                if not {"node", "edge", "decision_version", "decision_conflict", "changed",
                        "retrieval_annotation", "retrieval_facet"} <= tables:
                    raise ValueError("Backup is missing current ULM-MCP tables")
            revision_number = int(revision)
            # The metadata lookup pins the read view before the backup begins.
            reader.backup(writer, pages=128, progress=check_deadline, sleep=0.025)
            reader.rollback()
            writer.execute("PRAGMA journal_mode=DELETE").fetchone()
            writer.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1000)
            if (writer.execute("PRAGMA integrity_check").fetchall() != [("ok",)]
                    or writer.execute("PRAGMA foreign_key_check").fetchone() is not None
                    or dict(writer.execute("SELECT k,v FROM meta WHERE k IN ('space','revision')")) != manifest):
                raise ValueError("Snapshot verification failed")
        check_deadline()
        staged.chmod(0o600)
        with staged.open("rb") as stream:
            os.fsync(stream.fileno())
        check_deadline()
        size = staged.stat().st_size
        if before_publish is not None:
            before_publish(Path(tmp))
        os.link(staged, target, follow_symlinks=False)
    return {"revision": revision_number, "bytes": size}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    try:
        receipt = snapshot(args.store, args.output)
    except (OSError, sqlite3.Error, ValueError) as error:
        parser.exit(1, f"Snapshot not created: {error}\n")
    print(json.dumps(receipt))


if __name__ == "__main__":
    main()
