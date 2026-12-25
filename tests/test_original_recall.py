"""One-call exact originals remain bounded, scoped and snapshot-consistent."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import sys
import tempfile
import unittest

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from ulm_mcp.encoder import HashFixture
from ulm_mcp.storage import Memory

JAN="2026-01-01T00:00:00Z"
FEB="2026-02-01T00:00:00Z"
MAR="2026-03-01T00:00:00Z"
QUERY="Fictional Pineglow catalogue preview publication policy"
FACET="catalogue_publication"
SOURCE_ROOT=Path(sys.modules[Memory.__module__].__file__).resolve().parents[1]


def attrs(key,decision,ref,date=JAN,facet=FACET,author="fixture-planner"):
    return dict(decision_key=key,decision=decision,rationale="Preserve café exhibit metadata.",
                constraint="Only fictional catalogue previews.",source_ref=ref,
                valid_from=date,source_model=author,facets=[facet],search_text_en=QUERY)


def byte_count(obj):
    return len(json.dumps(obj,ensure_ascii=False,separators=(",",":")).encode("utf-8"))


def exact_item(test, item, source):
    for k in ("id","content","source_model"):
        test.assertEqual(item[k],source[k])
    test.assertEqual(item.get("source_ref"),source.get("source_ref"))
    test.assertNotIn("dsl",item)
    test.assertNotIn("vector_uri",item)


class OriginalRecallTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.store=Memory(self.root/"one",HashFixture())
        self.addCleanup(self.store.close)

    def test_exact_unicode_original_not_annotation_and_store_facet_scope(self):
        raw="A Holdfény protokoll: ne állítsd le az ép lapokat."
        key=self.store.ingest(raw,"fictional-author",search_text_en=QUERY,facets=[FACET])["id"]
        decoy=self.store.ingest(QUERY,"other-author",facets=["other_facet"])["id"]
        self.store.associate(key,decoy,.96)
        result=self.store.recall(QUERY,3,"original",4096,required_facet=FACET)
        item,=result["memories"]
        source,=self.store.source(key)["sources"]
        exact_item(self,item,source)
        self.assertEqual(item["content"],raw)
        self.assertEqual(item["source_model"],"fictional-author")
        self.assertNotEqual(item["content"],QUERY)
        self.assertNotIn("valid_from",item)
        self.assertEqual(self.store.recall(QUERY,3,"original",4096,required_facet="absent_facet")["memories"],[])
        with tempfile.TemporaryDirectory() as temp:
            other=Memory(Path(temp)/"two",HashFixture())
            try:
                other.ingest("Foreign fictional project original.", "foreign",search_text_en=QUERY,facets=[FACET])
                got=other.recall(QUERY,3,"original",4096,required_facet=FACET)
                self.assertNotIn(key,{x["id"] for x in got["memories"]})
                self.assertEqual(other.source(key)["status"],"not_found")
            finally:
                other.close()

    def test_dated_original_matches_read_and_validity_boundaries(self):
        first=self.store.record_decision(**attrs("catalogue.policy","Publish previews immediately.","SYN-OLD"))["id"]
        second=self.store.record_decision(**attrs("catalogue.policy","Publish only after review.","SYN-NEW",FEB),
                                          valid_until=MAR,replaces=first)["id"]
        for date,key,ref,end in ((JAN,first,"SYN-OLD",FEB),(FEB,second,"SYN-NEW",MAR)):
            with self.subTest(date=date):
                r=self.store.recall(QUERY,3,"original",4096,as_of=date,required_facet=FACET)
                self.assertEqual(r["as_of"],date)
                item,=r["memories"]
                exact_item(self,item,self.store.source(key,as_of=date)["sources"][0])
                self.assertEqual(item["source_ref"],ref)
                self.assertEqual(item["valid_until"],end)
        for date in (MAR,"2025-12-31T23:59:59Z"):
            self.assertFalse(self.store.recall(QUERY,3,"original",4096,as_of=date,required_facet=FACET)["memories"])
        # Legacy syntax and historical exclusion remain unchanged.
        self.assertIn("dsl",self.store.recall(QUERY,1,"dsl",4096,as_of=JAN)["memories"][0])
        with self.assertRaisesRegex(ValueError,"text only"):
            self.store.recall(QUERY,1,"latent",4096,as_of=JAN)
        with self.assertRaisesRegex(ValueError,"RFC3339"):
            self.store.recall(QUERY,1,"original",4096,as_of="2026-01-01")

    def test_conflict_pair_exact_budget_boundary_no_partial_or_access(self):
        a=self.store.record_decision(**attrs("catalogue.allow","Publish previews immediately.","SYN-A"))["id"]
        b=self.store.record_decision(**attrs("catalogue.review","Publish only after curator approval.","SYN-B",
                      facet="other_facet",author="fixture-reviewer"))["id"]
        self.store.record_conflict(a,b,effective_from=FEB,source_ref="SYN-REVIEW")
        def recall(limit=2,budget=4096,track=False):
            return self.store.recall(QUERY,limit,"original",budget,as_of=FEB,required_facet=FACET,track_access=track)
        full=recall()
        self.assertEqual({x["id"] for x in full["memories"]},{a,b})
        self.assertEqual(full["conflicts"][0]["source_ref"],"SYN-REVIEW")
        sources={s["id"]:s for s in self.store.source(a,as_of=FEB)["sources"]}
        for item in full["memories"]:
            exact_item(self,item,sources[item["id"]])
        n=byte_count(full)
        self.assertGreater(n,256)
        self.assertEqual(recall(budget=n),full)
        before=dict(self.store.db.execute("SELECT id,accesses FROM node"))
        for r in (recall(budget=n-1,track=True),recall(limit=1,track=True)):
            self.assertEqual(r["memories"],[])
            self.assertTrue(r["conflicts_omitted"])
            self.assertNotIn("conflicts",r)
            self.assertLessEqual(byte_count(r),n-1)
        self.assertEqual(dict(self.store.db.execute("SELECT id,accesses FROM node")),before)
        accepted=recall(budget=n,track=True)
        self.assertEqual(accepted,full)
        self.assertEqual(dict(self.store.db.execute("SELECT id,accesses FROM node")),{k:v+1 for k,v in before.items()})

    def test_single_large_original_is_not_truncated(self):
        key=self.store.ingest("á"*900,"fixture",search_text_en=QUERY,facets=[FACET])["id"]
        full=self.store.recall(QUERY,1,"original",4096,required_facet=FACET,track_access=False)
        self.assertEqual(full["memories"][0]["content"],"á"*900)
        n=byte_count(full)
        self.assertEqual(self.store.recall(QUERY,1,"original",n,required_facet=FACET,track_access=False),full)
        before=self.store.db.execute("SELECT accesses FROM node WHERE id=?",(key,)).fetchone()[0]
        limited=self.store.recall(QUERY,1,"original",n-1,required_facet=FACET)
        self.assertTrue(limited["budget_limited"])
        self.assertFalse(limited["conflicts_omitted"])
        self.assertEqual(limited["memories"],[])
        self.assertLessEqual(byte_count(limited),n-1)
        self.assertEqual(self.store.db.execute("SELECT accesses FROM node WHERE id=?",(key,)).fetchone()[0],before)

    def test_original_and_provenance_share_same_snapshot_during_replacement(self):
        a=self.store.record_decision(**attrs("catalogue.policy","Publish previews immediately.","SYN-OLD"))["id"]
        reader=Memory(self.root/"one",HashFixture())
        self.addCleanup(reader.close)
        original_query=reader._query
        replacement=[]
        def commit_after_snapshot(*args,**kwargs):
            self.assertTrue(reader.db.in_transaction)
            replacement.append(self.store.record_decision(**attrs("catalogue.policy","Publish only after review.","SYN-NEW",FEB,
                 author="new-author"),replaces=a)["id"])
            return original_query(*args,**kwargs)
        reader._query=commit_after_snapshot
        def read(date):
            return reader.recall(QUERY,1,"original",4096,as_of=date,required_facet=FACET,track_access=False)["memories"][0]
        old=read(FEB);reader._query=original_query
        self.assertEqual(old["id"],a)
        self.assertEqual(old["source_model"],"fixture-planner")
        self.assertIn("immediately",old["content"])
        self.assertNotIn("valid_until",old)
        latest=read(FEB)
        self.assertEqual(latest["id"],replacement[0])
        self.assertEqual(latest["source_model"],"new-author")
        self.assertIn("only after review",latest["content"])
        historical=read(JAN)
        self.assertEqual(historical["id"],a)
        self.assertEqual(historical["valid_until"],FEB)
        self.assertEqual(historical["content"],old["content"])


class OriginalRecallMCPTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_stdio_original_and_legacy_source_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            params=StdioServerParameters(command=sys.executable,args=["-B","-m","ulm_mcp.server","--fixture-encoder","--store",tmp],
                env={"PYTHONPATH":str(SOURCE_ROOT)})
            async def call(client,tool,args):
                r=await client.call_tool(tool,args)
                self.assertFalse(r.isError,r.content);return r.structuredContent
            async with asyncio.timeout(60),stdio_client(params) as io,ClientSession(*io) as writer:
                await writer.initialize()
                first=await call(writer,"memory_record_decision",attrs("catalogue.policy","Publish previews immediately.","SYN-OLD"))
                second=await call(writer,"memory_record_decision",attrs("catalogue.approval","Publish only after approval.","SYN-REVIEW",FEB,
                          author="fictional-reviewer"))
                await call(writer,"memory_record_conflict",dict(first=first["id"],second=second["id"],
                            effective_from=FEB,source_ref="SYN-CONFLICT"))
            async with asyncio.timeout(60),stdio_client(params) as io,ClientSession(*io) as reader:
                await reader.initialize()
                tools=(await reader.list_tools()).tools
                recall=next(t for t in tools if t.name=="memory_recall")
                self.assertIn("original",recall.inputSchema["properties"]["output_mode"]["enum"])
                for date in (JAN,FEB):
                    args=dict(query=QUERY,limit=2,max_tokens_budget=4096,as_of=date,required_facet=FACET)
                    legacy=await call(reader,"memory_recall",{**args,"output_mode":"dsl"})
                    one=await call(reader,"memory_recall",{**args,"output_mode":"original"})
                    self.assertEqual(one.get("conflicts"),legacy.get("conflicts"))
                    self.assertEqual([x["id"] for x in one["memories"]],[x["id"] for x in legacy["memories"]])
                    source=await call(reader,"memory_get_source",dict(id=legacy["memories"][0]["id"],as_of=date,max_bytes=4096))
                    source_items={s["id"]:s for s in source["sources"]}
                    for item in one["memories"]:
                        exact_item(self,item,source_items[item["id"]])
                withheld=await call(reader,"memory_recall",{**args,"output_mode":"original","limit":1})
                self.assertTrue(withheld["conflicts_omitted"]);self.assertFalse(withheld["memories"])

    async def test_verifier_configuration_rejects_before_deferred_encoder_or_verifier(self):
        stub=r"""
from ulm_mcp.encoder import DeferredNomic
from ulm_mcp.evidence import LocalEvidence
from ulm_mcp import server
from pathlib import Path
import os
assert Path(server.__file__).resolve().is_relative_to(Path(os.environ["PYTHONPATH"]).resolve())
async def no_encoder(self):raise RuntimeError("Probe: encoder must not run")
def no_verifier(self,*a,**k):raise RuntimeError("Probe: verifier must not run")
DeferredNomic.ensure_ready=no_encoder
LocalEvidence.__call__=no_verifier
server.main()
"""
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);model=root/"dummy";model.mkdir()
            (model/"model.safetensors").touch()
            (model/"config.json").write_text('{"model_type":"nomic_bert"}')
            params=StdioServerParameters(command=sys.executable,args=["-B","-c",stub,
                "--model-path",str(model),"--model-id","fixture",
                "--store",str(root/"store"),"--evidence-model","fixture-model","--evidence-digest","a"*64],
                env={"PYTHONPATH":str(SOURCE_ROOT)})
            async with asyncio.timeout(30),stdio_client(params) as io,ClientSession(*io) as client:
                await client.initialize()
                r=await client.call_tool("memory_recall",{"query":QUERY,"output_mode":"original",
                                "as_of":JAN,"required_facet":FACET})
                self.assertTrue(r.isError)
                self.assertIn("unavailable with a configured evidence verifier",r.content[0].text)
                self.assertNotIn("Probe:",r.content[0].text)


if __name__=="__main__":unittest.main()
