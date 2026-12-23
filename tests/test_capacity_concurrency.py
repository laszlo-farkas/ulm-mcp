"""Last-slot admission remains atomic across independent store connections."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest

from ulm_mcp.encoder import HashFixture
from ulm_mcp.storage import Memory, ROW_CAP, VECTOR


class CapacityConcurrency(unittest.TestCase):
    def test_two_writers_contend_for_one_real_slot(self):
        barrier = threading.Barrier(2, timeout=5)

        class ContendingEncoder(HashFixture):
            def encode(self, text, *, query=False):
                barrier.wait()
                return super().encode(text, query=query)

        notes = ("Fictional wren orchard runner", "Fictional pebble meadow runner")
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "scratch"
            first, second = [Memory(path, ContendingEncoder()) for _ in notes]
            try:
                with first.transaction(write=True):
                    first.db.executemany("INSERT INTO node VALUES(?,?,?,?,?,?,?,?,?,?)", (
                        (f"fictional-id-{i}", f"fictional-fingerprint-{i}", "Fixture",
                         "test", .2, 1, 1, 1, bytes(VECTOR.size), 1)
                        for i in range(ROW_CAP - 1)
                    ))

                def attempt(store, note):
                    try:
                        result = store.ingest(note, "fixture", facets=["synthetic"])
                    except ValueError as error:
                        if str(error) != "Local prototype capacity reached":
                            raise
                        return note, None
                    return note, result["id"]

                with ThreadPoolExecutor(max_workers=2) as pool:
                    futures = [pool.submit(attempt, store, note)
                               for store, note in zip((first, second), notes)]
                    outcome = [task.result(timeout=15) for task in futures]
                success = [(note, key) for note, key in outcome if key is not None]
                self.assertEqual(len(success), 1)
            finally:
                first.close()
                second.close()

            reader = Memory(path, HashFixture())
            try:
                note, key = success[0]
                self.assertEqual(reader.source(key)["sources"][0]["content"], note)
                self.assertEqual(reader.db.execute("SELECT COUNT(*) FROM node").fetchone()[0], ROW_CAP)
                self.assertEqual([tuple(r) for r in reader.db.execute("SELECT id,facet FROM retrieval_facet")],
                                 [(key, "synthetic")])
                self.assertEqual([tuple(r) for r in reader.db.execute("SELECT rev,id FROM changed")],
                                 [(1, key)])
                self.assertEqual(reader.db.execute("PRAGMA quick_check").fetchone()[0], "ok")
            finally:
                reader.close()
