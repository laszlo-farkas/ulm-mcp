"""Revalidate a ranked conflict bundle at the tracked MCP delivery boundary."""
import asyncio
from contextlib import closing
from pathlib import Path
import sys
import tempfile
import unittest

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from scripts.recall_disposition import disposition
from ulm_mcp import storage
from ulm_mcp.encoder import HashFixture
from ulm_mcp.storage import Memory


JAN = "2026-01-01T00:00:00Z"
FEB = "2026-02-01T00:00:00Z"
MAR = "2026-03-01T00:00:00Z"
APR = "2026-04-01T00:00:00Z"
QUERY = "Fictional wren orchard permit review policy"
STUB = r"""
from contextlib import closing
from pathlib import Path
import sys
from ulm_mcp import evidence, server
from ulm_mcp.encoder import HashFixture
from ulm_mcp.storage import Memory

original = Memory.mark_delivered
case, first, third, when = __CHANGE__
def mark_delivered(self, items, *args, **kwargs):
    if not getattr(self, "_fixture_committed", False):
        self._fixture_committed = True
        location = Path(sys.argv[sys.argv.index("--store") + 1])
        with closing(Memory(location, HashFixture())) as other:
            if case == "superseded":
                other.record_decision(
                    decision_key="orchard.permit", decision="Review takes 92 minutes.",
                    rationale="Fictional wren orchard permit review policy",
                    constraint="Use the current permit policy.",
                    source_model="fixture", source_ref="ADR-REPLACEMENT",
                    valid_from=when, replaces=first)
            else:
                other.record_conflict(first, third, source_ref="REVIEW-EXTENDED",
                                      effective_from=when)
    return original(self, items, *args, **kwargs)
Memory.mark_delivered = mark_delivered

class Verifier:
    def __init__(self, *args):
        pass
    def __call__(self, question, candidates):
        return {"route": "answerable", "id": "n0"}

evidence.LocalEvidence = Verifier
server.main()
"""


class ConflictDeliveryStdio(unittest.IsolatedAsyncioTestCase):
    async def exercise(self, change, when, *, withheld, fresh_size):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root) / "store"
            with closing(Memory(directory, HashFixture())) as writer:
                ids = {}
                for key, minutes in (("permit", 30), ("safety", 56), ("notice", 72)):
                    ids[key] = writer.record_decision(
                        decision_key=f"orchard.{key}", decision=(f"Review takes {minutes} minutes." if key != "notice"
                                  else "Paint the fictional canoe indigo."),
                        rationale=QUERY if key != "notice" else "Birch creek supplies.",
                        constraint=("Use the current permit policy." if key != "notice"
                                    else "Choose untreated pine."),
                        source_model="fixture", source_ref=f"ADR-{key.upper()}",
                        valid_from=JAN)["id"]
                writer.record_conflict(ids["permit"], ids["safety"],
                                       effective_from=FEB, source_ref="REVIEW-INITIAL")

                def counts():
                    return [writer.db.execute("SELECT accesses FROM node WHERE id=?",
                                              (key,)).fetchone()[0] for key in ids.values()]

                before = counts()
                stub = STUB.replace("__CHANGE__", repr((change, ids["permit"], ids["notice"], when)))
                params = StdioServerParameters(
                    command=sys.executable,
                    args=["-B", "-c", stub, "--fixture-encoder", "--store", str(directory),
                          "--evidence-model", "fixture", "--evidence-digest", "a" * 64],
                    env={"PYTHONPATH": str(Path(storage.__file__).resolve().parents[1])},
                )
                async with asyncio.timeout(25), stdio_client(params) as io, ClientSession(*io) as client:
                    await client.initialize()
                    args = {"query": QUERY, "as_of": MAR, "max_tokens_budget": 3500}
                    result = await client.call_tool("memory_recall", args)
                    self.assertFalse(result.isError, result.content)
                    body = result.structuredContent
                    self.assertEqual(disposition(result), "conflict_review")
                    if withheld:
                        self.assertEqual(body["verification"], "conflict_withheld")
                        self.assertTrue(body["conflicts_omitted"])
                        self.assertFalse(body["budget_limited"])
                        self.assertEqual(body["memories"], [])
                        self.assertNotIn("conflicts", body)
                        self.assertNotIn(ids["permit"], str(result.content))
                        self.assertEqual(before, counts())
                    else:
                        self.assertEqual(body["verification"], "conflict_requires_review")
                        self.assertEqual({row["id"] for row in body["memories"]},
                                         {ids["permit"], ids["safety"]})
                        self.assertEqual(counts(), [before[0]+1, before[1]+1, before[2]])
                    fresh = await client.call_tool("memory_recall", args)
                    self.assertFalse(fresh.isError, fresh.content)
                    response = fresh.structuredContent
                    self.assertEqual(len(response["memories"]), fresh_size)
                    if fresh_size == 3:
                        self.assertEqual(response["verification"], "conflict_requires_review")
                        self.assertEqual({item["id"] for item in response["memories"]}, set(ids.values()))
                        self.assertEqual({edge["source_ref"] for edge in response["conflicts"]},
                                         {"REVIEW-INITIAL", "REVIEW-EXTENDED"})
                    elif change == "superseded":
                        self.assertEqual(response["verification"], "answerable")
                        self.assertNotIn(ids["permit"], str(fresh.content))
                        self.assertNotIn("conflicts", response)

    async def test_new_active_member_withholds_stale_two_side_bundle(self):
        await self.exercise("extend", MAR, withheld=True, fresh_size=3)

    async def test_superseded_side_withholds_stale_bundle(self):
        await self.exercise("superseded", MAR, withheld=True, fresh_size=1)

    async def test_future_edge_does_not_change_historical_bundle(self):
        await self.exercise("extend", APR, withheld=False, fresh_size=2)
