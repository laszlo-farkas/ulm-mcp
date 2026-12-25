import errno
import os
import socket
import unittest
from unittest.mock import patch
from ulm_mcp import server

@unittest.skipUnless(os.name=='posix' and hasattr(socket,'AF_UNIX'),'POSIX descriptor ownership tests')
class DiagnosticOwnership(unittest.TestCase):
    def pair(self):
        try:return socket.socketpair()
        except OSError as e:self.skipTest('Unix socketpair unavailable: '+type(e).__name__)

    def test_positive_same_socket_alias_and_different_peer(self):
        a,b=self.pair()
        with a,b:
            same=os.fstat(a.fileno())
            other=os.fstat(b.fileno())
            self.assertTrue(server._same_descriptor_object(same,os.fstat(a.fileno())))
            self.assertFalse(server._same_descriptor_object(same,other))
            with patch.object(server.os,'fstat',side_effect=lambda fd: {0:other,1:same,2:same}[fd]):
                self.assertTrue(server._known_stdio_diagnostic_alias())
            with patch.object(server.os,'fstat',side_effect=lambda fd: {0:same,1:same,2:other}[fd]):
                self.assertFalse(server._known_stdio_diagnostic_alias())

    def test_positive_same_pipe_duplicate(self):
        r,w=os.pipe();d=os.dup(w)
        try:
            self.assertTrue(server._same_descriptor_object(os.fstat(w),os.fstat(d)))
            snapshots={0:os.fstat(r),1:os.fstat(w),2:os.fstat(d)}
            with patch.object(server.os,'fstat',side_effect=snapshots.__getitem__):
                self.assertTrue(server._known_stdio_diagnostic_alias())
        finally:os.close(r);os.close(w);os.close(d)

    def test_failed_probe_untaken_duplicate_closed(self):
        a,b=self.pair();dup=[]
        def fail(*args,**kw):
            dup.append(kw['fileno']);raise OSError(errno.ENOTSOCK,'synthetic failure before ownership')
        with a,b,patch.object(server.socket,'socket',side_effect=fail):
            self.assertFalse(server._connected_unix_stream(a.fileno()))
            self.assertTrue(os.get_blocking(a.fileno()))
            with self.assertRaises(OSError):os.fstat(dup[0])

    def test_failed_probe_different_object_reuse_not_closed(self):
        a,b=self.pair();r,w=os.pipe();dup=[]
        def fail(*args,**kw):
            fd=kw['fileno'];os.close(fd);os.dup2(r,fd);dup.append(fd)
            raise OSError(errno.ENOTSOCK,'synthetic different descriptor reuse')
        try:
            with a,b,patch.object(server.socket,'socket',side_effect=fail):
                self.assertFalse(server._connected_unix_stream(a.fileno()))
                self.assertTrue(server._same_descriptor_object(os.fstat(r),os.fstat(dup[0])))
                self.assertTrue(os.get_blocking(a.fileno()))
        finally:
            if dup:os.close(dup[0])
            os.close(r);os.close(w)

    def test_restore_query_error_reported_and_not_retried(self):
        with patch.object(server.os,'get_blocking',side_effect=OSError(errno.EIO,'synthetic query')) as query:
            with patch.object(server.os,'set_blocking') as restore:
                with self.assertLogs('ulm_mcp.server',level='ERROR') as logs:
                    with self.assertRaises(OSError):
                        server._restore_protocol_blocking(123,True,if_changed=True)
                self.assertEqual(query.call_count,1)
                restore.assert_not_called()
                self.assertIn('Stdio protocol descriptor flag restoration failed',logs.output[0])

if __name__=='__main__':unittest.main()
