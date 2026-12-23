from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ulm_mcp.consolidator import DAY, preview_page
from ulm_mcp.encoder import HashFixture
from ulm_mcp.storage import Memory


class Pages(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Memory(Path(tmp.name) / "scratch", HashFixture())
        self.addCleanup(self.store.close)

    def test_whole_live_walk_without_archive(self):
        for i in range(256):
            self.store.ingest(f"Fictional retained ticket {i}", "test", .9)
        low = self.store.ingest("Obsolete fictional ferry memo.", "test", .2)["id"]
        with self.store.transaction(write=True):
            self.store.db.execute("UPDATE node SET seen=1")
        before = self.store.db.total_changes
        first = preview_page(self.store, now=200*DAY)
        self.assertEqual(first["scanned"], 256)
        self.assertTrue(first["has_more"])
        second = preview_page(self.store, after_id=first["next_after_id"], now=200*DAY)
        self.assertEqual(second["scanned"], 1)
        self.assertFalse(second["has_more"])
        self.assertIsNone(second["next_after_id"])
        self.assertEqual(first["archive_candidates"] + second["archive_candidates"], [low])
        self.assertFalse(first["snapshot"])
        self.assertEqual(self.store.db.total_changes, before)
        self.assertEqual(self.store.source(low)["status"], "found")

    def test_bounds_and_historical_evidence(self):
        for bad in ("", "x"*300, "not-a-uuid", "{deadbeef-dead-beef-dead-beefdeadbeef}"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                preview_page(self.store, after_id=bad)
        self.assertFalse(preview_page(self.store)["has_more"])
        dec = self.store.record_decision(
            decision_key="fictional", decision="Two copies.", rationale="Backup.",
            constraint="No shared disk.", source_model="planner", source_ref="toy",
            valid_from="2025-01-01T00:00:00Z")["id"]
        low = self.store.ingest("Original fictional receipt.", "test", .1)["id"]
        self.store.associate(dec, low, .9)
        with self.store.transaction(write=True):
            self.store.db.execute("UPDATE node SET seen=1")
        page = preview_page(self.store, now=200*DAY)
        self.assertEqual(page["scanned"], 1)
        self.assertEqual(page["retained_decision_evidence"], [low])
        self.assertEqual(page["archive_candidates"], [])
