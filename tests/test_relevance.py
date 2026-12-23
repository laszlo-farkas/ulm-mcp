import unittest

from ulm_mcp.relevance import passes_direct_gate


class RelevanceTests(unittest.TestCase):
    def test_known_bad_score_and_boundary(self):
        space = "nomic-v1.5:matryoshka-256:example"
        self.assertFalse(passes_direct_gate(space,.385,0))
        self.assertFalse(passes_direct_gate(space,.5499,0))
        self.assertTrue(passes_direct_gate(space,.55,0))
        self.assertFalse(passes_direct_gate(space,.44,2))
        self.assertTrue(passes_direct_gate(space,.45,1))
        self.assertTrue(passes_direct_gate(space,.59,0))
        self.assertFalse(passes_direct_gate(space,float("nan"),10))

    def test_fixture_behavior_is_not_calibrated_with_nomic_scores(self):
        self.assertTrue(passes_direct_gate("hash-lexical-fixture-v1:256",.25,0))
        self.assertFalse(passes_direct_gate("hash-lexical-fixture-v1:256",.249,1))


class GroundedConsumerTests(unittest.TestCase):
    def test_no_evidence_or_withheld_conflict_never_goes_to_generation(self):
        from ulm_mcp.grounding import memory_only_route

        empty = {"mode":"dsl","memories":[]}
        self.assertEqual(memory_only_route(empty),{"action":"abstain","reason":"no_relevant_memory"})
        self.assertEqual(memory_only_route({**empty,"budget_limited":True})["reason"],"budget_limited")
        self.assertEqual(memory_only_route({**empty,"conflicts_omitted":True,"memories":[{}]}),
                         {"action":"abstain","reason":"conflict_withheld"})

    def test_routes_visible_conflict_separately_and_requires_text_mode(self):
        from ulm_mcp.grounding import memory_only_route

        self.assertEqual(memory_only_route({"mode":"dsl","memories":[{}],"conflicts":[{}]})["action"],
                         "report_conflict")
        self.assertEqual(memory_only_route({"mode":"hybrid","memories":[{}]})["action"],"generate")
        self.assertEqual(memory_only_route({"mode":"latent","memories":[{}]})["reason"],"unusable_evidence")


class IntegratedNomicGate(unittest.TestCase):
    def test_graph_cannot_resurrect_rejected_seeds_but_anchored_paraphrases_stay(self):
        import math
        from pathlib import Path
        import tempfile
        from ulm_mcp.storage import Memory

        class Fixture:
            space = "nomic-v1.5:matryoshka-256:controlled"
            def encode(self, text, *, query=False):
                if not query:
                    return [1.0,0.0]+[0.0]*254 if "registry" in text else [0.0,0.0,1.0]+[0.0]*253
                cosine = .58 if "review" in text else .39
                return [cosine,math.sqrt(1-cosine*cosine)]+[0.0]*254

        with tempfile.TemporaryDirectory() as tmp:
            store=Memory(Path(tmp),Fixture())
            try:
                first=store.ingest("registry final gate","test")["id"]
                second=store.ingest("blue lamp till noon","test")["id"]
                store.associate(first,second,.95)
                self.assertEqual(store.recall("feldspar color",2,"dsl",1000)["memories"],[])
                accepted=store.recall("review approval",2,"dsl",1000)["memories"]
                self.assertEqual([x["id"] for x in accepted],[first,second])
                self.assertEqual(accepted[1]["via"],"linked")
            finally:
                store.close()
