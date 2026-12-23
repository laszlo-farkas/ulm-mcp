"""One real stdio turn must withhold changed evidence without auto-retrying."""
import asyncio
from contextlib import closing
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from scripts.bounded_recall import recall_once_with_headroom
from scripts.recall_disposition import disposition
from ulm_mcp import evidence
from ulm_mcp.encoder import HashFixture
from ulm_mcp.storage import Memory


JAN = "2026-01-01T00:00:00Z"
FEB = "2026-02-01T00:00:00Z"
MAR = "2026-03-01T00:00:00Z"
QUERY = "Fictional wren orchard permit review policy"
STUB = r"""
from contextlib import contextmanager
from pathlib import Path
import sys
from ulm_mcp import evidence, server
from ulm_mcp.encoder import HashFixture
from ulm_mcp.storage import Memory

class Verifier:
    def __init__(self, *args):
        self.did_write = False

    def __call__(self, question, candidates):
        if not self.did_write:
            assert "30 minutes" in candidates["n0"]
            location = Path(sys.argv[sys.argv.index("--store") + 1])
            other = Memory(location, HashFixture())
            try:
                head, = other.db.execute(
                    "SELECT id FROM decision_version WHERE decision_key=?",
                    ("orchard.permit",)).fetchone()
                conflict_case = __CONFLICT_CASE__
                second = other.record_decision(
                    decision_key="orchard.safety" if conflict_case else "orchard.permit",
                    decision="Review takes 56 minutes.",
                    rationale=question, constraint="Use the current permit policy.",
                    source_model="fixture", source_ref="ADR-NEW",
                    valid_from="2026-01-01T00:00:00Z" if conflict_case else "2026-03-01T00:00:00Z",
                    replaces=None if conflict_case else head)
                if conflict_case:
                    other.record_conflict(head, second["id"], source_ref="REVIEW-12",
                                          effective_from="2026-03-01T00:00:00Z")
            finally:
                other.close()
            self.did_write = True
        return {"route":"answerable", "id":"n0"}

if __COMMIT_AT_DELIVERY__:
    original = Memory.transaction
    injected = False
    @contextmanager
    def transaction(self, *, write):
        global injected
        # The test seeds externally. Ignore startup writes: delivery is the
        # first write after the verifier has checked an actual candidate.
        if write and reached_verifier and not injected:
            injected = True
            Verifier()(QUERY, {"n0":"30 minutes"})
        with original(self, write=write):
            yield
    QUERY = "Fictional wren orchard permit review policy"
    reached_verifier = False
    class DeliveryVerifier:
        def __init__(self, *args):
            pass
        def __call__(self, question, candidates):
            global reached_verifier
            reached_verifier = True
            return {"route":"answerable", "id":"n0"}
    Memory.transaction = transaction
    evidence.LocalEvidence = DeliveryVerifier
else:
    evidence.LocalEvidence = Verifier
server.main()
"""


def server_params(directory, *, conflict_case=False, commit_at_delivery=False):
    stub = (STUB.replace("__CONFLICT_CASE__", repr(conflict_case))
            .replace("__COMMIT_AT_DELIVERY__", repr(commit_at_delivery)))
    return StdioServerParameters(
        command=sys.executable,
        args=["-B", "-c", stub, "--fixture-encoder", "--store", str(directory),
              "--evidence-model", "fixture", "--evidence-digest", "a" * 64],
        env={"PYTHONPATH": str(Path(evidence.__file__).resolve().parents[1])},
    )


class EvidenceWindowStdio(unittest.IsolatedAsyncioTestCase):
    async def test_changed_window_is_not_a_miss_or_budget_retry(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root) / "store"
            writer = Memory(directory, HashFixture())
            try:
                old = writer.record_decision(
                    decision_key="orchard.permit", decision="Review takes 30 minutes.",
                    rationale=QUERY, constraint="Use the current permit policy.",
                    source_model="fixture", source_ref="ADR-OLD", valid_from=JAN)["id"]

                def accesses():
                    return writer.db.execute("SELECT accesses FROM node WHERE id=?", (old,)).fetchone()[0]

                initial_accesses = accesses()
                params = server_params(directory)
                async with asyncio.timeout(25), stdio_client(params) as io, ClientSession(*io) as client:
                    await client.initialize()
                    args = {"query": QUERY, "as_of": FEB, "max_tokens_budget": 1800}
                    witnessed = AsyncMock(wraps=client.call_tool)
                    withheld = await recall_once_with_headroom(
                        SimpleNamespace(call_tool=witnessed), args, ceiling=3000)
                    witnessed.assert_awaited_once_with("memory_recall", args)
                    self.assertFalse(withheld.isError, withheld.content)
                    self.assertEqual(disposition(withheld), "evidence_withheld")
                    body = withheld.structuredContent
                    self.assertEqual(body["verification"], "record_changed")
                    self.assertEqual(body["memories"], [])
                    self.assertIs(body["budget_limited"], False)
                    self.assertEqual(accesses(), initial_accesses)

                    historical = await client.call_tool("memory_recall", args)
                    self.assertEqual(disposition(historical), "evidence_review")
                    item, = historical.structuredContent["memories"]
                    self.assertEqual((item["id"], item["valid_until"]), (old, MAR))
                    self.assertEqual(accesses(), initial_accesses + 1)

                    current = await client.call_tool("memory_recall", {**args, "as_of": MAR})
                    self.assertEqual(disposition(current), "evidence_review")
                    replacement, = current.structuredContent["memories"]
                    self.assertEqual(replacement["source_ref"], "ADR-NEW")
                    self.assertIn("56 minutes", replacement["dsl"])
                    self.assertEqual(accesses(), initial_accesses + 1)
            finally:
                writer.close()

    async def test_conflict_detected_during_verification_is_not_retried(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root) / "store"
            with closing(Memory(directory, HashFixture())) as writer:
                old = writer.record_decision(
                    decision_key="orchard.permit", decision="Review takes 30 minutes.",
                    rationale=QUERY, constraint="Use the current permit policy.",
                    source_model="fixture", source_ref="ADR-OLD", valid_from=JAN)["id"]
                count_sql = "SELECT accesses FROM node WHERE id=?"
                original_count = writer.db.execute(count_sql, (old,)).fetchone()[0]

                params = server_params(directory, conflict_case=True)
                async with asyncio.timeout(25), stdio_client(params) as io, ClientSession(*io) as client:
                    await client.initialize()
                    args = {"query": QUERY, "as_of": MAR, "max_tokens_budget": 2400}
                    witnessed = AsyncMock(wraps=client.call_tool)
                    withheld = await recall_once_with_headroom(
                        SimpleNamespace(call_tool=witnessed), args, ceiling=3000)
                    witnessed.assert_awaited_once_with("memory_recall", args)
                    self.assertFalse(withheld.isError, withheld.content)
                    self.assertEqual(disposition(withheld), "conflict_review")
                    body = withheld.structuredContent
                    self.assertEqual(body["verification"], "conflict_withheld")
                    self.assertEqual(body["memories"], [])
                    self.assertTrue(body["conflicts_omitted"])
                    self.assertFalse(body["budget_limited"])
                    self.assertNotIn("conflicts", body)
                    self.assertNotIn(old, str(withheld.content))
                    self.assertEqual(writer.db.execute(count_sql, (old,)).fetchone()[0],
                                     original_count)

                    fresh = await client.call_tool("memory_recall", args)
                    self.assertFalse(fresh.isError, fresh.content)
                    self.assertEqual(disposition(fresh), "conflict_review")
                    full = fresh.structuredContent
                    self.assertEqual(full["verification"], "conflict_requires_review")
                    self.assertEqual({row["source_ref"] for row in full["memories"]},
                                     {"ADR-OLD", "ADR-NEW"})
                    link, = full["conflicts"]
                    self.assertEqual(link["source_ref"], "REVIEW-12")
                    self.assertEqual(set(link["ids"]), {row["id"] for row in full["memories"]})

                    too_few = await client.call_tool("memory_recall", {**args, "limit": 1})
                    self.assertFalse(too_few.isError)
                    self.assertEqual(disposition(too_few), "conflict_review")
                    self.assertEqual(too_few.structuredContent["memories"], [])

    async def test_conflict_committed_at_delivery_is_withheld_and_not_counted(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root) / "store"
            with closing(Memory(directory, HashFixture())) as writer:
                old = writer.record_decision(
                    decision_key="orchard.permit", decision="Review takes 30 minutes.",
                    rationale=QUERY, constraint="Use the current permit policy.",
                    source_model="fixture", source_ref="ADR-OLD", valid_from=JAN)["id"]

                def count():
                    return writer.db.execute("SELECT accesses FROM node WHERE id=?", (old,)).fetchone()[0]

                previous = count()
                params = server_params(directory, conflict_case=True, commit_at_delivery=True)
                async with asyncio.timeout(25), stdio_client(params) as io, ClientSession(*io) as client:
                    await client.initialize()
                    args = {"query": QUERY, "as_of": MAR, "max_tokens_budget": 2400}
                    result = await client.call_tool("memory_recall", args)
                    self.assertFalse(result.isError, result.content)
                    self.assertEqual(result.structuredContent["verification"], "conflict_withheld")
                    self.assertTrue(result.structuredContent["conflicts_omitted"])
                    self.assertEqual(result.structuredContent["memories"], [])
                    self.assertNotIn(old, str(result.content))
                    self.assertEqual(count(), previous)
                    fresh = await client.call_tool("memory_recall", args)
                    self.assertEqual(fresh.structuredContent["verification"], "conflict_requires_review")
                    self.assertEqual(len(fresh.structuredContent["memories"]), 2)
                    self.assertEqual(count(), previous + 1)
