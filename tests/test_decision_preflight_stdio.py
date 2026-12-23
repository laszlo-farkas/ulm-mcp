"""Malformed MCP tool inputs must not start a deferred model load."""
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


class DecisionPreflight(unittest.IsolatedAsyncioTestCase):
    async def test_invalid_tool_inputs_do_not_request_model(self):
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
                    payload = {
                        "decision_key": "toy.orchard", "decision": "Keep one gate.",
                        "rationale": "Avoid ambiguity.", "constraint": "No shared latch.",
                        "source_model": "fixture", "source_ref": "ADR-SYN-1",
                        "valid_from": "2026-03-01T00:00:00Z",
                    }
                    for opts, expected in (
                        ({"valid_from":"2026-02-31T00:00:00Z"}, "Invalid RFC3339 timestamp"),
                        ({"valid_until":"2026-03-02"}, "Expected RFC3339 timestamp"),
                        ({"valid_until":"2026-03-01T01:00:00+01:00"},
                         "Decision validity must end after it starts"),
                        ({"valid_until":"2026-02-28T23:59:59Z"},
                         "Decision validity must end after it starts"),
                        ({"valid_until":"2026-03-01T01:00:01+01:00"}, "Probe: deferred model requested"),
                    ):
                        with self.subTest(opts=opts):
                            response = await client.call_tool("memory_record_decision", {**payload,**opts})
                            self.assertTrue(response.isError)
                            self.assertIn(expected,response.content[0].text)

                    for opts, expected in (
                        ({"query": "   "}, "Expected nonempty text"),
                        ({"query": "toy\x01gate"}, "Expected nonempty text"),
                        ({"required_facet": "Invalid-Facet"}, "Use lowercase ASCII facet identifiers"),
                        ({"required_facet": ""}, "Use lowercase ASCII facet identifiers"),
                        ({"required_facet": "toy_gate"}, "Probe: deferred model requested"),
                    ):
                        with self.subTest(recall=opts):
                            response = await client.call_tool(
                                "memory_recall", {"query": "toy gate", **opts}
                            )
                            self.assertTrue(response.isError)
                            self.assertIn(expected, response.content[0].text)

                    for opts, expected in (
                        ({"content": "   "}, "Expected nonempty text"),
                        ({"source_model": "\t"}, "Expected nonempty text"),
                        ({"search_text_en": "  "}, "Expected nonempty text"),
                        ({"facets": ["Invalid-Facet"]}, "Use lowercase ASCII facet identifiers"),
                        ({"facets": ["toy_gate"], "search_text_en": "Toy gate"}, "Probe: deferred model requested"),
                    ):
                        with self.subTest(ingest=opts):
                            response = await client.call_tool(
                                "memory_ingest", {"content": "Toy gate", "source_model": "fixture", **opts}
                            )
                            self.assertTrue(response.isError)
                            self.assertIn(expected, response.content[0].text)
