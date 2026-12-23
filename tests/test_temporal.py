import sys
import tempfile
import unittest
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from ulm_mcp.consolidator import consolidate
from ulm_mcp.encoder import HashFixture
from ulm_mcp.storage import Memory
from ulm_mcp.temporal import render, timestamp


class TemporalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Memory(Path(tmp.name), HashFixture())
        self.addCleanup(self.store.close)

    def record(self, decision, at="2026-01-01T00:00:00Z", *, key="deploy.prod", replaces=None,
               until=None, ref="ADR-7"):
        return self.store.record_decision(decision_key=key, decision=decision, rationale="Keep deploy policy explicit.",
            constraint="Review is required for deployment.", source_model="planner-fixture", source_ref=ref,
            valid_from=at, valid_until=until, replaces=replaces)["id"]

    def recall(self, query="deployment deploy policy explicit", **kwargs):
        return self.store.recall(query, 5, "dsl", 2000, **kwargs)["memories"]

    def test_exact_boundary_and_no_resurrection(self):
        old = self.record("Automatic deploy is allowed.")
        new = self.record("Automatic deploy is prohibited.", "2026-02-01T01:00:00+01:00", replaces=old,
                          until="2026-03-01T00:00:00Z", ref="ADR-8")
        self.store.associate(old, new, .99)
        before = self.recall(as_of="2026-01-31T23:59:59.999999Z")
        after = self.recall(as_of="2026-02-01T00:00:00Z")
        self.assertEqual([x["id"] for x in before], [old])
        self.assertEqual(before[0]["valid_until"], "2026-02-01T00:00:00Z")
        self.assertEqual([x["id"] for x in after], [new])
        self.assertEqual(after[0]["source_ref"], "ADR-8")
        self.assertIn("prohibited", after[0]["dsl"])
        self.assertFalse(self.recall(as_of="2026-03-01T00:00:00Z"))
        self.assertFalse(self.recall())
        with self.assertRaises(ValueError):
            self.store.export(old)

    def test_current_does_not_offer_future_policy_and_keeps_unversioned_notes(self):
        old = self.record("Manual deployment.")
        future = self.record("No deployment.", "2099-01-01T00:00:00Z", replaces=old)
        self.store.associate(old, future, .99)
        note = self.store.ingest("deployment deploy policy explicit", "legacy")["id"]
        self.assertEqual({x["id"] for x in self.recall()}, {old, note})
        self.assertEqual([x["id"] for x in self.recall(as_of="2099-02-01T00:00:00Z")], [future])

    def test_compare_and_swap_idempotence_and_scope(self):
        original = self.record("Deploy with manual approval.")
        self.assertEqual(self.record("Deploy with manual approval.", "2026-01-01T00:00:00+00:00"), original)
        updated = self.record("Deploy only with two reviewers.", "2026-02-01T00:00:00Z", replaces=original)
        with self.assertRaisesRegex(ValueError, "Conflicting"):
            self.record("Different source", "2026-02-01T00:00:00Z", replaces=original)
        with self.assertRaisesRegex(ValueError, "latest"):
            self.record("Stale proposer", "2026-03-01T00:00:00Z", replaces=original)
        with self.assertRaisesRegex(ValueError, "same decision"):
            self.record("Different key", "2026-03-01T00:00:00Z", replaces=updated, key="other.project")
        self.assertEqual(self.store.db.execute("SELECT COUNT(*) FROM node").fetchone()[0], 2)

    def test_protects_typed_decisions_from_expiry_worker(self):
        first = self.record("Deploy with manual approval.")
        self.store.db.execute("UPDATE node SET importance=.01,seen=0 WHERE id=?", (first,))
        self.assertNotIn(first, consolidate(self.store, apply_archive=True, now=2e9)["archived"])

    def test_pre_temporal_database_reopens_with_legacy_note(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            store = Memory(directory, HashFixture())
            key = store.ingest("Legacy recovery deployment rules.", "legacy")["id"]
            store.close()
            with sqlite3.connect(directory / "memory.sqlite3") as db:
                db.execute("DROP TABLE decision_version")
            upgraded = Memory(directory, HashFixture())
            try:
                self.assertEqual(upgraded.recall("Legacy recovery deployment", 1, "dsl")["memories"][0]["id"], key)
                self.assertEqual(upgraded.recall(
                    "Legacy recovery deployment", 1, "dsl", as_of="2026-01-01T00:00:00Z")["memories"], [])
            finally:
                upgraded.close()

    def test_timestamp_validation(self):
        self.assertEqual(render(timestamp("2026-01-01T01:00:00.001+01:00")), "2026-01-01T00:00:00.001000Z")
        for value in ("2026-01-01", "2026-01-01 02:00:00Z", "2026-01-01T00:00:00-00:00",
                      "2026-12-01T00:00:00+01:60", "0001-01-01T00:00:00+01:00"):
            with self.assertRaises(ValueError):
                timestamp(value)
        with self.assertRaises(ValueError):
            self.record("Deploy", until="2026-01-01T00:00:00Z")


class TemporalMCP(unittest.IsolatedAsyncioTestCase):
    async def test_hungarian_replacement_across_cli_restarts(self):
        with tempfile.TemporaryDirectory() as tmp:
            params = StdioServerParameters(command=sys.executable,
                args=["-m", "ulm_mcp.server", "--fixture-encoder", "--store", tmp])
            args = {"decision_key":"gmail.remote-images","decision":"Távoli képek automatikusan tölthetők be.",
                "rationale":"A levélképek kezelése az adatvédelmi szabály része.",
                "constraint":"A szabály a céges postaládára vonatkozik.","source_model":"planner",
                "source_ref":"ADR-11","valid_from":"2026-01-01T00:00:00Z"}
            async with stdio_client(params) as transport:
                async with ClientSession(*transport) as first:
                    await first.initialize()
                    baseline = await first.call_tool("memory_record_decision", args)
                    self.assertFalse(baseline.isError, baseline.content)
                    old = baseline.structuredContent["id"]
                    replacement = await first.call_tool("memory_record_decision", {**args, "replaces":old,
                        "decision":"Távoli képek automatikusan nem tölthetők be.",
                        "source_ref":"ADR-12","valid_from":"2026-02-01T00:00:00Z"})
                    self.assertFalse(replacement.isError, replacement.content)
            async with stdio_client(params) as transport:
                async with ClientSession(*transport) as other:
                    await other.initialize()
                    request = {"query":"Távoli képek automatikusan tölthetők be","limit":1}
                    current = await other.call_tool("memory_recall", request)
                    self.assertFalse(current.isError, current.content)
                    self.assertEqual(current.structuredContent["memories"][0]["source_ref"], "ADR-12")
                    self.assertIn("nem", current.structuredContent["memories"][0]["dsl"])
                    prior = await other.call_tool("memory_recall",{**request,"as_of":"2026-01-15T00:00:00Z"})
                    self.assertEqual(prior.structuredContent["memories"][0]["id"], old)
