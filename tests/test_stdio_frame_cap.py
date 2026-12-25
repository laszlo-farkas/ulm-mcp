import asyncio
import os
import unittest
from unittest.mock import patch
from ulm_mcp import server

@unittest.skipUnless(os.name == "posix", "POSIX streaming selector adapter tests")
class FrameCapTests(unittest.TestCase):
    def run_case(self,case):
        async def drive():
            r,w=os.pipe()
            try:
                await case(server._SelectableStdin(r),w)
            finally:
                os.close(r)
                try:os.close(w)
                except OSError:pass
        with patch.object(server,'_STDIO_FRAME_MAX',64):
            asyncio.run(drive())

    def test_exact_limit_and_coalesced_lines(self):
        async def case(rd,w):
            os.write(w,b'x'*63+b'\n'+b'a\n'+b'b\r\n')
            self.assertEqual(await anext(rd),'x'*63+'\n')
            self.assertEqual(await anext(rd),'a\n')
            self.assertEqual(await anext(rd),'b\r\n')
        self.run_case(case)

    def test_oversize_complete_and_suffix_not_parsed(self):
        async def case(rd,w):
            os.write(w,b'x'*64+b'\n'+b'a\n')
            with self.assertRaisesRegex(ValueError,'input frame exceeds'):
                await anext(rd)
            self.assertEqual(len(rd.buffer),65)
        self.run_case(case)

    def test_oversize_unterminated(self):
        async def case(rd,w):
            os.write(w,b'x'*65)
            with self.assertRaisesRegex(ValueError,'input frame exceeds'):
                await anext(rd)
            self.assertEqual(len(rd.buffer),65)
        self.run_case(case)

    def test_exact_eof_and_unicode_split(self):
        async def case(rd,w):
            os.write(w,b'x'*61+b'\xc5')
            async def finish():
                await asyncio.sleep(.01)
                os.write(w,b'\x90\n')
            t=asyncio.create_task(finish())
            self.assertEqual(await anext(rd),'x'*61+'Ő\n')
            await t
            os.write(w,b'a'*64)
            # Exact-size non-LF EOF comes from raw stream compatibility.
            os.close(w)
            self.assertEqual(await anext(rd),'a'*64)
            with self.assertRaises(StopAsyncIteration):await anext(rd)
        self.run_case(case)

if __name__ == '__main__':unittest.main()
