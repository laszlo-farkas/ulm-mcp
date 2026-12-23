import asyncio
from pathlib import Path
import sys
import tempfile
import unittest

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from ulm_mcp.encoder import HashFixture
from ulm_mcp.storage import Memory


class SourceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Memory(Path(temp.name), HashFixture())
        self.addCleanup(self.store.close)

    def test_english_index_original_source_and_facet(self):
        raw = "A Holdfény protokoll: ne állítsd le az ép lapokat."
        en = "scanned pages keep clean sheets running Moonlight"
        first = self.store.ingest(raw, "fixture", search_text_en=en, facets=["scan_policy"])["id"]
        second = self.store.ingest(en, "fixture", facets=["receipt_tax"])["id"]
        self.store.associate(first, second, .96)
        result = self.store.recall(en, 2, "dsl", 1800, required_facet="scan_policy")
        self.assertEqual([x["id"] for x in result["memories"]], [first])
        self.assertEqual(self.store.source(first)["sources"][0]["content"], raw)
        self.assertEqual(self.store.recall(en, 2, "dsl", 1800, required_facet="shipping_fee")["memories"], [])
        self.assertTrue(self.store.ingest(raw, "fixture", search_text_en=en, facets=["scan_policy"])["deduplicated"])
        with self.assertRaises(ValueError):
            self.store.ingest(raw, "fixture", search_text_en="something else", facets=["scan_policy"])

    def test_archived_and_large_source(self):
        key = self.store.ingest("á"*900, "fixture")["id"]
        self.assertEqual(self.store.source(key,max_bytes=256), {"status":"budget_limited","sources":[]})
        with self.store.transaction(write=True):
            self.store.db.execute("UPDATE node SET archived=1 WHERE id=?", (key,))
        self.assertEqual(self.store.source(key)["status"], "not_found")

    def test_conflict_pair_is_atomic_and_historical_is_explicit(self):
        def put(key, decision, facet):
            return self.store.record_decision(decision_key=key, decision=decision, rationale="reason",
                constraint="scope", source_ref="SYN:"+key, source_model="fixture",
                valid_from="2035-01-01T00:00:00Z", facets=[facet])["id"]
        a = put("registry.allow","registry auto sync allowed","sync_policy")
        b = put("registry.deny","registry auto sync prohibited","other")
        date = "2035-01-02T00:00:00Z"
        self.store.record_conflict(a,b,effective_from=date,source_ref="SYN:review")
        self.assertEqual(self.store.source(a)["status"], "not_found")
        res = self.store.source(a,as_of=date)
        self.assertEqual(res["status"], "conflict")
        self.assertEqual({x["id"] for x in res["sources"]}, {a,b})
        self.assertEqual(self.store.source(a,as_of=date,max_bytes=256)["status"], "conflict_withheld")
        recall = self.store.recall("registry auto sync allowed", 2,"dsl",2000,as_of=date,required_facet="sync_policy")
        self.assertEqual({x["id"] for x in recall["memories"]}, {a,b})


class MCPSourceTests(unittest.IsolatedAsyncioTestCase):
    async def test_source_discovery_and_roundtrip(self):
        with tempfile.TemporaryDirectory() as temp:
            params = StdioServerParameters(command=sys.executable,
                args=["-m","ulm_mcp.server","--fixture-encoder","--store",temp])
            async with stdio_client(params) as streams:
                async with ClientSession(*streams) as client:
                    await client.initialize()
                    self.assertIn("memory_get_source", [x.name for x in (await client.list_tools()).tools])
                    original = "A Holdfény az eredeti név."
                    async def call(tool, args):
                        result = await client.call_tool(tool,args)
                        self.assertFalse(result.isError, result.content)
                        return result.structuredContent
                    key=(await call("memory_ingest",{"content":original,"search_text_en":"Moonlight is its original name",
                          "source_model":"fixture","facets":["protocol_name"]}))["id"]
                    got=await call("memory_recall",{"query":"Moonlight is its original name",
                                   "required_facet":"protocol_name","max_tokens_budget":1000})
                    self.assertEqual(got["memories"][0]["id"],key)
                    self.assertEqual((await call("memory_get_source",{"id":key}))["sources"][0]["content"],original)
