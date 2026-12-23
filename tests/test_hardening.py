import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from ulm_mcp.encoder import HashFixture
from ulm_mcp.storage import Memory


class HardeningTests(unittest.TestCase):
    def test_budget_counts_complete_structured_reply_and_omits_whole_notes(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Memory(Path(tmp), HashFixture())
            self.addCleanup(store.close)
            long = "TLS rollout " + "külső idézet «védelem» " * 56
            big = store.ingest(long, "fixture", 0.9)["id"]
            small = store.ingest("TLS rollout: never disable validation.", "fixture")["id"]
            response = store.recall("TLS rollout védelem", 10, "hybrid", 420)
            self.assertLessEqual(len(json.dumps(response, ensure_ascii=False, separators=(",", ":")).encode()), 420)
            self.assertTrue(response["budget_limited"])
            self.assertEqual([x["id"] for x in response["memories"]], [small])
            self.assertEqual(store.db.execute("SELECT accesses FROM node WHERE id=?", (big,)).fetchone()[0], 1)
            self.assertIn(big, [x["id"] for x in store.recall("TLS rollout védelem", 10, "hybrid", 8192)["memories"]])

    def test_protocol_reserved_even_for_fd_one_writes(self):
        program = '''
import os
from ulm_mcp import server
actual = server.serve
async def noisy(*args):
    os.write(1, b"native diagnostic\\n")
    await actual(*args)
server.serve = noisy
server.main()
'''
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryFile() as err:
            with subprocess.Popen([sys.executable, "-c", program, "--fixture-encoder", "--store", tmp],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err, text=True) as process:
                try:
                    process.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                        "params": {"protocolVersion": "2025-11-25","capabilities": {},
                                   "clientInfo": {"name": "raw-fixture", "version": "0"}}}) + "\n")
                    process.stdin.flush()
                    import select
                    readable, _, _ = select.select([process.stdout], [], [], 10)
                    self.assertTrue(readable)
                    self.assertEqual(json.loads(process.stdout.readline())["id"], 1)
                    process.stdin.close()
                    self.assertEqual(process.wait(timeout=10), 0)
                    self.assertEqual(process.stdout.read(), "")
                    err.seek(0)
                    self.assertIn(b"native diagnostic", err.read())
                finally:
                    if process.poll() is None:
                        process.kill()

    def test_http_refuses_to_launch_with_no_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            import os
            env = dict(os.environ)
            env.pop("ULM_HTTP_TOKEN", None)
            result = subprocess.run([sys.executable, "-m", "ulm_mcp.server", "--fixture-encoder",
                "--store", tmp, "--transport", "streamable-http"], text=True, capture_output=True,
                timeout=10, env=env)
            self.assertEqual(result.returncode, 2)
            self.assertIn("ULM_HTTP_TOKEN", result.stderr)
            self.assertEqual(list(Path(tmp).iterdir()), [])


class ParallelStdIO(unittest.IsolatedAsyncioTestCase):
    async def test_two_processes_can_write_same_store(self):
        import asyncio
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        with tempfile.TemporaryDirectory() as tmp:
            params = StdioServerParameters(command=sys.executable,
                args=["-m", "ulm_mcp.server", "--fixture-encoder", "--store", tmp])
            async with (stdio_client(params) as (r1,w1), stdio_client(params) as (r2,w2),
                        ClientSession(r1,w1) as first, ClientSession(r2,w2) as second):
                await asyncio.gather(first.initialize(), second.initialize())
                text = "Keep the deployment in staging."
                commands = {"content": text, "source_model": "fixture"}
                a,b = await asyncio.gather(first.call_tool("memory_ingest", commands),
                                           second.call_tool("memory_ingest", commands))
                self.assertFalse(a.isError, a.content)
                self.assertFalse(b.isError, b.content)
                self.assertEqual(a.structuredContent["id"], b.structuredContent["id"])
                self.assertNotEqual(a.structuredContent["deduplicated"], b.structuredContent["deduplicated"])
