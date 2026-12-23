"""Public MCP recall differentiates omission by budget from an ordinary miss."""
import asyncio
import json
from pathlib import Path
import sys
import tempfile
import unittest

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from scripts.bounded_recall import recall_once_with_headroom
from scripts.recall_disposition import disposition
from ulm_mcp import evidence
from ulm_mcp.evidence import verified_recall

STUB = r"""
from ulm_mcp import evidence, server
class Stub:
    def __init__(self,*args): pass
    def __call__(self,question,candidates):
        if not candidates or "storage" not in question:
            raise AssertionError("Unexpected call to verifier")
        return {"route":"answerable","id":"n0"}
evidence.LocalEvidence=Stub
server.main()
"""


class BudgetVerifierStatus(unittest.IsolatedAsyncioTestCase):
    async def test_real_wire_disambiguates_identical_empty_arrays(self):
        day="2026-02-02T00:00:00Z"
        phrase="Pineglow museum storage uses wooden cases."
        rationale=("Preserve the accession register. "*9).strip()
        constraint=("Never move the museum storage cases while wet. "*5).strip()
        query=f"Decision: {phrase}\nRationale: {rationale}\nConstraint: {constraint}"
        with tempfile.TemporaryDirectory() as root:
            params=StdioServerParameters(command=sys.executable,args=["-B","-c",STUB,
                "--fixture-encoder","--evidence-model","fixture","--evidence-digest","a"*64,"--store",root],
                env={"PYTHONPATH":str(Path(evidence.__file__).resolve().parents[1])})
            async with asyncio.timeout(25), stdio_client(params) as io, ClientSession(*io) as client:
                await client.initialize()
                async def call(tool,args):
                    r=await client.call_tool(tool,args)
                    self.assertFalse(r.isError,r.content)
                    return r.structuredContent
                async def raw(query):
                    return await client.call_tool("memory_recall",{"query":query,"as_of":day})
                written=await call("memory_record_decision",{"decision_key":"museum.storage",
                    "decision":phrase,"rationale":rationale,"constraint":constraint,
                    "source_model":"fixture","source_ref":"ADR-42","valid_from":day})
                for term, expected in ((query,"budget_limited"),("Banana astronomy rocket submarine","no_candidates")):
                    r=await call("memory_recall",{"query":term,"as_of":day})
                    self.assertEqual(r["memories"],[])
                    self.assertEqual(r["verification"],expected,r)
                    self.assertIs(r["budget_limited"],expected=="budget_limited")
                    self.assertLessEqual(len(json.dumps(r,ensure_ascii=False,separators=(",",":")).encode()),600)
                result=await recall_once_with_headroom(client,{"query":query,"as_of":day},
                                                      ceiling=2000)
                self.assertFalse(result.isError)
                self.assertEqual(disposition(result),"evidence_review")
                self.assertEqual(disposition(await raw(query)),"budget_retryable")
                self.assertEqual(disposition(await raw("Banana astronomy rocket submarine")),"no_match")
                r=result.structuredContent
                self.assertEqual(r["verification"],"answerable")
                self.assertEqual([row["id"] for row in r["memories"]],[written["id"]])
                source=await call("memory_get_source",{"id":written["id"],"as_of":day})
                self.assertEqual(source["sources"][0]["content"].splitlines()[0],"Decision: "+phrase)

    def test_conflict_remains_higher_priority(self):
        recalled={"memories":[],"budget_limited":True,"conflicts_omitted":True}
        r=verified_recall(None,"question",recalled,600,lambda *a:self.fail("Verifier called"))
        self.assertEqual(r["verification"],"conflict_withheld")
        self.assertTrue(r["budget_limited"] and r["conflicts_omitted"])

    async def test_host_does_not_retry_real_conflict_on_separate_reader(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        january="2026-01-01T00:00:00Z"
        february="2026-02-01T00:00:00Z"
        phrase="Pineglow museum storage uses wooden cases."
        rationale="Preserve the accession register."
        constraint="Never move the museum storage cases while wet."
        query=f"Decision: {phrase}\nRationale: {rationale}\nConstraint: {constraint}"
        with tempfile.TemporaryDirectory() as root:
            params=StdioServerParameters(command=sys.executable,args=["-B","-c",STUB,
                "--fixture-encoder","--evidence-model","fixture","--evidence-digest","a"*64,"--store",root],
                env={"PYTHONPATH":str(Path(evidence.__file__).resolve().parents[1])})
            async with asyncio.timeout(25), stdio_client(params) as io, ClientSession(*io) as writer:
                await writer.initialize()
                fields={"decision_key":"museum.storage","decision":phrase,"rationale":rationale,
                    "constraint":constraint,"source_model":"fixture","source_ref":"ADR-42","valid_from":january}
                first=await writer.call_tool("memory_record_decision",fields)
                second=await writer.call_tool("memory_record_decision",{**fields,"decision_key":"policy.storage",
                    "decision":"Pineglow museum storage requires metal cases.","source_ref":"ADR-43"})
                self.assertFalse(first.isError or second.isError)
                ids={first.structuredContent["id"],second.structuredContent["id"]}
                linked=await writer.call_tool("memory_record_conflict",{"first":first.structuredContent["id"],
                    "second":second.structuredContent["id"],"source_ref":"REVIEW-12","effective_from":february})
                self.assertFalse(linked.isError)
                async with stdio_client(params) as other, ClientSession(*other) as reader:
                    await reader.initialize()
                    for byte_cap, item_cap, expected_status, expected_ids, budget_limited in (
                        (600,3,"conflict_withheld",set(),True),
                        (2400,1,"conflict_withheld",set(),False),
                        (2400,3,"conflict_requires_review",ids,False),
                    ):
                        with self.subTest(byte_cap=byte_cap,item_cap=item_cap):
                            witnessed=AsyncMock(wraps=reader.call_tool)
                            args={"query":query,"as_of":february,"max_tokens_budget":byte_cap,"limit":item_cap}
                            result=await recall_once_with_headroom(SimpleNamespace(call_tool=witnessed),
                                                                  args,ceiling=3000)
                            witnessed.assert_awaited_once_with("memory_recall",args)
                            self.assertEqual(disposition(result),"conflict_review")
                            body=result.structuredContent
                            self.assertEqual(body["verification"],expected_status)
                            self.assertEqual({row["id"] for row in body["memories"]},expected_ids)
                            self.assertIs(body["budget_limited"],budget_limited)

    async def test_host_does_not_promote_a_verified_partial_reply(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        day="2026-02-02T00:00:00Z"
        phrase="Pineglow museum storage uses wooden cases."
        rationale="Preserve the accession register."
        constraint="Never move the museum storage cases while wet."
        query=f"Decision: {phrase}\nRationale: {rationale}\nConstraint: {constraint}"
        with tempfile.TemporaryDirectory() as root:
            params=StdioServerParameters(command=sys.executable,args=["-B","-c",STUB,
                "--fixture-encoder","--evidence-model","fixture","--evidence-digest","a"*64,"--store",root],
                env={"PYTHONPATH":str(Path(evidence.__file__).resolve().parents[1])})
            async with asyncio.timeout(25), stdio_client(params) as io, ClientSession(*io) as client:
                await client.initialize()
                fields={"decision_key":"museum.storage","decision":phrase,"rationale":rationale,
                    "constraint":constraint,"source_model":"fixture","source_ref":"ADR-42","valid_from":day}
                one=await client.call_tool("memory_record_decision", fields)
                another=await client.call_tool("memory_record_decision",{**fields,
                    "decision_key":"museum.transport","decision":phrase+" Transport guidance follows.",
                    "source_ref":"ADR-43"})
                self.assertFalse(one.isError or another.isError)
                witnessed=AsyncMock(wraps=client.call_tool)
                args={"query":query,"as_of":day,"max_tokens_budget":800,"limit":5}
                partial=await recall_once_with_headroom(SimpleNamespace(call_tool=witnessed),
                                                       args,ceiling=2000)
                witnessed.assert_awaited_once_with("memory_recall",args)
                self.assertFalse(partial.isError)
                self.assertIs(partial.structuredContent["budget_limited"],True)
                self.assertEqual(partial.structuredContent["verification"],"answerable")
                self.assertEqual(len(partial.structuredContent["memories"]),1)
                self.assertEqual(disposition(partial),"incomplete")
                full=await client.call_tool("memory_recall",{**args,"max_tokens_budget":2000})
                self.assertFalse(full.isError)
                self.assertIs(full.structuredContent["budget_limited"],False)
                self.assertEqual(disposition(full),"evidence_review")
