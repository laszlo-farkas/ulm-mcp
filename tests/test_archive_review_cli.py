import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from ulm_mcp.encoder import HashFixture
from ulm_mcp.storage import Memory


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "archive_review.py"


class ArchiveReviewCLI(unittest.TestCase):
    def invoke(self, db, *args):
        return subprocess.run(
            [sys.executable, "-B", str(SCRIPT), "--db", str(db), *args],
            text=True, capture_output=True, timeout=10,
        )

    def test_paged_cli_no_content_or_database_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / "toy # review"
            store = Memory(directory, HashFixture())
            try:
                for i in range(256):
                    store.ingest(f"Fictional retained ticket {i}", "test", .9)
                candidate = store.ingest("Private fictional obsolete memo", "test", .2)["id"]
                with store.transaction(write=True):
                    store.db.execute("UPDATE node SET seen=1")
            finally:
                store.close()
            db = directory / "memory.sqlite3"
            before = hashlib.sha256(db.read_bytes()).digest()
            first = self.invoke(db)
            self.assertEqual(first.returncode, 0, first.stderr)
            page = json.loads(first.stdout)
            self.assertEqual(page["scanned"], 256)
            self.assertTrue(page["has_more"])
            second = self.invoke(db, "--after-id", page["next_after_id"])
            self.assertEqual(second.returncode, 0, second.stderr)
            last = json.loads(second.stdout)
            self.assertEqual(last["scanned"], 1)
            self.assertFalse(last["has_more"])
            self.assertFalse(last["snapshot"])
            self.assertEqual(page["archive_candidates"] + last["archive_candidates"], [candidate])
            self.assertNotIn("fictional", (first.stdout + second.stdout).lower())
            self.assertEqual(hashlib.sha256(db.read_bytes()).digest(), before)

    def test_missing_and_invalid_databases_fail_without_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            missing = root / "missing.sqlite3"
            invalid = root / "invalid.sqlite3"
            invalid.write_bytes(b"not a database")
            for db in (missing, invalid):
                with self.subTest(db=db.name):
                    result = self.invoke(db)
                    self.assertEqual(result.returncode, 2)
                    self.assertEqual(result.stdout, "")
                    self.assertIn("No archive was applied", result.stderr)
            self.assertFalse(missing.exists())


    def test_consistent_review_pins_both_revision_and_cutoff_across_pages(self):
        from unittest.mock import patch
        from scripts import archive_review
        from ulm_mcp.consolidator import DAY, preview_page_rows

        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / "scratch"
            store = Memory(directory, HashFixture())
            self.addCleanup(store.close)
            for i in range(257):
                store.ingest(f"Fictional group record {i}", "test", .2)
            with store.transaction(write=True):
                store.db.execute("UPDATE node SET seen=1")
            expected = store.db.execute("SELECT id FROM node ORDER BY id").fetchall()[-1][0]
            cutoffs = []
            changed = {}

            def interrupted_walk(*args, **kwargs):
                page = preview_page_rows(*args, **kwargs)
                cutoffs.append(kwargs["now"])
                if len(cutoffs) == 1:
                    with store.transaction(write=True):
                        store.db.execute("UPDATE node SET archived=1 WHERE id=?", (expected,))
                        store._changed([expected])
                        changed["revision"] = int(store.db.execute(
                            "SELECT v FROM meta WHERE k='revision'").fetchone()[0])
                return page

            db_path = directory / "memory.sqlite3"
            with patch.object(archive_review, "preview_page_rows", side_effect=interrupted_walk), \
                 patch.object(archive_review.time, "time", return_value=200 * DAY):
                pinned = archive_review.review(db_path, consistent=True)
            self.assertEqual(pinned["revision"] + 1, changed["revision"])
            self.assertEqual(pinned["pages"], 2)
            self.assertEqual(pinned["scanned"], 257)
            self.assertTrue(pinned["snapshot"])
            self.assertFalse(pinned["archive_applied"])
            self.assertIn(expected, pinned["archive_candidates"])
            self.assertEqual(cutoffs, [200 * DAY, 200 * DAY])
            reread = self.invoke(db_path, "--consistent-review")
            self.assertEqual(reread.returncode, 0, reread.stderr)
            latest = json.loads(reread.stdout)
            self.assertEqual(latest["revision"], changed["revision"])
            self.assertEqual(latest["scanned"], 256)
            self.assertNotIn(expected, latest["archive_candidates"])
            self.assertNotIn("fictional", reread.stdout.lower())
            rejected = self.invoke(db_path, "--consistent-review", "--after-id", expected)
            self.assertNotEqual(rejected.returncode, 0)
            self.assertEqual(rejected.stdout, "")

    def test_capacity_includes_archived_rows_at_real_cap(self):
        from ulm_mcp.consolidator import DAY, archive_selected
        from ulm_mcp.storage import ROW_CAP, VECTOR

        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / "scratch"
            with self.subTest("synthetic cap"):
                store = Memory(directory, HashFixture())
                try:
                    candidate = store.ingest("Obsolete fictional shelf map", "test", .2)["id"]
                    with store.transaction(write=True):
                        store.db.execute("UPDATE node SET seen=1 WHERE id=?", (candidate,))
                        store.db.executemany("INSERT INTO node VALUES(?,?,?,?,?,?,?,?,?,?)", (
                            (f"fictional-id-{i}", f"fictional-fingerprint-{i}", "Fixture",
                             "test", .2, 1, 1, 1, bytes(VECTOR.size), 1)
                            for i in range(ROW_CAP - 1)
                        ))
                    with self.assertRaisesRegex(ValueError, "capacity reached"):
                        store.ingest("New fictional note", "test")
                    self.assertEqual(archive_selected(store, [candidate], now=200*DAY)["archived"],
                                     [candidate])
                    with self.assertRaisesRegex(ValueError, "capacity reached"):
                        store.ingest("New fictional note", "test")
                finally:
                    store.close()
            db = directory / "memory.sqlite3"
            before = hashlib.sha256(db.read_bytes()).digest()
            result = self.invoke(db, "--capacity")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout), {
                "total_rows": ROW_CAP, "archived_rows": ROW_CAP,
                "row_cap": ROW_CAP, "remaining_new_rows": 0, "archive_frees_capacity": False,
            })
            self.assertEqual(hashlib.sha256(db.read_bytes()).digest(), before)
            rejected = self.invoke(db, "--capacity", "--after-id", candidate)
            self.assertEqual(rejected.returncode, 2)
            self.assertEqual(rejected.stdout, "")
