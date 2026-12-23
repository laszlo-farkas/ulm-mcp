import copy
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from scripts.verified_prefetch import prefetch_verified_decision
from ulm_mcp.encoder import HashFixture
from ulm_mcp.storage import Memory
from ulm_mcp.dsl import encode
from ulm_mcp import evidence

DATE="2026-03-01T00:00:00Z"
ID="a8b7b62b-e22c-4c97-a039-850e05386014"
QUESTION="What is the exact original code name?"
BODY={"mode":"dsl","as_of":DATE,"budget_unit":"utf8_bytes","budget_limited":False,
      "conflicts_omitted":False,"verification":"answerable","embedding_space":"fixture",
      "memories":[{"id":ID,"decision_key":"kite.approval","source_ref":"ADR-1",
                   "valid_from":"2026-01-01T00:00:00Z","dsl":encode("Decision: Kite Lantern.")}]}
SOURCE={"status":"found","as_of":DATE,"sources":[{"id":ID,"content":"Decision: Kite Lantern.",
                                                "source_ref":"ADR-1","source_model":"scripted"}]}
def response(body):
    return SimpleNamespace(isError=False,structuredContent=body)

async def prefetch(client,question=QUESTION):
    return await prefetch_verified_decision(client,question=question,as_of=DATE,required_facet="approval")

class VerifiedPrefetch(unittest.IsolatedAsyncioTestCase):
    async def test_unusable_statuses_never_expose_memory_or_open_source(self):
        for changed in (
            {"verification":"insufficient","memories":[]},
            {"verification":"no_candidates","memories":[]},
            {"verification":"unavailable","memories":[]},
            {"verification":"record_changed","memories":[]},
            {"verification":"budget_limited","budget_limited":True,"memories":[]},
            {"conflicts_omitted":True},{"conflicts":[]},{"verification":None},
            {"as_of":"2026-04-01T00:00:00Z"},{"mode":"hybrid"},
            {"memories":[{**BODY["memories"][0],"dsl":"D:\"value\" "}]},
            {"memories":[{**BODY["memories"][0],"valid_until":DATE}]},
            {"memories":[{**BODY["memories"][0],"valid_from":None}]},
            {"memories":[{**BODY["memories"][0],"dsl":"x"*8192}]},
        ):
            with self.subTest(changed=list(changed)):
                caller=AsyncMock(return_value=response({**BODY,**changed}))
                result=await prefetch(SimpleNamespace(call_tool=caller))
                self.assertEqual(set(result),{"action","reason"})
                self.assertEqual(result["action"],"withhold")
                self.assertEqual(caller.await_count,1)

    async def test_source_reference_stays_bound_and_never_retries(self):
        pointer=copy.deepcopy(BODY)
        pointer["verification"]="open_original"
        del pointer["memories"][0]["dsl"]
        for changed in (
            {"status":"conflict"},{"status":"budget_limited"},{"as_of":"2026-04-01T00:00:00Z"},
            {"sources":[]},{"sources":[{**SOURCE["sources"][0],"source_ref":"ADR-OTHER"}]},
            {"sources":[{**SOURCE["sources"][0],"id":"a8b7b62b-e22c-4c97-a039-850e05386015"}]},
            {"sources":[{**SOURCE["sources"][0],"content":""}]},
        ):
            caller=AsyncMock(side_effect=[response(pointer),response({**SOURCE,**changed})])
            result=await prefetch(SimpleNamespace(call_tool=caller))
            self.assertEqual(result["action"],"withhold")
            self.assertEqual(caller.await_count,2)
            self.assertEqual(caller.await_args.args,("memory_get_source",{"id":ID,"as_of":DATE,"max_bytes":4096}))
        caller=AsyncMock(side_effect=[response(pointer),TimeoutError()])
        self.assertEqual(await prefetch(SimpleNamespace(call_tool=caller)),{"action":"withhold","reason":"transport_failure"})
        self.assertEqual(caller.await_count,2)
        caller=AsyncMock(side_effect=[response(pointer),response(SOURCE)])
        self.assertEqual((await prefetch(SimpleNamespace(call_tool=caller)))["original_source"],SOURCE)

    async def test_actual_stdio_with_test_only_verifier(self):
        # The fixture verifier sees only projected candidate text. It is not
        # a real inference and supplies no expected answer to the host helper.
        stub=r"""
from ulm_mcp import evidence, server
class Verifier:
    def __init__(self,*args): pass
    def __call__(self,q,c):
        if len(c)!=1: return {"route":"insufficient"}
        key,quote=next(iter(c.items()))
        route="open_original" if "exact original code name" in q else "answerable"
        if "fee" in q: return {"route":"insufficient"}
        return evidence.validate({"route":route,"id":key,"quote":quote},q,c)
evidence.LocalEvidence=Verifier
server.main()
"""
        with tempfile.TemporaryDirectory() as root:
            directory=Path(root)/"store"
            writer=Memory(directory,HashFixture())
            try:
                fields=dict(decision_key="kite.approval",decision="Original code name is Kite Lantern.",
                    rationale="Review takes 31 minutes.", constraint="Use local policy.",
                    source_model="scripted-fixture", source_ref="ADR-1",
                    valid_from="2026-01-01T00:00:00Z", facets=["approval"],
                    search_text_en="The exact code name requires the original note. Review takes 31 minutes.")
                key=writer.record_decision(**fields)["id"]
            finally: writer.close()
            params=StdioServerParameters(command=sys.executable,
                args=["-B","-c",stub,"--fixture-encoder","--store",str(directory),
                      "--evidence-model","fixture","--evidence-digest","a"*64],
                env={"PYTHONPATH":str(Path(evidence.__file__).resolve().parents[1])},
                cwd=root)
            async with stdio_client(params) as io, ClientSession(*io) as client:
                await client.initialize()
                witnessed=AsyncMock(wraps=client.call_tool)
                session=SimpleNamespace(call_tool=witnessed)
                source=await prefetch(session,QUESTION)
                self.assertEqual(source["action"],"review_evidence",source)
                self.assertIn("Kite Lantern",source["original_source"]["sources"][0]["content"])
                self.assertEqual(source["original_source"]["sources"][0]["id"],key)
                self.assertEqual(witnessed.await_count,2)
                witnessed.reset_mock()
                direct=await prefetch(session,"How many minutes does the review take?")
                self.assertEqual(direct["action"],"review_evidence",direct)
                self.assertIn("31 minutes",direct["recall"]["memories"][0]["dsl"])
                self.assertEqual(witnessed.await_count,1)
                witnessed.reset_mock()
                missing=await prefetch(session,"What fee was approved?")
                self.assertEqual(missing["action"],"withhold",missing)
                self.assertEqual(witnessed.await_count,1)
                witnessed.reset_mock()
                missing=await prefetch_verified_decision(session,question=QUESTION,as_of=DATE,required_facet="foreign")
                self.assertEqual(missing["action"],"withhold")
                self.assertEqual(witnessed.await_count,1)
