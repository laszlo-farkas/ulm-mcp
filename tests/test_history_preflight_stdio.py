"""Invalid historical requests may not start a deferred local model load."""
import asyncio
from pathlib import Path
import sys
import tempfile
import unittest

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

STUB = r"""
from ulm_mcp.encoder import DeferredNomic
from ulm_mcp import server
from pathlib import Path
import os

assert Path(server.__file__).resolve().is_relative_to(Path(os.environ["PYTHONPATH"]).resolve())

async def observe(self):
    raise RuntimeError("Probe: deferred model requested")

DeferredNomic.ensure_ready = observe
server.main()
"""


class HistoryPreflight(unittest.IsolatedAsyncioTestCase):
    async def test_invalid_history_does_not_request_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            model = directory / "checkpoint"
            model.mkdir()
            (model / "model.safetensors").touch()
            (model / "config.json").write_text('{"model_type":"nomic_bert"}')
            params = StdioServerParameters(command=sys.executable,
                args=["-B","-c",STUB,"--model-path",str(model),"--model-id","fixture",
                      "--store",str(directory/"store")],
                env={"PYTHONPATH":str(Path(__file__).resolve().parents[1]/"src")})
            async with asyncio.timeout(25), stdio_client(params) as transport:
                async with ClientSession(*transport) as client:
                    await client.initialize()
                    for opts, expected in (
                        ({"as_of":"2026-03-01T00:00:00Z","output_mode":"latent"},
                         "Historical recall currently supports text only"),
                        ({"as_of":"2026-03-01T00:00:00Z","output_mode":"hybrid"},
                         "Historical recall currently supports text only"),
                        ({"as_of":"2026-03-01"}, "Expected RFC3339 timestamp"),
                        ({"as_of":"2026-02-31T00:00:00Z"}, "Invalid RFC3339 timestamp"),
                        ({"as_of":"2026-03-01T00:00:00Z"}, "Probe: deferred model requested"),
                    ):
                        with self.subTest(opts=opts):
                            response = await client.call_tool("memory_recall",
                                {"query":"Fictional wren orchard permits.",**opts})
                            self.assertTrue(response.isError)
                            self.assertIn(expected,response.content[0].text)
