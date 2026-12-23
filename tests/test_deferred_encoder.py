import asyncio
import tempfile
from pathlib import Path
import threading
import unittest
from unittest.mock import patch

from ulm_mcp.encoder import DeferredNomic


class DeferredEncoderTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.model=Path(tmp.name)
        (self.model/"model.safetensors").touch()
        (self.model/"config.json").write_text('{"model_type":"nomic_bert"}')

    async def test_timeout_and_cancellation_share_one_load(self):
        release=threading.Event()
        entered=threading.Event()
        calls=[]
        class Fake:
            space="nomic-v1.5:matryoshka-256:synthetic"
            def encode(self,text,*,query=False):
                return [float(query)]*256
        def factory(*args):
            calls.append(args)
            entered.set()
            if not release.wait(5):
                raise TimeoutError("fixture release")
            return Fake()
        with patch("ulm_mcp.encoder.Nomic",side_effect=factory):
            obj=DeferredNomic(self.model,"synthetic",wait_seconds=.05)
            self.assertEqual(calls,[])
            try:
                first=asyncio.create_task(obj.ensure_ready())
                self.assertTrue(await asyncio.to_thread(entered.wait,2))
                another=asyncio.create_task(obj.ensure_ready())
                first.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await first
                with self.assertRaisesRegex(RuntimeError,"still loading"):
                    await another
                with self.assertRaisesRegex(RuntimeError,"has not loaded"):
                    obj.encode("no work")
                release.set()
                await asyncio.wait_for(asyncio.shield(obj._task),2)
                await asyncio.gather(obj.ensure_ready(),obj.ensure_ready())
                self.assertEqual(len(calls),1)
                self.assertEqual(obj.encode("after",query=True),[1.]*256)
            finally:
                release.set()

    async def test_failure_does_not_fall_back_or_retry(self):
        with patch("ulm_mcp.encoder.Nomic",side_effect=ImportError) as factory:
            obj=DeferredNomic(self.model,"synthetic")
            with self.assertLogs("ulm_mcp.encoder",level="ERROR"):
                with self.assertRaisesRegex(RuntimeError,"failed to load"):
                    await obj.ensure_ready()
            with self.assertRaisesRegex(RuntimeError,"failed to load"):
                await obj.ensure_ready()
            self.assertEqual(factory.call_count,1)
            with self.assertRaises(RuntimeError):
                obj.encode("no fallback")

    async def test_bad_checkpoint_fails_before_heavy_import(self):
        (self.model/"config.json").write_text('{"model_type":"other"}')
        with patch("ulm_mcp.encoder.Nomic") as factory:
            with self.assertRaisesRegex(ValueError,"native Nomic"):
                DeferredNomic(self.model,"synthetic")
            factory.assert_not_called()

    async def test_declared_checkpoint_revision_must_match_local_marker(self):
        marker = self.model / "VERSION"
        marker.write_text("revision-a\n", encoding="ascii")
        with patch("ulm_mcp.encoder.Nomic") as factory:
            with self.assertRaisesRegex(ValueError, "does not match"):
                DeferredNomic(self.model, "revision-b")
            factory.assert_not_called()
        self.assertEqual(DeferredNomic(self.model, "revision-a").space,
                         "nomic-v1.5:matryoshka-256:revision-a")

    async def test_present_malformed_marker_does_not_count_as_absent(self):
        marker = self.model / "VERSION"
        for contents in (b"", b"bad\xff", b"revision-a\nrevision-b", b"x"*1024):
            with self.subTest(contents=contents[:24]):
                marker.write_bytes(contents)
                with self.assertRaisesRegex(ValueError, "Invalid local model VERSION"):
                    DeferredNomic(self.model, "revision-a")
        marker.unlink()
        self.assertEqual(DeferredNomic(self.model, "revision-a").space,
                         "nomic-v1.5:matryoshka-256:revision-a")
