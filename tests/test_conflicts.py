import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from ulm_mcp.encoder import HashFixture
from ulm_mcp.storage import Memory


class ConflictTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Memory(Path(tmp.name), HashFixture())
        self.addCleanup(self.store.close)

    def record(self, key, decision, at="2026-01-01T00:00:00Z", replaces=None):
        return self.store.record_decision(decision_key=key, decision=decision, rationale="Independent policy record.",
            constraint="Applies to internal users.", source_model="planner-fixture", source_ref="ADR-7",
            valid_from=at, replaces=replaces)["id"]

    def link(self, first, second, at="2026-02-01T00:00:00Z", ref="REVIEW-12"):
        return self.store.record_conflict(first, second, effective_from=at, source_ref=ref)

    def recall(self, at=None, limit=3, budget=4000, mode="dsl"):
        return self.store.recall("levélképek távoli képek automatikusan tölthetők be", limit, mode, budget, as_of=at)

    def test_explicit_assertion_is_temporal_and_does_not_transfer_to_new_version(self):
        first = self.record("gmail.media", "A levélképek távoli képei automatikusan tölthetők be.")
        second = self.record("privacy.media", "External origin must never be contacted.")
        self.assertFalse(self.link(first, second)["deduplicated"])
        self.assertTrue(self.link(second, first, "2026-02-01T01:00:00+01:00")["deduplicated"])
        with self.assertRaisesRegex(ValueError, "Different evidence"):
            self.link(first, second, ref="OTHER")
        before = self.recall("2026-01-31T23:59:59.999999Z")
        self.assertNotIn("conflicts", before)
        both = self.recall("2026-02-01T00:00:00Z")
        self.assertEqual({item["id"] for item in both["memories"]}, {first,second})
        self.assertEqual(both["conflicts"],
            [{"ids": sorted([first,second]), "source_ref":"REVIEW-12", "effective_from":"2026-02-01T00:00:00Z"}])
        self.assertEqual(both["memories"][1]["via"], "conflict")
        replacement = self.record("privacy.media", "External origin is allowed with manual approval.",
                                  "2026-03-01T00:00:00Z", replaces=second)
        self.assertNotIn("conflicts", self.recall("2026-03-01T00:00:00Z"))
        self.assertNotIn(second, {x["id"] for x in self.recall()["memories"]})
        with self.assertRaisesRegex(ValueError, "different keys"):
            self.link(second, replacement, "2026-03-01T00:00:00Z")
        third = self.record("privacy.other", "Repeat the audit.")
        with self.assertRaisesRegex(ValueError, "must be effective"):
            self.link(second, third, "2026-03-01T00:00:00Z")
        plain = self.store.ingest("Chat message", "other")["id"]
        with self.assertRaisesRegex(ValueError, "typed decisions"):
            self.link(first, plain)

    def test_transitive_group_is_never_partial_and_only_delivered_items_count(self):
        a = self.record("a.media", "Távoli levélképek: a képek automatikusan tölthetők be.")
        b = self.record("b.media", "No external fetch.")
        c = self.record("c.media", "Require a manual review before any image requests.")
        self.link(a,b)
        self.link(b,c,ref="REVIEW-20")
        small = self.recall(limit=2)
        self.assertTrue(small["conflicts_omitted"])
        self.assertEqual(small["memories"], [])
        limited = self.recall(budget=300)
        self.assertTrue(limited["conflicts_omitted"])
        self.assertTrue(limited["budget_limited"])
        self.assertEqual(limited["memories"], [])
        self.assertLessEqual(len(json.dumps(limited,ensure_ascii=False,separators=(",",":")).encode()),300)
        self.assertEqual([x[0] for x in self.store.db.execute("SELECT accesses FROM node")], [1,1,1])
        for mode in ("dsl","latent","hybrid"):
            full = self.recall(mode=mode)
            self.assertEqual({x["id"] for x in full["memories"]}, {a,b,c})
            self.assertEqual(len(full["conflicts"]), 2)
            self.assertFalse(full["conflicts_omitted"])
        self.assertEqual([x[0] for x in self.store.db.execute("SELECT accesses FROM node")], [4,4,4])


class CompetingDecisionWriters(unittest.IsolatedAsyncioTestCase):
    async def test_exactly_one_success_across_stdio_processes(self):
        with tempfile.TemporaryDirectory() as tmp:
            params = StdioServerParameters(command=sys.executable,
                args=["-m", "ulm_mcp.server", "--fixture-encoder", "--store", tmp])
            args = {"decision_key":"sync.policy","decision":"Manual sync only.",
                    "rationale":"Keep sync deterministic.","constraint":"Applies to test accounts.",
                    "source_model":"fixture","source_ref":"ADR-11","valid_from":"2026-01-01T00:00:00Z"}
            async with stdio_client(params) as one_transport, stdio_client(params) as two_transport:
                async with ClientSession(*one_transport) as one, ClientSession(*two_transport) as two:
                    await asyncio.gather(one.initialize(), two.initialize())
                    original = await one.call_tool("memory_record_decision", args)
                    self.assertFalse(original.isError)
                    old = original.structuredContent["id"]
                    outcomes = await asyncio.gather(
                        one.call_tool("memory_record_decision", {**args,"replaces":old,
                            "decision":"Manual sync allowed.","valid_from":"2026-02-01T00:00:00Z"}),
                        two.call_tool("memory_record_decision", {**args,"replaces":old,
                            "decision":"Manual sync prohibited.","valid_from":"2026-03-01T00:00:00Z"}))
                    winners = [x.structuredContent["id"] for x in outcomes if not x.isError]
                    self.assertEqual(len(winners),1)
                    self.assertEqual((await two.call_tool("memory_recall", {"query":"manual sync test accounts",
                        "limit":2,"max_tokens_budget":1500})).structuredContent["memories"][0]["id"], winners[0])
                    second = await two.call_tool("memory_record_decision", {**args,"decision_key":"legal.sync",
                        "decision":"Sync is not regulated by the manuals."})
                    linked = await one.call_tool("memory_record_conflict", {"first":winners[0],
                        "second":second.structuredContent["id"], "source_ref":"TKT-03",
                        "effective_from":"2026-04-01T00:00:00Z"})
                    self.assertFalse(linked.isError, linked.content)
                    shown = await two.call_tool("memory_recall", {"query":"manual sync test accounts",
                        "limit":2,"max_tokens_budget":2000})
                    self.assertEqual(shown.structuredContent["conflicts"][0]["source_ref"],"TKT-03")
