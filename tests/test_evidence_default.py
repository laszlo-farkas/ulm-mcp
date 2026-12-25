import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ulm_mcp.encoder import HashFixture
from ulm_mcp.evidence import LocalEvidence, exact_source_requested, validate, verified_recall
from ulm_mcp.storage import Memory


class EvidenceTests(unittest.TestCase):
    def test_hungarian_source_forms_and_negative_controls(self):
        for prompt in ("Mi a North Lantern eredeti kódneve?",
                       "A North Lantern kódneve mi pontosan?",
                       "Hogyan írták szó szerint a Kék Duna Műhely kódnevét?"):
            self.assertTrue(exact_source_requested(prompt))
        for prompt in ("Mennyi a pontos ár?", "What is the original deposit?", "Mennyi a kapacitás?"):
            self.assertFalse(exact_source_requested(prompt))

    def test_incompatible_condition_in_verbatim_quote(self):
        c={"n0":"North Lantern: Rain rehearsal limit is 8 crates."}
        v={"route":"answerable","id":"n0","quote":c["n0"]}
        self.assertEqual(validate(v,"North Lantern heat rehearsal limit?",c)["route"],"insufficient")
        self.assertEqual(validate(v,"North Lantern rain rehearsal limit?",c)["route"],"answerable")
        self.assertEqual(validate({**v,"quote":"Invented rehearsals cost something."},"heat rehearsal",c)["route"],"invalid")

    def test_does_not_substitute_the_longer_project_name(self):
        c={"n0":"Pine Wheel Studio has 22 desks.",
           "n1":"Pine Wheel Studio Archive membership costs 26 euros. The flood rehearsal limit is 15 desks."}
        v={"route":"answerable","id":"n1","quote":"flood rehearsal limit is 15 desks."}
        self.assertEqual(validate(v,"Pine Wheel Studio flood rehearsal limit?",c)["route"],"insufficient")
        self.assertEqual(validate(v,"Pine Wheel Studio Archive flood rehearsal limit?",c)["route"],"answerable")
        self.assertEqual(validate(v,"Pine Wheel Studio or Pine Wheel Studio Archive?",c)["route"],"insufficient")

    def test_wrong_digest_prevents_post_and_connection_failure_withholds(self):
        target=LocalEvidence("model:tag","a"*64)
        with patch.object(target,"_request",return_value={"models":[{"name":"model:tag","digest":"b"*64}]}) as request:
            self.assertEqual(target("what",{"n0":"private"})["route"],"unavailable")
            self.assertEqual(request.call_count,1)
            self.assertEqual(request.call_args.args,("GET","/api/tags"))
            self.assertIn("deadline",request.call_args.kwargs)
        with patch.object(target,"_request",side_effect=TimeoutError):
            self.assertEqual(target("what",{"n0":"private"})["route"],"unavailable")

    def test_raw_source_route_requires_verbatim_pointer_to_requested_property(self):
        question="What is the exact original Hungarian code name?"
        parts=[
            ("The meeting room seats 18 people.", "insufficient"),
            ("The exact code name is not recorded in the original note.", "insufficient"),
            ("The exact phrase requires the original note.", "insufficient"),
            ("The original note is available here. The exact code name is unknown.", "insufficient"),
            ("The exact code name requires the original note.", "open_original"),
            ("Az eredeti jegyzetben található a pontos magyar kódnév.", "open_original"),
        ]
        candidate=" ".join(sent for sent,_ in parts)
        for quote, route in parts:
            with self.subTest(quote=quote):
                decision={"route":"open_original","id":"n0","quote":quote}
                self.assertEqual(validate(decision,question,{"n0":candidate})["route"],route)

    def test_pinned_model_supplies_only_a_verified_candidate(self):
        question="What is the rain rehearsal limit?"
        note="Rain rehearsal limit is 8 crates."
        target=LocalEvidence("demo:tag","a"*64)
        response={"model":"demo:tag","done":True,"message":{
            "content":json.dumps({"route":"answerable","id":"n0","quote":note})}}
        with patch.object(target,"_request",side_effect=[
            {"models":[{"name":"demo:tag","digest":"a"*64}]},response,
            {"models":[{"name":"demo:tag","digest":"a"*64}]}]) as request:
            self.assertEqual(target(question,{"n0":note})["route"],"answerable")
            self.assertEqual([x.args[:2] for x in request.call_args_list],[("GET","/api/tags"),("POST","/api/chat"),("GET","/api/tags")])
            self.assertEqual(len({x.kwargs["deadline"] for x in request.call_args_list}),1)

    def test_observable_digest_drift_and_duplicate_tag_withhold(self):
        question="What is the rain rehearsal limit?"
        note="Rain rehearsal limit is 8 crates."
        target=LocalEvidence("demo:tag","a"*64)
        good={"models":[{"name":"demo:tag","digest":"a"*64}]}
        bad={"models":[{"name":"demo:tag","digest":"b"*64}]}
        response={"model":"demo:tag","done":True,"message":{"content":json.dumps({"route":"answerable","id":"n0","quote":note})}}
        with patch.object(target,"_request",side_effect=[good,response,bad]) as request:
            self.assertEqual(target(question,{"n0":note})["route"],"unavailable")
            self.assertEqual(request.call_count,3)
        with patch.object(target,"_request",return_value={"models":good["models"]+bad["models"]}) as request:
            self.assertEqual(target(question,{"n0":note})["route"],"unavailable")
            self.assertEqual(request.call_count,1)

    def test_withheld_evidence_and_original_handle(self):
        with tempfile.TemporaryDirectory() as root:
            m=Memory(Path(root),HashFixture())
            try:
                original="Exact approval codename is Csillag–94."
                summary="Exact approval codename requires the original note."
                key=m.ingest(original,"fixture",search_text_en=summary)["id"]
                recall=m.recall("Exact approval codename requires the original note.",2,"dsl",1024,track_access=False)
                self.assertEqual(recall["memories"][0]["id"],key)
                def choose(q,c):
                    self.assertEqual(c,{"n0":summary})
                    return {"route":"open_original","id":"n0","quote":summary}
                linked=verified_recall(m,"What is the exact codename?",recall,1024,choose)
                self.assertEqual(linked["verification"],"open_original")
                self.assertEqual(linked["memories"][0]["id"],key)
                self.assertNotIn("dsl",linked["memories"][0])
                self.assertEqual(m.source(key)["sources"][0]["content"],original)
                absent=verified_recall(m,"What is the fee?",recall,1024,lambda q,c:{"route":"unavailable"})
                self.assertEqual(absent["verification"],"unavailable")
                self.assertEqual(absent["memories"],[])
                self.assertEqual(m.db.execute("SELECT accesses FROM node").fetchone()[0],1)
                m.mark_delivered(linked["memories"])
                self.assertEqual(m.db.execute("SELECT accesses FROM node").fetchone()[0],2)
                budget=verified_recall(m,"What is the exact codename?",recall,256,choose)
                self.assertLessEqual(len(json.dumps(budget,ensure_ascii=False,separators=(",",":")).encode()),256)
            finally:
                m.close()

    def test_conflict_never_enters_single_candidate_verification(self):
        settled={"memories":[{"id":"a"},{"id":"b"}],"conflicts":[{"ids":["a","b"]}]}
        result=verified_recall(None,"question",settled,900,
                              lambda q,c:self.fail("Conflict must not be sent to a verifier"))
        self.assertEqual(result["memories"],settled["memories"])
        self.assertEqual(result["verification"],"conflict_requires_review")


if __name__ == "__main__":
    unittest.main()
