"""Read-only retrieval uses committed WAL state without claiming the writer slot."""
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from ulm_mcp.encoder import HashFixture
from ulm_mcp.storage import Memory


class RecallWal(unittest.TestCase):
    def test_candidate_recall_does_not_wait_for_independent_writer(self):
        note = "Fictional wren orchard permit expires on Thursday"
        with TemporaryDirectory() as tmp:
            directory = Path(tmp) / "scratch"
            writer = Memory(directory, HashFixture())
            reader = Memory(directory, HashFixture())
            try:
                key = writer.ingest(note, "fixture")["id"]
                reader.db.execute("PRAGMA busy_timeout=0")
                reader.db.execute("PRAGMA query_only=ON")
                before = tuple(reader.db.execute(
                    "SELECT accesses,seen FROM node WHERE id=?", (key,)
                ).fetchone())

                def candidates():
                    return [item["id"] for item in
                            reader.recall(note, 3, "dsl", track_access=False)["memories"]]

                with writer.transaction(write=True):
                    writer.db.execute("UPDATE node SET archived=1 WHERE id=?", (key,))
                    writer._changed([key])
                    # Cold index sees committed data despite the uncommitted archival.
                    self.assertEqual(candidates(), [key])
                    self.assertEqual(tuple(reader.db.execute(
                        "SELECT accesses,seen FROM node WHERE id=?", (key,)
                    ).fetchone()), before)
                    reader.db.execute("PRAGMA query_only=OFF")
                    # Normal recall still requires the writer slot to track access.
                    with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
                        reader.recall(note, 3, "dsl")
                # The same reader and warm index now observe the committed revision.
                self.assertEqual(candidates(), [])
                self.assertEqual(tuple(reader.db.execute(
                    "SELECT accesses,seen FROM node WHERE id=?", (key,)
                ).fetchone()), before)
                self.assertFalse(reader.db.in_transaction)
                writer.restore(key)
                self.assertEqual(candidates(), [key])
                self.assertEqual([item["id"] for item in
                                  reader.recall(note, 3, "dsl")["memories"]], [key])
                self.assertEqual(reader.db.execute(
                    "SELECT accesses FROM node WHERE id=?", (key,)
                ).fetchone()[0], before[0] + 1)
            finally:
                reader.close()
                writer.close()

    def test_decision_replacement_mid_recall_never_mixes_revisions(self):
        query = "Fictional wren orchard permit review policy"
        first_date = "2026-01-01T00:00:00Z"
        replace_date = "2026-02-01T00:00:00Z"
        with TemporaryDirectory() as tmp:
            directory = Path(tmp) / "scratch"
            writer = Memory(directory, HashFixture())
            reader = Memory(directory, HashFixture())
            try:
                writer.db.execute("PRAGMA busy_timeout=0")

                def record(text, when, ref, replaces=None):
                    return writer.record_decision(
                        decision_key="orchard.permit", decision=text,
                        rationale=query, constraint="Use the current permit policy.",
                        source_model="fixture", source_ref=ref, valid_from=when,
                        replaces=replaces,
                    )["id"]

                old = record("Review takes 30 minutes.", first_date, "ADR-SYN-OLD")

                def recall(date):
                    return reader.recall(query, 5, "dsl", 2000, as_of=date,
                                         track_access=False)["memories"]

                cold_query = reader._query
                replacements = []

                def commit_after_sql_exclusions(*args, **kwargs):
                    self.assertTrue(reader.db.in_transaction)
                    replacements.append(record("Review takes 56 minutes.", replace_date,
                                               "ADR-SYN-NEW", replaces=old))
                    return cold_query(*args, **kwargs)

                # Commit after the first snapshot read, before vector-index lookup.
                reader._query = commit_after_sql_exclusions
                old_snapshot = recall(replace_date)
                reader._query = cold_query
                self.assertEqual(len(replacements), 1)
                self.assertEqual([(x["id"], x["source_ref"]) for x in old_snapshot],
                                 [(old, "ADR-SYN-OLD")])
                self.assertIn("30 minutes", old_snapshot[0]["dsl"])
                self.assertNotIn("valid_until", old_snapshot[0])

                current = recall(replace_date)
                self.assertEqual([(x["id"], x["source_ref"]) for x in current],
                                 [(replacements[0], "ADR-SYN-NEW")])
                self.assertIn("56 minutes", current[0]["dsl"])
                historical = recall(first_date)
                self.assertEqual([x["id"] for x in historical], [old])
                self.assertEqual(historical[0]["valid_until"], replace_date)
            finally:
                reader.close()
                writer.close()
