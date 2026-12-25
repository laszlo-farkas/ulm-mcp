import os
import socket
import unittest
from unittest.mock import patch
from ulm_mcp import server
import anyio

@unittest.skipUnless(os.name=='posix' and hasattr(socket,'AF_UNIX'),'POSIX Unix socket descriptor controls')
class SocketScopeTests(unittest.TestCase):
    def pair(self,kind=socket.SOCK_STREAM):
        try:return socket.socketpair(socket.AF_UNIX,kind)
        except OSError as e:self.skipTest('Unix socketpair kind unavailable: '+type(e).__name__)

    def test_connected_stream_and_shared_flag_scope(self):
        a,b=self.pair()
        with a,b,os.fdopen(os.dup(b.fileno()),'w',encoding='utf-8') as protocol:
            self.assertTrue(server._connected_unix_stream(b.fileno()))
            self.assertTrue(os.get_blocking(b.fileno()))
            with patch.object(server,'_sdk_stdin',return_value=server._SelectableStdin(b.fileno())):
                with server._sdk_stdout(protocol,anyio) as stdout:
                    self.assertIsInstance(stdout,server._SelectableStdout)
                    self.assertFalse(os.get_blocking(b.fileno()))
                    with server._sdk_input() as inp:
                        self.assertIsInstance(inp,server._SelectableStdin)
                        self.assertFalse(os.get_blocking(b.fileno()))
                    self.assertFalse(os.get_blocking(b.fileno()))
                self.assertTrue(os.get_blocking(b.fileno()))

    def test_inspection_preserves_flags_and_global_timeout(self):
        a,b=self.pair()
        prior=socket.getdefaulttimeout()
        try:
            socket.setdefaulttimeout(.25)
            for blocking in (True,False):
                os.set_blocking(b.fileno(),blocking)
                self.assertTrue(server._connected_unix_stream(b.fileno()))
                self.assertEqual(os.get_blocking(b.fileno()),blocking)
                self.assertEqual(socket.getdefaulttimeout(),.25)
        finally:
            socket.setdefaulttimeout(prior);a.close();b.close()

    def test_datagram_and_unconnected_stream_fallback(self):
        a,b=self.pair(socket.SOCK_DGRAM)
        with a,b,os.fdopen(os.dup(b.fileno()),'w',encoding='utf-8') as protocol:
            self.assertFalse(server._connected_unix_stream(b.fileno()))
            with server._sdk_stdout(protocol,anyio) as stdout:self.assertNotIsInstance(stdout,server._SelectableStdout)
            self.assertTrue(os.get_blocking(b.fileno()))
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as unconnected:
            self.assertFalse(server._connected_unix_stream(unconnected.fileno()))

    def test_pipe_input_preserves_original_blocking_and_exception_cleanup(self):
        r,w=os.pipe()
        try:
            for blocking in (True,False):
                os.set_blocking(r,blocking)
                with patch.object(server,'_sdk_stdin',return_value=server._SelectableStdin(r)):
                    with self.assertRaises(RuntimeError):
                        with server._sdk_input():
                            self.assertFalse(os.get_blocking(r));raise RuntimeError('fixture')
                self.assertEqual(os.get_blocking(r),blocking)
        finally:os.close(r);os.close(w)

if __name__=='__main__':unittest.main()
