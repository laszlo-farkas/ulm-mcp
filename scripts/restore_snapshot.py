"""Prepare a private recovery copy without replacing a live memory store."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import sqlite3
import stat

if __package__:
    from .backup_snapshot import _copy_database, _private
else:
    from backup_snapshot import _copy_database, _private


def prepare_restore(backup: Path, store: Path, *, expected_space: str, timeout: float = 30) -> dict:
    """Verify one standalone backup and publish it into an empty private store."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,159}", expected_space):
        raise ValueError("Invalid expected embedding space")
    backup = _private(backup.parent) / backup.name
    target = _private(store)
    if any(target.iterdir()):
        raise FileExistsError("Recovery store must be empty")
    prior = backup.lstat()
    if (not stat.S_ISREG(prior.st_mode) or prior.st_mode & 0o077
            or prior.st_uid != os.getuid()):
        raise ValueError("Expected a private regular backup file owned by the current user")

    def confirm_standalone():
        if any(os.path.lexists(backup.with_name(backup.name + suffix))
               for suffix in ("-wal", "-shm", "-journal")):
            raise ValueError("Backup has SQLite sidecars; use a standalone snapshot")
        current = backup.lstat()
        if (current.st_dev, current.st_ino, current.st_size, current.st_mtime_ns, current.st_ctime_ns) != (
            prior.st_dev, prior.st_ino, prior.st_size, prior.st_mtime_ns, prior.st_ctime_ns
        ):
            raise ValueError("Backup changed during recovery")

    confirm_standalone()
    with os.fdopen(os.open(backup, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        opened = os.fstat(stream.fileno())
        if (opened.st_dev, opened.st_ino) != (prior.st_dev, prior.st_ino):
            raise ValueError("Backup was replaced")
        header = stream.read(20)
    if not (header.startswith(b"SQLite format 3\0") and header[18:20] == b"\x01\x01"):
        raise ValueError("Expected a standalone non-WAL SQLite snapshot")

    def check_before_publish(staging: Path):
        confirm_standalone()
        if any(child != staging for child in target.iterdir()):
            raise FileExistsError("Recovery store is no longer empty")

    return _copy_database(backup, target / "memory.sqlite3", timeout=timeout,
                          expected_space=expected_space, before_publish=check_before_publish)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backup", required=True, type=Path)
    parser.add_argument("--store", required=True, type=Path)
    parser.add_argument("--expected-space", required=True)
    args = parser.parse_args()
    try:
        receipt = prepare_restore(args.backup, args.store, expected_space=args.expected_space)
    except (OSError, sqlite3.Error, ValueError) as error:
        parser.exit(1, f"Recovery copy not created: {error}\n")
    print(json.dumps(receipt))


if __name__ == "__main__":
    main()
