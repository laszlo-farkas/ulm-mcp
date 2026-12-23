"""Capacity guard must not partly install a new decision version."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ulm_mcp.encoder import HashFixture
from ulm_mcp.storage import Memory, ROW_CAP, VECTOR


class CapacityHistory(unittest.TestCase):
    def test_last_slot_and_rejected_replacement_preserve_current_and_historical_sources(self):
        first = dict(decision_key="shelf", decision="Use cabinet Cedar.", rationale="First trial.",
                     constraint="One cabinet.", source_model="fixture", source_ref="toy:v1",
                     valid_from="2025-01-01T00:00:00Z")
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "scratch"
            store = Memory(path, HashFixture())
            try:
                old = store.record_decision(**first)["id"]
                with store.transaction(write=True):
                    store.db.executemany("INSERT INTO node VALUES(?,?,?,?,?,?,?,?,?,?)", (
                        (f"fictional-id-{i}", f"fictional-fingerprint-{i}", "Fixture",
                         "test", .2, 1, 1, 1, bytes(VECTOR.size), 1)
                        for i in range(ROW_CAP - 2)
                    ))
                second = {**first, "decision": "Use cabinet Birch.", "source_ref": "toy:v2",
                          "valid_from": "2025-02-01T00:00:00Z", "replaces": old}
                current = store.record_decision(**second)["id"]
                before = store.db.execute("SELECT v FROM meta WHERE k='revision'").fetchone()[0]
                attempted = {**second, "decision": "Use cabinet Ash.", "source_ref": "toy:v3",
                             "valid_from": "2025-03-01T00:00:00Z", "replaces": current}
                with self.assertRaisesRegex(ValueError, "capacity reached"):
                    store.record_decision(**attempted)
                replay = store.record_decision(**second)
                self.assertEqual(replay, {"id": current, "deduplicated": True, "replaces": old})
                self.assertEqual(store.db.execute("SELECT v FROM meta WHERE k='revision'").fetchone()[0], before)
                self.assertEqual(store.db.execute("SELECT COUNT(*) FROM node").fetchone()[0], ROW_CAP)
                self.assertEqual(store.db.execute("SELECT COUNT(*) FROM decision_version").fetchone()[0], 2)
            finally:
                store.close()
            reopened = Memory(path, HashFixture())
            try:
                for key, instant, reference, text in (
                    (old, "2025-01-20T00:00:00Z", "toy:v1", "Use cabinet Cedar."),
                    (current, "2025-03-20T00:00:00Z", "toy:v2", "Use cabinet Birch."),
                ):
                    source = reopened.source(key, as_of=instant)
                    self.assertEqual(source["status"], "found")
                    self.assertEqual(source["sources"][0]["source_ref"], reference)
                    self.assertIn(text, source["sources"][0]["content"])
                self.assertEqual(reopened.source(old, as_of="2025-03-20T00:00:00Z")["status"], "not_found")
            finally:
                reopened.close()
