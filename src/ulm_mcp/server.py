"""CLI entry point. Keep stdout reserved before importing embedding dependencies."""
from __future__ import annotations

import argparse
import asyncio
from contextlib import contextmanager
import errno
import logging
import os
from pathlib import Path
import re
import signal
import socket
import stat
import sys
import threading


# Raw bytes in one POSIX streaming frame, including its LF/CRLF if present.
# Tool fields are far smaller than this conservative transport ceiling.
_STDIO_FRAME_MAX = 1024 * 1024


class _SelectableStdin:
    """Cancellable POSIX stream input for the SDK's async line reader.

    The default SDK wraps blocking stdin in an AnyIO worker. Cancelling
    that worker's await cannot necessarily interrupt an open pipe read.
    Wait for selector readiness instead. The adapter does not close or own
    descriptor flags; the scoped CLI wrapper may set nonblocking mode. The
    CLI is the sole stdin reader.
    """
    def __init__(self, fd):
        self.fd = fd
        self.buffer = bytearray()
        self.eof = False

    def __aiter__(self):
        return self

    async def __anext__(self):
        loop = asyncio.get_running_loop()
        # Search only newly received bytes while awaiting this single frame.
        # A previous call may have left complete frames in the buffer.
        scanned = 0
        while True:
            newline = self.buffer.find(b"\n", scanned)
            if newline >= 0:
                if newline + 1 > _STDIO_FRAME_MAX:
                    raise ValueError("POSIX stdio input frame exceeds 1048576 bytes")
                line = bytes(self.buffer[:newline + 1])
                del self.buffer[:newline + 1]
                return line.decode("utf-8", errors="replace")
            if len(self.buffer) > _STDIO_FRAME_MAX:
                # Close this stream through the SDK task-group unwind. Do not
                # parse a prefix, consume a suffix, or echo untrusted input.
                raise ValueError("POSIX stdio input frame exceeds 1048576 bytes")
            if self.eof:
                if self.buffer:
                    line = bytes(self.buffer)
                    self.buffer.clear()
                    return line.decode("utf-8", errors="replace")
                raise StopAsyncIteration
            scanned = len(self.buffer)
            ready = loop.create_future()

            def readable():
                if not ready.done():
                    ready.set_result(None)

            loop.add_reader(self.fd, readable)
            try:
                await ready
            finally:
                # AnyIO level cancellation must release the registration;
                # no blocked stdin-reader thread is left to join.
                loop.remove_reader(self.fd)
            try:
                chunk = os.read(self.fd, min(65536, _STDIO_FRAME_MAX + 1 - len(self.buffer)))
            except BlockingIOError:
                continue
            if chunk:
                self.buffer.extend(chunk)
            else:
                self.eof = True


def _sdk_stdin():
    # Use cancellable stream input on POSIX pipes, sockets and terminals.
    # Preserve the SDK fallback for regular-file input/other platforms.
    if os.name == "posix":
        fd = sys.stdin.fileno()
        mode = os.fstat(fd).st_mode
        if stat.S_ISFIFO(mode) or stat.S_ISSOCK(mode) or os.isatty(fd):
            return _SelectableStdin(fd)
    return None


def _same_descriptor_object(left, right):
    # Positive kernel-object identity, not proof of an open-file-description
    # alias or a portable way to discover all aliases. Unknown inode values
    # are not positive evidence.
    return (left.st_ino != 0 and right.st_ino != 0
            and left.st_dev == right.st_dev and left.st_ino == right.st_ino
            and stat.S_IFMT(left.st_mode) == stat.S_IFMT(right.st_mode))


def _known_stdio_diagnostic_alias():
    # A positively identified same pipe/socket as stderr cannot be reserved
    # solely for the protocol. Fail before opening a store or changing flags;
    # never echo an error onto the known contaminated stream.
    if os.name != "posix":
        return False
    try:
        diagnostic = os.fstat(2)
    except OSError:
        return False
    for fd in (0, 1):
        try:
            protocol = os.fstat(fd)
        except OSError:
            # Unknown/invalid descriptors retain their existing startup
            # path; still check the other reserved descriptor.
            continue
        if ((stat.S_ISFIFO(protocol.st_mode) or stat.S_ISSOCK(protocol.st_mode))
                and _same_descriptor_object(protocol, diagnostic)):
            return True
    return False


def _restore_protocol_blocking(fd, blocking, *, if_changed=False):
    try:
        if not if_changed or os.get_blocking(fd) != blocking:
            os.set_blocking(fd, blocking)
    except OSError:
        # A deferred real signal can otherwise supersede this exception.
        # Report failure before replay; do not claim flags were restored.
        logging.getLogger(__name__).error("Stdio protocol descriptor flag restoration failed")
        raise


def _connected_unix_stream(fd):
    # Inspect only an inherited descriptor. Never create/connect a remote
    # endpoint. The duplicate owns its own lifetime, not the original fd.
    original = os.fstat(fd)
    if not stat.S_ISSOCK(original.st_mode):
        return False
    blocking = os.get_blocking(fd)
    duplicate = os.dup(fd)
    try:
        try:
            probe = socket.socket(fileno=duplicate)
        except OSError:
            return False
        with probe:
            duplicate = None
            try:
                if (probe.family != socket.AF_UNIX
                        or probe.getsockopt(socket.SOL_SOCKET, socket.SO_TYPE) != socket.SOCK_STREAM):
                    return False
                probe.getpeername()
                return True
            except OSError:
                return False
    finally:
        try:
            if duplicate is not None:
                # A failed constructor may or may not have taken ownership.
                # Never blindly close a reused raw descriptor number. Under
                # sole descriptor ownership this check excludes a known
                # different kernel object; it is not an atomic OFD proof.
                try:
                    current = os.fstat(duplicate)
                except OSError as exc:
                    if exc.errno != errno.EBADF:
                        raise
                else:
                    if _same_descriptor_object(original, current):
                        os.close(duplicate)
                    elif original.st_ino == 0 or current.st_ino == 0:
                        raise RuntimeError("Cannot confirm failed socket probe descriptor ownership")
        finally:
            # Python's default socket timeout can affect shared flags.
            _restore_protocol_blocking(fd, blocking, if_changed=True)


@contextmanager
def _nonblocking_protocol_fd(fd):
    # Flags belong to the inherited open-file description, including its
    # duplicates. Only the reserved reader/writer may use this description.
    blocking = os.get_blocking(fd)
    if blocking:
        os.set_blocking(fd, False)
    try:
        yield
    finally:
        if blocking:
            _restore_protocol_blocking(fd, True)


@contextmanager
def _sdk_input():
    adapter = _sdk_stdin()
    if adapter is not None:
        fd = adapter.fd
        if stat.S_ISFIFO(os.fstat(fd).st_mode) or _connected_unix_stream(fd):
            # A spurious selector wakeup must not trap the main loop in a
            # blocking read. TTY/other socket kinds retain their old path:
            # in particular a TTY may share its flags with SDK fallback output.
            with _nonblocking_protocol_fd(fd):
                yield adapter
            return
    yield adapter


class _SelectableStdout:
    """Single SDK protocol writer on a reserved nonblocking POSIX stream."""
    def __init__(self, fd):
        self.fd = fd

    async def write(self, text):
        data = memoryview(text.encode("utf-8"))
        loop = asyncio.get_running_loop()
        while data:
            try:
                written = os.write(self.fd, data)
            except BlockingIOError:
                ready = loop.create_future()

                def writable():
                    if not ready.done():
                        ready.set_result(None)

                loop.add_writer(self.fd, writable)
                try:
                    await ready
                finally:
                    # Cancellation can leave a partial protocol frame. Never
                    # treat it as a delivered reply or resume it after stop.
                    loop.remove_writer(self.fd)
                continue
            if written <= 0:
                raise OSError("Protocol pipe made no write progress")
            data = data[written:]
        return len(text)

    async def flush(self):
        # No Python text buffering: write() has emitted the entire frame.
        return None


@contextmanager
def _sdk_stdout(protocol, anyio):
    # The CLI reserves this descriptor as its sole MCP output, separate from
    # diagnostic fd 1. Use the same writer for a reserved POSIX pipe or a
    # connected Unix stream socket, not datagrams/other sockets/TTY/files.
    if os.name == "posix":
        fd = protocol.fileno()
        if stat.S_ISFIFO(os.fstat(fd).st_mode) or _connected_unix_stream(fd):
            with _nonblocking_protocol_fd(fd):
                yield _SelectableStdout(fd)
            return
    yield anyio.wrap_file(protocol)


async def serve(args, protocol, bearer):
    import anyio
    from mcp.server.stdio import stdio_server

    from .app import create_server, maintenance
    from .encoder import DeferredNomic, HashFixture
    from .evidence import LocalEvidence
    from .storage import Memory
    from .compute import ComputeOwner
    from .verification import VerifierOwner
    from concurrent.futures import ThreadPoolExecutor

    # Leave headroom for localhost HTTP clients that default to a 5s read
    # timeout. The shared load continues when this wait expires.
    wait_seconds = 2.0 if args.transport == "streamable-http" else 10.0
    # One executor owns model initialization and every MCP embedding call.
    pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ulm-embedding")
    encoder = (HashFixture() if args.fixture_encoder else
               DeferredNomic(args.model_path, args.model_id, wait_seconds=wait_seconds, executor=pool))
    evidence = (LocalEvidence(args.evidence_model,args.evidence_digest,args.evidence_port)
                if args.evidence_model and not args.no_evidence_check else None)
    if args.original_evidence:
        evidence.original_evidence=True
    memory = Memory(args.store, encoder)
    owner = ComputeOwner(encoder, executor=pool)
    verifier_owner = VerifierOwner(evidence) if evidence is not None else None

    def request_stop_all():
        owner.request_stop()
        if verifier_owner is not None:
            verifier_owner.request_stop()

    def begin_close_all():
        owner.begin_close()
        if verifier_owner is not None:
            verifier_owner.begin_close()

    deferred_signals = []
    original_handlers = {}
    try:
        server = create_server(memory, allow_archive=args.allow_archive, evidence=evidence,
                               ensure_encoder=getattr(encoder, "ensure_ready", None),
                               original_evidence=args.original_evidence, compute_owner=owner, verifier_owner=verifier_owner)
        async with maintenance(memory, interval=args.consolidate_every, allow_archive=args.allow_archive,
                               should_stop=lambda: owner.stop_requested):
            if args.transport == "stdio":
                # Use the same SDK protocol/session, with cancellation-aware
                # input on POSIX streams. A signal while stdin remains open
                # must not wait for a default blocking input worker to return.
                loop = asyncio.get_running_loop()
                scope = anyio.CancelScope()

                def stop_stdio():
                    begin_close_all()
                    scope.cancel()

                if threading.current_thread() is threading.main_thread():
                    def defer_stdio_exit(signum, _frame):
                        if not deferred_signals:
                            deferred_signals.append(signum)
                        request_stop_all()
                        loop.call_soon_threadsafe(stop_stdio)
                    for signum in (signal.SIGTERM, signal.SIGINT):
                        original_handlers[signum] = signal.signal(signum, defer_stdio_exit)

                # The scope suppresses its OWN cancellation on signal. It
                # surrounds the transport as well as SDK core.run so both
                # reader/writer and in-flight request tasks unwind. The outer
                # owner/store finally is outside the cancelled scope.
                # The reserved POSIX output pipe is also cancellation-aware:
                # a parent that stops draining stdout must not keep an SDK
                # writer's blocking AnyIO thread alive before owner cleanup.
                # Output is the outer flag owner. On a shared duplex Unix
                # socket input observes the already nonblocking description;
                # it must not restore blocking before output finishes.
                with _sdk_stdout(protocol, anyio) as stdout, _sdk_input() as stdin:
                    with scope:
                        async with stdio_server(stdin=stdin, stdout=stdout) as (read, write):
                            core = server._mcp_server
                            await core.run(read, write, core.create_initialization_options())
            else:
                import uvicorn
                from .http import LocalBearer

                wrapped = LocalBearer(server.streamable_http_app(), bearer)
                config = uvicorn.Config(wrapped, host="127.0.0.1", port=args.port,
                    proxy_headers=False, access_log=False, server_header=False,
                    log_level="warning", limit_concurrency=32, timeout_graceful_shutdown=2.0)
                loop = asyncio.get_running_loop()
                class EarlyStopServer(uvicorn.Server):
                    def handle_exit(self, sig, frame):
                        # Actual first signal, not the later replay after HTTP
                        # transport drain. Check-open stops new work immediately.
                        request_stop_all()
                        loop.call_soon_threadsafe(begin_close_all)
                        super().handle_exit(sig, frame)
                web = EarlyStopServer(config)
                # Uvicorn restores and replays its captured signal before
                # returning. Defer that replay until the owner/store finally
                # block runs; otherwise default SIGTERM kills this process
                # before the explicit compute drain can be observed.
                if threading.current_thread() is threading.main_thread():
                    def defer_exit(signum, _frame):
                        deferred_signals.append(signum)
                        request_stop_all()
                        loop.call_soon_threadsafe(begin_close_all)
                        web.should_exit = True
                    for signum in (signal.SIGTERM, signal.SIGINT):
                        original_handlers[signum] = signal.signal(signum, defer_exit)
                await web.serve()
    finally:
        try:
            begin_close_all()
            try:
                try:
                    await owner.close()
                except TimeoutError:
                    # Native owner has no DB authority after begin_close.
                    logging.getLogger(__name__).error(
                        "Embedding drain incomplete; store admission closed. Native worker may still be running; supervisor termination may be required.")
                    raise RuntimeError("Embedding drain incomplete; native worker may still be running") from None
                finally:
                    if verifier_owner is not None:
                        try:
                            # Both owners started their observation at the
                            # same stop, not an additional sequential budget.
                            await verifier_owner.close()
                        except TimeoutError:
                            logging.getLogger(__name__).error(
                                "Evidence verifier drain incomplete; store admission closed. Local worker may still be running; supervisor termination may be required.")
                            raise RuntimeError("Evidence verifier drain incomplete; local worker may still be running") from None
            finally:
                memory.close()
        finally:
            for signum, handler in original_handlers.items():
                signal.signal(signum, handler)
        if deferred_signals:
            # Preserve the original process signal semantics only AFTER the
            # model owner and authoritative store have been retired.
            signal.raise_signal(deferred_signals[0])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", required=True, type=Path, help="One private directory per trust boundary")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--fixture-encoder", action="store_true", help="Lexical test encoder, not for real recall")
    group.add_argument("--model-path", type=Path, help="Local Nomic Embed v1.5 safetensors checkout")
    parser.add_argument("--model-id", help="Immutable local model release/revision")
    parser.add_argument("--transport", choices=("stdio", "streamable-http"), default="stdio")
    parser.add_argument("--port", type=int, default=8765, help="Loopback port for explicit HTTP mode")
    parser.add_argument("--consolidate-every", type=int, default=0, metavar="SECONDS")
    parser.add_argument("--allow-archive", action="store_true")
    parser.add_argument("--evidence-model", help="Preinstalled local Ollama verifier tag (enables checks by default)")
    parser.add_argument("--evidence-digest", help="Required SHA-256 digest for that model")
    parser.add_argument("--evidence-port", type=int, default=11434, help="Local loopback Ollama port")
    parser.add_argument("--no-evidence-check", action="store_true", help="Explicitly disable the configured verifier")
    parser.add_argument("--original-evidence", action="store_true", help="Opt in to bounded original-v2 verifier projection; search hints are not authority")
    args = parser.parse_args()
    if args.original_evidence and (not args.evidence_model or args.no_evidence_check):
        parser.error("--original-evidence requires an enabled local verifier")
    if bool(args.evidence_model) != bool(args.evidence_digest):
        parser.error("--evidence-model and --evidence-digest must be specified together")
    if args.evidence_model and (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,79}",args.evidence_model)
                                or not re.fullmatch(r"[a-f0-9]{64}",args.evidence_digest)):
        parser.error("Use a local model tag and a lowercase 64-digit SHA-256")
    if not 1024 <= args.evidence_port <= 65535:
        parser.error("--evidence-port must be between 1024 and 65535")
    if args.model_path and not args.model_id:
        parser.error("--model-path requires --model-id (one fixed immutable revision per store)")
    if args.consolidate_every < 0 or 0 < args.consolidate_every < 60:
        parser.error("--consolidate-every must be zero or at least 60 seconds")
    if not 1024 <= args.port <= 65535:
        parser.error("--port must be between 1024 and 65535")

    bearer = None
    if args.transport == "streamable-http":
        bearer = os.environ.pop("ULM_HTTP_TOKEN", "")
        if not re.fullmatch(r"[A-Za-z0-9_-]{43,128}", bearer):
            parser.error("Set ULM_HTTP_TOKEN to a dedicated random URL-safe token (at least 43 characters)")
    os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING)
    if args.transport == "stdio":
        if _known_stdio_diagnostic_alias():
            # stderr is itself a protocol alias; no diagnostic or JSON-RPC
            # message is safe on the contaminated descriptor.
            raise SystemExit(2)
        sys.stdout.flush()
        with os.fdopen(os.dup(1), "w", encoding="utf-8", newline="\n", closefd=True) as protocol:
            # C/C++ dependencies can write straight to fd 1, bypassing sys.stdout.
            os.dup2(2, 1)
            asyncio.run(serve(args, protocol, None))
    else:
        asyncio.run(serve(args, None, bearer))


if __name__ == "__main__":
    main()
