import tempfile
import unittest
from pathlib import Path

from ulm_mcp.consolidator import DAY, consolidate
from ulm_mcp.encoder import HashFixture
from ulm_mcp.storage import Memory


class DecisionEvidenceTests(unittest.TestCase):
    def test_strong_evidence_for_historical_decision_remains_available(self):
        with tempfile.TemporaryDirectory() as root:
            content = "Legacy exception: a rehearsal requires two approvals."
            with_store = Memory(Path(root), HashFixture())
            try:
                first = with_store.record_decision(
                    decision_key="launch.approvals", decision="Normally four approvals.",
                    rationale="Ensure review.", constraint="Exception tracked separately.",
                    source_model="planner", source_ref="ADR-10",
                    valid_from="2025-01-01T00:00:00Z",
                )["id"]
                latest = with_store.record_decision(
                    decision_key="launch.approvals", decision="Normally three approvals.",
                    rationale="Smaller team.", constraint="Rehearsal no longer applies.",
                    source_model="planner", source_ref="ADR-11",
                    valid_from="2025-05-01T00:00:00Z", replaces=first,
                )["id"]
                attached = with_store.ingest(content, "review", .1)["id"]
                weak = with_store.ingest("Unused garden receipt.", "fixture", .1)["id"]
                with_store.associate(first, attached, .65)
                with_store.associate(latest, weak, .649)
                with with_store.transaction(write=True):
                    with_store.db.execute("UPDATE node SET seen=10")
                preview = consolidate(with_store, now=200*DAY)
                self.assertEqual(preview["retained_decision_evidence"], [attached])
                self.assertEqual(preview["archive_candidates"], [weak])
                self.assertEqual(preview["archived"], [])
                apply = consolidate(with_store, apply_archive=True, now=200*DAY)
                self.assertEqual(apply["archived"], [weak])
                self.assertEqual(apply["permanently_deleted"], 0)
                self.assertNotIn(first,apply["archive_candidates"])
                self.assertNotIn(latest,apply["archive_candidates"])
            finally:
                with_store.close()
            reopened = Memory(Path(root), HashFixture())
            try:
                self.assertEqual(reopened.source(attached)["sources"][0]["content"], content)
                self.assertEqual(reopened.source(weak)["status"], "not_found")
                self.assertTrue(reopened.restore(weak)["restored"])
                self.assertEqual(reopened.source(weak)["sources"][0]["content"], "Unused garden receipt.")
                historical = reopened.source(first, as_of="2025-01-15T00:00:00Z")
                self.assertIn("four approvals", historical["sources"][0]["content"])
                self.assertEqual(reopened.source(first)["status"], "not_found")
            finally:
                reopened.close()
