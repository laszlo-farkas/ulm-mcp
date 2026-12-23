from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from ulm_mcp.consolidator import DAY, archive_selected, preview_page
from ulm_mcp.encoder import HashFixture
from ulm_mcp.storage import Memory


class SelectedArchive(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name) / "scratch"
        self.store = Memory(self.directory, HashFixture())
        self.addCleanup(self.store.close)
        self.a = self.store.ingest("Obsolete fictional harbor map", "test", .2)["id"]
        self.b = self.store.ingest("Other fictional dock timetable", "test", .2)["id"]
        self.now = 200 * DAY
        with self.store.transaction(write=True):
            self.store.db.execute("UPDATE node SET seen=1")

    def revision(self):
        return int(self.store.db.execute("SELECT v FROM meta WHERE k='revision'").fetchone()[0])

    def test_selected_only_records_revision_and_preserves_rows(self):
        revision = self.revision()
        result = archive_selected(self.store, [self.a], now=self.now)
        self.assertEqual(result["archived"], [self.a])
        self.assertEqual(self.revision(), revision + 1)
        self.assertEqual(preview_page(self.store, now=self.now)["archive_candidates"], [self.b])
        self.assertEqual(self.store.db.execute("SELECT COUNT(*) FROM node").fetchone()[0], 2)
        self.assertEqual(archive_selected(self.store, [self.a], now=self.now)["status"], "review_required")
        self.assertEqual(self.revision(), revision + 1)

    def test_second_writer_protects_item_after_preview(self):
        self.assertEqual(set(preview_page(self.store, now=self.now)["archive_candidates"]), {self.a, self.b})
        writer = Memory(self.directory, HashFixture())
        try:
            d = writer.record_decision(
                decision_key="dock", decision="Use the east dock.", rationale="Backup.",
                constraint="Tide limit.", source_model="planner", source_ref="toy",
                valid_from="2025-01-01T00:00:00Z",
            )["id"]
            writer.associate(d, self.b, .9)
        finally:
            writer.close()
        revision = self.revision()
        result = archive_selected(self.store, [self.a, self.b], now=self.now)
        self.assertEqual(result, {"status": "review_required", "archived": [], "not_eligible": [self.b]})
        self.assertEqual(self.revision(), revision)
        self.assertEqual(self.store.db.execute("SELECT sum(archived) FROM node").fetchone()[0], 0)

    def test_unavailable_recent_and_invalid_selections_do_not_archive(self):
        missing = str(uuid4())
        with self.store.transaction(write=True):
            self.store.db.execute("UPDATE node SET seen=? WHERE id=?", (self.now - DAY, self.b))
        result = archive_selected(self.store, [self.a, missing, self.b], now=self.now)
        self.assertEqual(result["not_eligible"], [missing, self.b])
        for batch in ([], [self.a, self.a], ["arbitrary"], [self.a] * 257, self.a):
            with self.subTest(batch_size=len(batch)), self.assertRaises(ValueError):
                archive_selected(self.store, batch, now=self.now)
        self.assertEqual(self.store.db.execute("SELECT sum(archived) FROM node").fetchone()[0], 0)

    def test_revision_checked_after_other_writer_and_batch_requires_fresh_review(self):
        from scripts.archive_review import consistent_review
        reviewed = consistent_review(self.store.db, now=self.now)
        self.assertIn(self.a, reviewed["archive_candidates"])
        writer = Memory(self.directory, HashFixture())
        try:
            writer.ingest("New fictional harbor crane schedule", "test", .5)
        finally:
            writer.close()
        changed = self.revision()
        self.assertGreater(changed, reviewed["revision"])
        stale = archive_selected(self.store, [self.a], now=self.now,
                                 expected_revision=reviewed["revision"])
        self.assertEqual(stale, {"status": "review_stale", "archived": [], "revision": changed})
        self.assertEqual(self.revision(), changed)
        fresh = consistent_review(self.store.db, now=self.now)
        self.assertEqual(archive_selected(self.store, [self.a], now=self.now,
                         expected_revision=fresh["revision"])["archived"], [self.a])

    def test_matching_revision_does_not_skip_live_eligibility(self):
        reviewed = self.revision()
        # A note can be looked up after review without a vector revision change.
        with self.store.transaction(write=True):
            self.store.db.execute("UPDATE node SET seen=? WHERE id=?", (self.now, self.b))
        self.assertEqual(self.revision(), reviewed)
        result = archive_selected(self.store, [self.a, self.b], now=self.now,
                                  expected_revision=reviewed)
        self.assertEqual(result["not_eligible"], [self.b])
        self.assertEqual(self.store.db.execute("SELECT sum(archived) FROM node").fetchone()[0], 0)
        for invalid in (False, -1, 2**63, 1.0, "0"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                archive_selected(self.store, [self.a], now=self.now, expected_revision=invalid)

    def test_reviewed_archive_and_restore_update_warm_second_reader(self):
        from scripts.archive_review import consistent_review

        query = "Obsolete fictional harbor map"
        decision = self.store.record_decision(
            decision_key="dock", decision="Use the east dock.", rationale="Backup.",
            constraint="Tide limit.", source_model="planner", source_ref="toy",
            valid_from="2025-01-01T00:00:00Z",
        )["id"]
        self.store.associate(decision, self.b, .9)
        reader = Memory(self.directory, HashFixture())
        self.addCleanup(reader.close)
        archived_original = reader.source(self.a)
        archived_vector = reader.export(self.a)
        retained_original = reader.source(decision)
        evidence_original = reader.source(self.b)
        self.assertEqual(reader.recall(query, 1, "dsl")["memories"][0]["id"], self.a)
        # Re-age disposable fixtures after the warm reader's counted recall.
        with self.store.transaction(write=True):
            self.store.db.execute("UPDATE node SET seen=1 WHERE id IN (?,?)", (self.a, self.b))
        review = consistent_review(self.store.db, now=self.now)
        self.assertEqual(review["archive_candidates"], [self.a])
        self.assertEqual(review["retained_decision_evidence"], [self.b])
        result = archive_selected(self.store, [self.a], expected_revision=review["revision"], now=self.now)
        self.assertEqual(result["archived"], [self.a])
        archived_revision = self.revision()
        self.assertEqual(archived_revision, review["revision"] + 1)

        self.assertEqual(reader.source(self.a)["status"], "not_found")
        with self.assertRaises(ValueError):
            reader.export(self.a)
        self.assertNotIn(self.a, [x["id"] for x in reader.recall(query, 5, "dsl")["memories"]])
        self.assertEqual(reader.revision, archived_revision)
        self.assertEqual(reader.source(decision), retained_original)
        self.assertEqual(reader.source(self.b), evidence_original)

        self.assertEqual(self.store.restore(self.a), {"restored": True})
        self.assertEqual(reader.source(self.a), archived_original)
        self.assertEqual(reader.export(self.a), archived_vector)
        self.assertEqual(reader.recall(query, 1, "dsl")["memories"][0]["id"], self.a)
        self.assertEqual(reader.revision, archived_revision + 1)
        self.assertEqual(self.store.restore(self.a), {"restored": False})
        self.assertEqual(self.revision(), archived_revision + 1)
        self.assertEqual(reader.source(decision), retained_original)
        self.assertEqual(reader.source(self.b), evidence_original)

    def test_revision_write_failure_rolls_back_archive(self):
        revision = self.revision()
        with patch.object(self.store, "_changed", side_effect=RuntimeError("test rollback")):
            with self.assertRaises(RuntimeError):
                archive_selected(self.store, [self.a], now=self.now)
        self.assertEqual(self.revision(), revision)
        self.assertEqual(self.store.db.execute("SELECT sum(archived) FROM node").fetchone()[0], 0)

    def test_scoped_review_rejects_an_identical_copy_and_reopened_connection(self):
        from ulm_mcp.consolidator import archive_reviewed_page, prepare_local_archive_review
        review = prepare_local_archive_review(self.store, now=self.now)
        other = Memory(self.directory, HashFixture())
        self.addCleanup(other.close)
        copied = Memory(self.directory.parent / "copied", HashFixture())
        self.addCleanup(copied.close)
        self.store.db.backup(copied.db)
        self.assertIn(self.a, review.archive_candidates)
        for connection in [other, copied]:
            self.assertEqual(archive_reviewed_page(connection, review, [self.a], now=self.now),
                             {"status": "review_scope_mismatch", "archived": []})
            self.assertEqual(connection.db.execute("SELECT sum(archived) FROM node").fetchone()[0], 0)
        self.assertEqual(archive_reviewed_page(self.store, review, [self.a], now=self.now)["archived"], [self.a])
        self.assertEqual(archive_reviewed_page(self.store, review, [self.a], now=self.now)["status"], "review_stale")
        self.assertEqual(copied.db.execute("SELECT sum(archived) FROM node").fetchone()[0], 0)

    def test_scoped_review_cannot_add_later_eligible_note_or_apply_past_deadline(self):
        from ulm_mcp.consolidator import archive_reviewed_page, prepare_local_archive_review
        with self.store.transaction(write=True):
            self.store.db.execute("UPDATE node SET seen=? WHERE id=?", (self.now - DAY, self.b))
        revision = self.revision()
        with patch("ulm_mcp.consolidator.time.monotonic", return_value=80):
            review = prepare_local_archive_review(self.store, now=self.now)
        self.assertNotIn(self.b, review.archive_candidates)
        much_later = self.now + 180 * DAY
        with patch("ulm_mcp.consolidator.time.monotonic", return_value=90):
            self.assertEqual(archive_reviewed_page(self.store, review, [self.a, self.b], now=much_later),
                             {"status": "selection_not_reviewed", "archived": []})
            with self.assertRaises(ValueError):
                archive_reviewed_page(self.store, review, [self.a, self.a], now=much_later)
        with patch("ulm_mcp.consolidator.time.monotonic", return_value=680):
            self.assertEqual(archive_reviewed_page(self.store, review, [self.a], now=much_later),
                             {"status": "review_expired", "archived": []})
        self.assertEqual(self.revision(), revision)
        self.assertEqual(self.store.db.execute("SELECT sum(archived) FROM node").fetchone()[0], 0)

    def test_scoped_pages_cannot_share_candidates_or_survive_archive(self):
        from ulm_mcp.consolidator import archive_reviewed_page, prepare_local_archive_review

        with patch("ulm_mcp.consolidator.PAGE_SIZE", 1):
            first = prepare_local_archive_review(self.store, now=self.now)
            second = prepare_local_archive_review(self.store, after_id=first.next_after_id, now=self.now)
            left, right = sorted((self.a, self.b))
            self.assertEqual(first.archive_candidates, (left,))
            self.assertEqual(second.archive_candidates, (right,))
            self.assertEqual(second.revision, first.revision)
            self.assertEqual(archive_reviewed_page(self.store, first, [right], now=self.now)["status"],
                             "selection_not_reviewed")
            self.assertEqual(archive_reviewed_page(self.store, first, [left], now=self.now)["archived"],
                             [left])
            self.assertEqual(archive_reviewed_page(self.store, second, [right], now=self.now)["status"],
                             "review_stale")
            fresh = prepare_local_archive_review(self.store, now=self.now)
            self.assertEqual(fresh.archive_candidates, (right,))
            self.assertEqual(archive_reviewed_page(self.store, fresh, [right], now=self.now)["archived"],
                             [right])

    def test_scoped_review_expiry_is_checked_again_inside_write_transaction(self):
        from ulm_mcp.consolidator import archive_reviewed_page, prepare_local_archive_review
        ticks = iter((659, 660))

        def in_transaction():
            # The first check is outside the write transaction, the second is inside.
            current = next(ticks)
            self.assertEqual(self.store.db.in_transaction, current == 660)
            return current

        with patch("ulm_mcp.consolidator.time.monotonic", return_value=60):
            review = prepare_local_archive_review(self.store, now=self.now)
        with patch("ulm_mcp.consolidator.time.monotonic", side_effect=in_transaction):
            self.assertEqual(archive_reviewed_page(self.store, review, [self.a], now=self.now),
                             {"status": "review_expired", "archived": []})
        self.assertEqual(self.revision(), review.revision)
        self.assertEqual(self.store.db.execute("SELECT sum(archived) FROM node").fetchone()[0], 0)

    def test_scoped_review_survives_rolled_back_writer_then_archives_only_selection(self):
        from ulm_mcp.consolidator import archive_reviewed_page, prepare_local_archive_review

        review = prepare_local_archive_review(self.store, now=self.now)
        self.assertEqual(set(review.archive_candidates), {self.a, self.b})
        writer = Memory(self.directory, HashFixture())
        self.addCleanup(writer.close)
        with self.assertRaisesRegex(RuntimeError, "simulate failed background write"):
            with writer.transaction(write=True):
                writer.db.execute("UPDATE node SET seen=? WHERE id=?", (self.now, self.a))
                writer.db.execute("UPDATE meta SET v=? WHERE k='revision'", (review.revision + 1,))
                self.assertEqual(self.revision(), review.revision)
                self.assertEqual(preview_page(self.store, now=self.now)["archive_candidates"],
                                 list(review.archive_candidates))
                raise RuntimeError("simulate failed background write")

        self.assertEqual(self.revision(), review.revision)
        self.assertEqual(archive_reviewed_page(self.store, review, [self.a], now=self.now)["archived"],
                         [self.a])
        self.assertEqual(self.revision(), review.revision + 1)
        self.assertEqual(preview_page(writer, now=self.now)["archive_candidates"], [self.b])

    def test_scoped_review_rechecks_a_real_second_client_recall(self):
        from ulm_mcp.consolidator import archive_reviewed_page, prepare_local_archive_review

        review = prepare_local_archive_review(self.store, now=self.now)
        self.assertEqual(set(review.archive_candidates), {self.a, self.b})
        reader = Memory(self.directory, HashFixture())
        self.addCleanup(reader.close)
        hit = reader.recall("Obsolete fictional harbor map", 1, "dsl")
        self.assertEqual(hit["memories"][0]["id"], self.a)
        self.assertEqual(self.revision(), review.revision)
        refused = archive_reviewed_page(self.store, review, [self.a, self.b], now=self.now)
        self.assertEqual(refused, {"status": "review_required", "archived": [], "not_eligible": [self.a]})
        self.assertEqual(self.revision(), review.revision)
        self.assertEqual(self.store.source(self.a)["status"], "found")
        self.assertEqual(self.store.source(self.b)["status"], "found")

        fresh = prepare_local_archive_review(self.store, now=self.now)
        self.assertEqual(fresh.archive_candidates, (self.b,))
        self.assertEqual(archive_reviewed_page(self.store, fresh, [self.b], now=self.now)["archived"],
                         [self.b])
        self.assertEqual(reader.source(self.a)["status"], "found")
        self.assertEqual(reader.source(self.b)["status"], "not_found")
