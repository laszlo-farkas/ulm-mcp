"""Review one archive preview page or report capacity, without applying changes."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
import sys
import time

from ulm_mcp.consolidator import PAGE_SIZE, preview_page_rows
from ulm_mcp.storage import ROW_CAP



def consistent_review(db, *, now=None):
    """Report one bounded, revision-pinned review; never authorize archive."""
    now = time.time() if now is None else now
    db.execute("BEGIN")
    try:
        # The first read pins the WAL view before any archive eligibility scan.
        row = db.execute("SELECT v FROM meta WHERE k='revision'").fetchone()
        revision = row[0] if row is not None else ""
        if (not isinstance(revision, str) or not re.fullmatch(r"[0-9]{1,19}", revision)
                or int(revision) > 2**63 - 1):
            raise ValueError("Invalid memory revision")
        if db.execute("SELECT count(*) FROM node").fetchone()[0] > ROW_CAP:
            raise ValueError("Memory exceeds the supported review size")
        scanned = pages = 0
        cursor = None
        candidates, retained = [], []
        while True:
            result = preview_page_rows(db, after_id=cursor, now=now)
            scanned += result["scanned"]
            pages += 1
            if scanned > ROW_CAP or pages > (ROW_CAP + PAGE_SIZE - 1) // PAGE_SIZE:
                raise ValueError("Memory exceeds the supported review size")
            candidates.extend(result["archive_candidates"])
            retained.extend(result["retained_decision_evidence"])
            if not result["has_more"]:
                break
            next_cursor = result["next_after_id"]
            if not next_cursor or (cursor is not None and next_cursor <= cursor):
                raise ValueError("Archive review cursor did not advance")
            cursor = next_cursor
        return {"scanned": scanned, "pages": pages, "revision": int(revision),
                "archive_candidates": candidates, "retained_decision_evidence": retained,
                "snapshot": True, "archive_applied": False}
    finally:
        db.rollback()


def review(path: Path, *, after_id: str | None = None, capacity: bool = False, consistent: bool = False):
    if sum((capacity, after_id is not None, consistent)) > 1:
        raise ValueError("Choose one review mode")
    if path.is_symlink() or not path.is_file():
        raise ValueError("Select an existing SQLite database file, not a symlink.")
    uri = path.resolve(strict=True).as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=1.0)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.row_factory = sqlite3.Row
        if consistent:
            return consistent_review(db)
        if capacity:
            total, archived = db.execute(
                "SELECT COUNT(*), COUNT(CASE WHEN archived=1 THEN 1 END) FROM node"
            ).fetchone()
            return {"total_rows": total, "archived_rows": archived,
                    "row_cap": ROW_CAP, "remaining_new_rows": max(0, ROW_CAP - total),
                    "archive_frees_capacity": False}
        return preview_page_rows(db, after_id=after_id)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, type=Path, help="Existing ULM SQLite database or backup")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--after-id", help="Continuation value from next_after_id")
    mode.add_argument("--capacity", action="store_true", help="Count active and archived rows toward capacity")
    mode.add_argument("--consistent-review", action="store_true", help="Review all current candidates in one committed view")
    args = parser.parse_args()
    try:
        result = review(args.db, after_id=args.after_id, capacity=args.capacity, consistent=args.consistent_review)
    except (OSError, sqlite3.Error, ValueError):
        sys.stderr.write("Unable to review this ULM database or continuation cursor. No archive was applied.\n")
        return 2
    sys.stdout.write(json.dumps(result, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
