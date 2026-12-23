"""Offline dashboard regression tests; no ULM-MCP package installation required."""
from pathlib import Path
import copy
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

import build_observatory as obs


class ObservatoryTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        (self.root/"benchmarks").mkdir()
        (self.root/"dashboard").mkdir()
        for name in obs.PINS:
            shutil.copyfile(obs.ROOT/"benchmarks"/name,self.root/"benchmarks"/name)
        shutil.copyfile(Path(obs.__file__),self.root/"dashboard/build_observatory.py")

    def tearDown(self):
        self.temp.cleanup()

    def fixture(self,name):
        return obs.public_fixture(self.root,name)

    def test_exact_context_sums_and_negative_controls(self):
        rows,controls=obs.context_groups(self.fixture("results.json"))
        self.assertEqual(rows,[(0,3912,5260,556),(24,26436,5260,556),(96,94116,5260,556)])
        self.assertEqual(controls,(4,2,2))
        self.assertEqual([obs.pct(a,b) for _,a,b,_ in rows],
                         ["34.46% larger","80.10% smaller","94.41% smaller"])

    def test_exact_native_sums(self):
        rows=obs.native_groups(self.fixture("native-results.json"),"native-scripted-transport-v1",(0,24,96))
        rows+=obs.native_groups(self.fixture("native-long-results.json"),"native-scripted-long-context-v1",(384,))
        self.assertEqual(rows,[(0,167052,168568,163360),(24,190344,168568,163360),
                               (96,260328,168568,163360),(384,541404,168568,163360)])
        self.assertEqual([obs.pct(a,b) for _,a,b,_ in rows],
                         ["0.91% larger","11.44% smaller","35.25% smaller","68.86% smaller"])

    def test_sample_deterministic_and_offline(self):
        rendered=obs.render_report(self.root)
        self.assertEqual(rendered,obs.render_report(self.root))
        self.assertEqual(rendered,(obs.ROOT/"dashboard/observatory.html").read_text())
        self.assertEqual(rendered.count('<meter class='),21)
        self.assertIn("Empty is the no-evidence control",rendered)
        self.assertIn("372,836 bytes smaller",rendered)
        self.assertIn("billed tokens unavailable",rendered)
        self.assertIn("default-src 'none'",rendered)
        self.assertNotRegex(rendered,re.compile(r"<\s*(script|iframe|form|input|img|link)\b",re.I))
        self.assertNotRegex(rendered,re.compile(r"https?://|url\(",re.I))
        # Raw project identifiers and exact timestamps are not rendered.
        self.assertNotIn("orchard",rendered.lower())
        self.assertNotIn("lighthouse",rendered.lower())
        self.assertNotIn("2026-01-15",rendered)

    def test_unknown_fixture_filename_not_read(self):
        with self.assertRaises(ValueError):
            obs.public_fixture(self.root,"../secret.json")

    def test_mutated_file_fails_without_emitting_output(self):
        p=self.root/"benchmarks/results.json"
        p.write_bytes(p.read_bytes()+b" ")
        result=subprocess.run([sys.executable,str(self.root/"dashboard/build_observatory.py")],
                              capture_output=True,text=True)
        self.assertNotEqual(result.returncode,0)
        self.assertIn("differs from reviewed public fixture",result.stderr)
        self.assertFalse((self.root/"dashboard/observatory.html").exists())

    def test_malformed_billed_and_nonpublic_shapes_preserve_existing(self):
        target=self.root/"dashboard/observatory.html"
        target.write_text("unchanged")
        for payload in (b"{broken", b'{"billed_tokens": 123}', b'{"project":"private"}'):
            with self.subTest(payload=payload):
                (self.root/"benchmarks/native-results.json").write_bytes(payload)
                result=subprocess.run([sys.executable,str(self.root/"dashboard/build_observatory.py")],
                                      capture_output=True,text=True)
                self.assertNotEqual(result.returncode,0)
                self.assertEqual(target.read_text(),"unchanged")
                self.assertNotIn("private",result.stderr)

    def test_missing_and_oversized_inputs(self):
        p=self.root/"benchmarks/native-long-results.json"
        p.unlink()
        with self.assertRaises(ValueError):
            obs.render_report(self.root)
        p.write_bytes(b"x"*(obs.LIMIT+1))
        with self.assertRaisesRegex(ValueError,"too large"):
            obs.render_report(self.root)

    def test_symlink_rejected_even_with_exact_bytes(self):
        p=self.root/"benchmarks/results.json"
        p.unlink()
        p.symlink_to(obs.ROOT/"benchmarks/results.json")
        with self.assertRaisesRegex(ValueError,"ordinary public fixture"):
            obs.render_report(self.root)

    def test_context_schema_evidence_and_duplicate_rejected(self):
        d=self.fixture("results.json")
        for mutate in (lambda x:x.update(private="non-public"),
                       lambda x:x["rows"][0].update(memory_source_exact=False),
                       lambda x:x["rows"][0].update(no_memory_source_exact=True),
                       lambda x:x["rows"][0].update(full_context_bytes=True),
                       lambda x:x["rows"].__setitem__(1,copy.deepcopy(x["rows"][0])),
                       lambda x:x.update(billed_tokens=10),
                       lambda x:x.update(empty_store_controls=0)):
            copy_d=copy.deepcopy(d); mutate(copy_d)
            with self.assertRaises(ValueError):
                obs.context_groups(copy_d)

    def test_native_schema_wrong_protocol_and_missing_egress_rejected(self):
        d=self.fixture("native-results.json")
        for mutate in (lambda x:x.update(protocol="live"),
                       lambda x:x["egress_probe"].update(other_loopback_port_blocked=False),
                       lambda x:x["rows"][0]["arms"]["memory"].update(request_body_bytes=1),
                       lambda x:x.update(scripted_acknowledgements=35),
                       lambda x:x.update(actual_provider_calls=1),
                       lambda x:x.update(billed_tokens=1)):
            copy_d=copy.deepcopy(d); mutate(copy_d)
            with self.assertRaises(ValueError):
                obs.native_groups(copy_d,"native-scripted-transport-v1",(0,24,96))

    def test_check_does_not_replace_mismatched_sample(self):
        target=self.root/"dashboard/observatory.html"
        target.write_text("changed")
        result=subprocess.run([sys.executable,str(self.root/"dashboard/build_observatory.py"),"--check"],
                              capture_output=True,text=True)
        self.assertNotEqual(result.returncode,0)
        self.assertEqual(target.read_text(),"changed")


if __name__=="__main__":
    unittest.main()
