import base64
import json
import struct
import tempfile
import unittest
from pathlib import Path
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from pydantic import AnyUrl

from ulm_mcp.consolidator import DAY, consolidate
from ulm_mcp.encoder import HashFixture
from ulm_mcp.storage import Memory


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name) / "memory"
        self.store = Memory(self.directory, HashFixture())
        self.addCleanup(self.store.close)

    def test_isolation_and_cross_process_visibility(self):
        other = Memory(self.directory, HashFixture())
        self.addCleanup(other.close)
        distinct = Memory(self.directory.parent / "another", HashFixture())
        self.addCleanup(distinct.close)
        self.assertFalse(other.recall("database", 3, "dsl")["memories"])
        id = self.store.ingest("The database uses SQLite WAL.", "gpt-fixture")["id"]
        self.assertEqual(other.recall("database SQLite WAL", 3, "dsl")["memories"][0]["id"], id)
        self.assertFalse(distinct.recall("database SQLite WAL", 3, "dsl")["memories"])

    def test_no_loss_from_similarity_and_exact_duplicate(self):
        a = self.store.ingest("Deploy to production when checks pass.", "one")
        b = self.store.ingest("Do not deploy to production when checks pass.", "two")
        self.assertNotEqual(a["id"], b["id"])
        c = self.store.ingest("Deploy to production when checks pass.", "two", 0.8)
        self.assertEqual(a["id"], c["id"])
        self.assertTrue(c["deduplicated"])

    def test_graph_is_one_hop_and_limit_applies(self):
        a = self.store.ingest("SQLite SQLite sqlite WAL", "one")["id"]
        b = self.store.ingest("directory availability recover", "two")["id"]
        c = self.store.ingest("fruit apple banana", "three")["id"]
        self.store.associate(a, b, 0.9)
        self.store.associate(b, c, 0.9)
        result = self.store.recall("SQLite SQLite sqlite WAL", 3, "hybrid")["memories"]
        self.assertEqual([x["id"] for x in result], [a, b])
        self.assertEqual(result[1]["via"], "linked")
        self.assertEqual(len(self.store.recall("SQLite SQLite sqlite WAL", 1, "dsl")["memories"]), 1)

    def test_archive_preview_restore_and_keep_important(self):
        a = self.store.ingest("obsolete setup notes", "one", 0.2)["id"]
        b = self.store.ingest("important setup decision", "two", 0.9)["id"]
        self.store.db.execute("UPDATE node SET seen=10")
        self.assertEqual(consolidate(self.store, now=200*DAY)["archive_candidates"], [a])
        self.assertIsNotNone(self.store.export(a))
        self.assertEqual(consolidate(self.store, apply_archive=True, now=200*DAY)["archived"], [a])
        with self.assertRaises(ValueError):
            self.store.export(a)
        self.assertIsNotNone(self.store.export(b))
        self.assertTrue(self.store.restore(a)["restored"])
        self.assertIsNotNone(self.store.export(a))

    def test_checkpoint_space_cannot_be_rebound(self):
        encoder = HashFixture()
        encoder.space = "another-model-v1"
        with self.assertRaisesRegex(ValueError, "space mismatch"):
            Memory(self.directory, encoder)


class ProtocolTests(unittest.IsolatedAsyncioTestCase):
    async def test_two_independent_mcp_sessions_persist_and_recall(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = StdioServerParameters(command=sys.executable,
                     args=["-m", "ulm_mcp.server", "--fixture-encoder", "--store", tmp])
            text = "For TLS, reject expired certificates. Do not retry validation by disabling it."
            async with stdio_client(p) as transport:
                async with ClientSession(*transport) as gpt:
                    await gpt.initialize()
                    names = {tool.name for tool in (await gpt.list_tools()).tools}
                    self.assertIn("memory_ingest", names)
                    response = await gpt.call_tool("memory_ingest", {"content": text, "source_model": "gpt-fixture"})
                    self.assertFalse(response.isError, response.content)
                    key = response.structuredContent["id"]
            async with stdio_client(p) as transport:
                async with ClientSession(*transport) as qwen:
                    await qwen.initialize()
                    preview = await qwen.call_tool("memory_recall", {"query": "TLS expired certificates validation", "output_mode": "hybrid"})
                    self.assertFalse(preview.isError, preview.content)
                    found = preview.structuredContent["memories"][0]
                    self.assertEqual(found["id"], key)
                    self.assertEqual(json.loads(found["dsl"][4:]), text)
                    vector = await qwen.read_resource(AnyUrl(found["vector_uri"]))
                    exported = json.loads(vector.contents[0].text)
                    values = struct.unpack("<256f", base64.b64decode(exported["base64"], validate=True))
                    self.assertAlmostEqual(sum(x*x for x in values), 1.0, places=5)
                    self.assertEqual(exported["kind"], "retrieval_embedding")
                    latent = await qwen.call_tool("memory_recall", {"query": text, "output_mode": "latent"})
                    self.assertNotIn("dsl", latent.structuredContent["memories"][0])
                    refused = await qwen.call_tool("memory_consolidate", {"apply_archive": True})
                    self.assertTrue(refused.isError)
