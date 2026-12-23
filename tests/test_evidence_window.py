"""Verification must not return a decision with an outdated validity window."""
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ulm_mcp.encoder import HashFixture
from ulm_mcp.evidence import verified_recall
from ulm_mcp.storage import Memory


class EvidenceWindow(unittest.TestCase):
    def test_scheduled_replacement_during_verification_withholds_stale_window(self):
        day = "2026-02-01T00:00:00Z"
        replacement_day = "2026-03-01T00:00:00Z"
        query = "Fictional wren orchard permit review policy"
        with TemporaryDirectory() as tmp:
            directory = Path(tmp) / "scratch"
            writer = Memory(directory, HashFixture())
            reader = Memory(directory, HashFixture())
            try:
                def record(text, when, ref, replaces=None):
                    return writer.record_decision(
                        decision_key="orchard.permit", decision=text,
                        rationale=query, constraint="Use the current permit policy.",
                        source_model="fixture", source_ref=ref, valid_from=when,
                        replaces=replaces,
                    )["id"]

                first = record("Review takes 30 minutes.", "2026-01-01T00:00:00Z", "ADR-OLD")

                def recall(as_of):
                    return reader.recall(query, 5, "dsl", 1800, as_of=as_of, track_access=False)

                def choose(q, candidates):
                    return {"route": "answerable", "id": "n0"}

                def commit_during_verify(q, candidates):
                    self.assertIn("30 minutes", candidates["n0"])
                    record("Review takes 56 minutes.", replacement_day, "ADR-NEW", replaces=first)
                    return choose(q, candidates)

                before = recall(day)
                self.assertEqual([x["id"] for x in before["memories"]], [first])
                self.assertNotIn("valid_until", before["memories"][0])
                stale = verified_recall(reader, query, before, 1800, commit_during_verify, as_of=day)
                self.assertEqual(stale["verification"], "record_changed")
                self.assertEqual(stale["memories"], [])

                public = reader.source(first, as_of=day)["sources"][0]
                self.assertNotIn("valid_until", public)
                self.assertNotIn("valid_from", public)
                fresh = verified_recall(reader, query, recall(day), 1800, choose, as_of=day)
                self.assertEqual(fresh["verification"], "answerable")
                self.assertEqual(fresh["memories"][0]["id"], first)
                self.assertEqual(fresh["memories"][0]["valid_until"], replacement_day)
                current = verified_recall(reader, query, recall(replacement_day), 1800,
                                          choose, as_of=replacement_day)
                self.assertEqual(current["memories"][0]["source_ref"], "ADR-NEW")
                self.assertIn("56 minutes", current["memories"][0]["dsl"])
            finally:
                reader.close()
                writer.close()

    def test_new_conflict_during_verification_is_explicit_and_never_partial(self):
        day = "2026-02-01T00:00:00Z"
        conflict_day = "2026-03-01T00:00:00Z"
        query = "Fictional wren orchard permit review policy"
        with TemporaryDirectory() as tmp:
            directory = Path(tmp) / "scratch"
            with (closing(Memory(directory, HashFixture())) as writer,
                  closing(Memory(directory, HashFixture())) as reader):
                first = writer.record_decision(
                    decision_key="orchard.permit", decision="Review takes 30 minutes.",
                    rationale=query, constraint="Use the current permit policy.",
                    source_model="fixture", source_ref="ADR-OLD", valid_from=day,
                )["id"]

                def recall(as_of, limit=5):
                    return reader.recall(query, limit, "dsl", 2400, as_of=as_of, track_access=False)

                def choose(q, candidates):
                    return {"route": "answerable", "id": "n0"}

                def write_conflict(q, candidates):
                    self.assertIn("30 minutes", candidates["n0"])
                    second = writer.record_decision(
                        decision_key="orchard.safety", decision="Review takes 56 minutes.",
                        rationale=query, constraint="Use the current safety policy.",
                        source_model="fixture", source_ref="ADR-SAFETY", valid_from=day,
                    )["id"]
                    writer.record_conflict(first, second, effective_from=conflict_day,
                                           source_ref="REVIEW-12")
                    return choose(q, candidates)

                in_flight = recall(conflict_day)
                stale = verified_recall(reader, query, in_flight, 2400, write_conflict,
                                        as_of=conflict_day)
                self.assertEqual(stale["verification"], "conflict_withheld")
                self.assertTrue(stale["conflicts_omitted"])
                self.assertFalse(stale["budget_limited"])
                self.assertEqual(stale["memories"], [])
                self.assertNotIn("conflicts", stale)
                self.assertNotIn(first, str(stale))

                def no_call(*args):
                    self.fail("An unresolved conflict must not be sent to the verifier.")

                fresh = verified_recall(reader, query, recall(conflict_day), 2400, no_call,
                                        as_of=conflict_day)
                self.assertEqual(fresh["verification"], "conflict_requires_review")
                self.assertEqual({row["source_ref"] for row in fresh["memories"]},
                                 {"ADR-OLD", "ADR-SAFETY"})
                small = verified_recall(reader, query, recall(conflict_day, limit=1),
                                        2400, no_call, as_of=conflict_day)
                self.assertEqual(small["verification"], "conflict_withheld")
                self.assertEqual(small["memories"], [])
                historical = verified_recall(reader, query, recall(day), 2400, choose, as_of=day)
                self.assertEqual(historical["verification"], "answerable")

    def test_conflict_between_search_and_first_source_read_skips_verifier(self):
        day = "2026-03-01T00:00:00Z"
        query = "Fictional wren orchard permit review policy"
        with TemporaryDirectory() as tmp:
            directory = Path(tmp) / "scratch"
            with (closing(Memory(directory, HashFixture())) as writer,
                  closing(Memory(directory, HashFixture())) as reader):
                def record(key, value):
                    return writer.record_decision(
                        decision_key=key, decision=f"Review takes {value} minutes.",
                        rationale=query, constraint="Use the current permit policy.",
                        source_model="fixture", source_ref=f"ADR-{value}", valid_from=day,
                    )["id"]

                first = record("orchard.permit", 30)
                before = reader.recall(query, 5, "dsl", 1800, as_of=day, track_access=False)
                self.assertEqual([x["id"] for x in before["memories"]], [first])
                second = record("orchard.safety", 56)
                writer.record_conflict(first, second, effective_from=day, source_ref="REVIEW-12")

                def no_call(*args):
                    self.fail("Conflicting evidence must not reach the verifier.")

                result = verified_recall(reader, query, before, 1800, no_call, as_of=day)
                self.assertEqual(result["verification"], "conflict_withheld")
                self.assertTrue(result["conflicts_omitted"])
                self.assertFalse(result["budget_limited"])
                self.assertEqual(result["memories"], [])
                self.assertNotIn("conflicts", result)
                self.assertNotIn(first, str(result))
                self.assertNotIn(second, str(result))

                refreshed = reader.recall(query, 5, "dsl", 1800, as_of=day, track_access=False)
                review = verified_recall(reader, query, refreshed, 1800, no_call, as_of=day)
                self.assertEqual(review["verification"], "conflict_requires_review")
                self.assertEqual({x["id"] for x in review["memories"]}, {first, second})

    def test_decision_window_changed_before_verification_skips_model_call(self):
        day = "2026-02-01T00:00:00Z"
        cutoff = "2026-03-01T00:00:00Z"
        query = "Fictional wren orchard permit review policy"
        with TemporaryDirectory() as tmp:
            directory = Path(tmp) / "scratch"
            with (closing(Memory(directory, HashFixture())) as writer,
                  closing(Memory(directory, HashFixture())) as reader):
                def record(value, ref, when, previous=None):
                    return writer.record_decision(
                        decision_key="orchard.permit", decision=f"Review takes {value} minutes.",
                        rationale=query, constraint="Use the current permit policy.",
                        source_model="fixture", source_ref=ref, valid_from=when, replaces=previous,
                    )["id"]

                first = record(30, "ADR-OLD", "2026-01-01T00:00:00Z")

                def recall():
                    return reader.recall(query, 5, "dsl", 1800, as_of=day, track_access=False)

                old = recall()
                record(56, "ADR-NEW", cutoff, first)

                def no_call(*args):
                    self.fail("An already stale decision must not be sent to the verifier.")

                stale = verified_recall(reader, query, old, 1800, no_call, as_of=day)
                self.assertEqual(stale["verification"], "record_changed")
                self.assertEqual(stale["memories"], [])
                self.assertFalse(stale["conflicts_omitted"])
                self.assertFalse(stale["budget_limited"])

                fresh = verified_recall(reader, query, recall(), 1800,
                                        lambda *args: {"route": "answerable", "id": "n0"},
                                        as_of=day)
                self.assertEqual(fresh["verification"], "answerable")
                chosen, = fresh["memories"]
                self.assertEqual((chosen["id"], chosen["valid_until"]), (first, cutoff))
