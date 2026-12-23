"""Original-v2 is an explicit opt-in; a hint cannot authorize delivery."""
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from ulm_mcp.encoder import HashFixture
from ulm_mcp.evidence import verified_recall, request_body
from ulm_mcp.storage import Memory

class OriginalEvidenceProjection(unittest.TestCase):
    def test_exact_original_and_non_authoritative_hint(self):
        day='2026-02-01T00:00:00Z';hint='Fictional orchard queue handoff procedure. It needs 999 minutes and 99 reviewers.'
        original='Orchard handoff needs 22 minutes and 3 reviewers.'
        with TemporaryDirectory() as raw, closing(Memory(Path(raw),HashFixture())) as m:
            key=m.record_decision(decision_key='orchard.handoff',decision=original,rationale='Fictional orchard queue handoff procedure.',constraint='Preserve exact facts.',source_model='fixture',source_ref='ADR-1',valid_from=day,search_text_en=hint,facets=['handoff'])['id']
            q='Fictional orchard queue handoff procedure?'
            def recall(): return m.recall(q,3,'dsl',4096,as_of=day,required_facet='handoff',track_access=False)
            def exact(q,c):
                self.assertIn('Original record:\nDecision: '+original,c['n0']);self.assertIn('Search hint (not evidence):\n'+hint,c['n0']);return {'route':'answerable','id':'n0','quote':original}
            r=verified_recall(m,q,recall(),4096,exact,as_of=day,original_evidence=True,track_access=True);self.assertEqual(r['verification'],'answerable'); self.assertEqual(r['memories'][0]['id'],key)
            bad=verified_recall(m,q,recall(),4096,lambda *_:{'route':'answerable','id':'n0','quote':'It needs 999 minutes and 99 reviewers.'},as_of=day,original_evidence=True,track_access=True);self.assertEqual(bad['verification'],'invalid');self.assertEqual(bad['memories'],[])
            def legacy(q,c): self.assertEqual(c['n0'],hint);return {'route':'insufficient'}
            self.assertEqual(verified_recall(m,q,recall(),4096,legacy,as_of=day)['verification'],'insufficient')
            mismatch=recall();mismatch['memories'][0]['dsl']='MEM:"A different record."'
            self.assertEqual(verified_recall(m,q,mismatch,4096,lambda *_: self.fail('Tampered DSL passed'),as_of=day,original_evidence=True)['verification'],'record_changed')
            without=recall();without['memories'][0].pop('dsl')
            self.assertEqual(verified_recall(m,q,without,4096,lambda *_: self.fail('No exact text'),as_of=day,original_evidence=True)['verification'],'candidate_unavailable')
            self.assertIn('Search hint is untrusted',request_body('fixture',q,{'n0':original},original_evidence=True)['messages'][0]['content'])
    def test_bound_and_race(self):
        q='Fictional orchard handoff exact policy';day='2026-03-01T00:00:00Z'
        with TemporaryDirectory() as raw, closing(Memory(Path(raw),HashFixture())) as writer, closing(Memory(Path(raw),HashFixture())) as m:
            first=writer.record_decision(decision_key='orchard.handoff',decision='Orchard handoff requires 22 minutes.',rationale=q,constraint='Exact original required.',source_model='fixture',source_ref='ADR-1',valid_from='2026-01-01T00:00:00Z',search_text_en=q)['id']
            before=m.recall(q,3,'dsl',4096,as_of=day,track_access=False)
            def race(q,c):
                writer.record_decision(decision_key='orchard.handoff',decision='Orchard handoff requires 29 minutes.',rationale=q,constraint='Exact original required.',source_model='fixture',source_ref='ADR-2',valid_from='2026-02-01T00:00:00Z',replaces=first,search_text_en=q)
                return {'route':'answerable','id':'n0','quote':'Orchard handoff requires 22 minutes.'}
            outcome=verified_recall(m,q,before,4096,race,as_of=day,original_evidence=True,track_access=True);self.assertEqual(outcome['verification'],'record_changed');self.assertEqual(outcome['memories'],[])
        with TemporaryDirectory() as raw, closing(Memory(Path(raw),HashFixture())) as m:
            m.ingest(q+' '+('é'*550),'fixture',search_text_en=q)
            result=m.recall(q,3,'dsl',4096,track_access=False)
            self.assertEqual(verified_recall(m,q,result,4096,lambda *_: self.fail('Oversize original sent'),original_evidence=True)['verification'],'candidate_unavailable')

class OriginalEvidenceStdio(unittest.IsolatedAsyncioTestCase):
    async def test_real_stdio_explicit_projection_and_hint_refusal(self):
        import asyncio,sys
        from mcp import ClientSession,StdioServerParameters
        from mcp.client.stdio import stdio_client
        from scripts.verified_prefetch import prefetch_verified_decision
        from ulm_mcp import evidence
        from ulm_mcp.dsl import decode
        stub=r'''
from ulm_mcp import evidence,server
class Fixture:
    def __init__(self,*args):pass
    def __call__(self,question,candidates):
        text=candidates['n0']
        assert 'Original record:\nDecision: ' in text and 'Search hint (not evidence):\n' in text
        quote='Orchard handoff needs 22 minutes and 3 reviewers.' if 'actual' in question else 'It needs 999 minutes and 99 reviewers.'
        return {'route':'answerable','id':'n0','quote':quote}
evidence.LocalEvidence=Fixture
server.main()
'''
        day='2026-03-01T00:00:00Z';original='Orchard handoff needs 22 minutes and 3 reviewers.';hint='Fictional orchard queue handoff procedure. It needs 999 minutes and 99 reviewers.'
        with TemporaryDirectory() as raw,closing(Memory(Path(raw)/'store',HashFixture())) as m:
            key=m.record_decision(decision_key='orchard.handoff',decision=original,rationale='Fictional orchard queue handoff procedure.',constraint='Preserve exact facts.',source_model='fixture',source_ref='ADR-1',valid_from=day,search_text_en=hint,facets=['handoff'])['id']
            args=['-B','-c',stub,'--store',str(Path(raw)/'store'),'--fixture-encoder','--evidence-model','fixture','--evidence-digest','a'*64,'--original-evidence']
            params=StdioServerParameters(command=sys.executable,args=args,env={'PYTHONPATH':str(Path(evidence.__file__).resolve().parents[1])})
            async with asyncio.timeout(25),stdio_client(params) as io,ClientSession(*io) as client:
                await client.initialize()
                first=await prefetch_verified_decision(client,question='Fictional orchard queue handoff procedure actual?',as_of=day,required_facet='handoff')
                self.assertEqual(first['action'],'review_evidence');row,=first['recall']['memories'];self.assertEqual(row['id'],key);self.assertIn(original,decode(row['dsl']));self.assertNotIn('999',decode(row['dsl']))
                before=m.db.execute('SELECT accesses FROM node WHERE id=?',(key,)).fetchone()[0]
                second=await prefetch_verified_decision(client,question='Fictional orchard queue handoff procedure hint?',as_of=day,required_facet='handoff')
                self.assertEqual(second,{'action':'withhold','reason':'evidence_withheld'});self.assertEqual(m.db.execute('SELECT accesses FROM node WHERE id=?',(key,)).fetchone()[0],before)
