"""Private staged split: an internal, one-shot embedding continuation.

Only model construction/embedding/normalization runs in the dedicated executor.
The generator's validation, SQLite and Qdrant work remain on the caller thread.
There is never an open database transaction across the one possible yield.
"""
from __future__ import annotations

import asyncio
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from .encoder import unit

@dataclass(frozen=True, eq=False)
class EmbeddingWork:
    encoder: object
    space: str
    text: str
    query: bool

def work(encoder, text, *, query=False):
    return EmbeddingWork(encoder, encoder.space, text, query)

def compute(request):
    if request.encoder.space != request.space:
        raise RuntimeError("Embedding space changed before computation")
    vector = tuple(unit(request.encoder.encode(request.text, query=request.query)))
    if request.encoder.space != request.space:
        raise RuntimeError("Embedding space changed during computation")
    return request, vector

def finish(steps, request, result):
    if result[0] is not request or request.encoder.space != request.space:
        raise RuntimeError("Embedding identity changed before commit")
    try:
        # Keep the original list type for the existing vector consumer.
        steps.send(list(result[1]))
    except StopIteration as done:
        return done.value
    raise RuntimeError("Expected one embedding computation")

def run_sync(steps):
    try:
        try:
            request = next(steps)
        except StopIteration as done:
            return done.value
        return finish(steps, request, compute(request))
    finally:
        steps.close()

@dataclass(eq=False)
class Admission:
    # Capacity is retained until BOTH caller and underlying worker retire.
    caller_done: bool = False
    worker_done: bool = True
    future: asyncio.Future | None = None

CLOSING = "Embedding owner closing; no memory retrieval or write completed"
FULL = "Embedding queue full; no memory retrieval or write completed"

class ComputeOwner:
    """One bounded model owner, including cold-readiness waiters."""
    def __init__(self, encoder, *, capacity=4, executor=None):
        self.encoder = encoder
        self.space = encoder.space
        self.executor = executor or ThreadPoolExecutor(max_workers=1, thread_name_prefix="ulm-embedding")
        self.capacity = capacity
        self.pending = 0
        self.closed = False
        self.stop_requested = False
        self.stopped_at = None
        self.closing = asyncio.Event()
        self.admissions = set()
        self.queue = asyncio.Queue(maxsize=capacity)
        self.worker = asyncio.create_task(self._run())
        self.stop = None

    def request_stop(self):
        # Called from the main-thread signal handler: set only simple state.
        # Queue/event/future operations are deferred to the event loop.
        if not self.stop_requested:
            self.stop_requested = True
            self.stopped_at = time.monotonic()

    def check_open(self):
        if self.stop_requested or self.closed:
            raise RuntimeError(CLOSING)

    def _retire(self, admission):
        if admission.caller_done and admission.worker_done and admission in self.admissions:
            self.admissions.remove(admission)
            self.pending -= 1

    async def _ready(self, ensure_ready):
        if ensure_ready is None:
            return
        ready = asyncio.create_task(ensure_ready())
        stopped = asyncio.create_task(self.closing.wait())
        try:
            await asyncio.wait({ready, stopped}, return_when=asyncio.FIRST_COMPLETED)
            self.check_open()
            await ready
        finally:
            # Only cancel this caller's readiness wait, never DeferredNomic's
            # shared loader task. Its actual executor worker may continue.
            for task in (ready, stopped):
                if not task.done():
                    task.cancel()
            await asyncio.gather(ready, stopped, return_exceptions=True)

    async def run(self, steps, *, ensure_ready=None):
        admission = None
        try:
            self.check_open()
            if self.pending >= self.capacity:
                raise RuntimeError(FULL)
            # Reserve before waiting for model readiness. Invalid tool inputs
            # are prevalidated in app; the storage generator still validates
            # fully before encode/commit. Ingest dedup retains readiness gate.
            admission = Admission()
            self.admissions.add(admission)
            self.pending += 1
            await self._ready(ensure_ready)
            self.check_open()
            try:
                request = next(steps)
            except StopIteration as done:
                return done.value
            if (request.encoder is not self.encoder or request.space != self.space or
                    self.encoder.space != self.space):
                raise RuntimeError("Embedding identity mismatch before admission")
            self.check_open()
            future = asyncio.get_running_loop().create_future()
            admission.future = future
            # A caller cancellation racing with an already-set exception must
            # not leave an unobserved Future exception warning.
            def observed(f):
                if not f.cancelled():
                    f.exception()
            future.add_done_callback(observed)
            admission.worker_done = False
            try:
                self.queue.put_nowait((request, future, admission))
            except BaseException:
                admission.worker_done = True
                raise
            try:
                result = await future
            except asyncio.CancelledError:
                future.cancel()
                raise
            self.check_open()
            # No await from here into transaction. Signal/timeout during this
            # synchronous commit window has UNKNOWN outcome to the caller.
            return finish(steps, request, result)
        finally:
            steps.close()
            if admission is not None:
                admission.caller_done = True
                self._retire(admission)

    async def _run(self):
        while True:
            job = await self.queue.get()
            if job is None:
                return
            request, future, admission = job
            try:
                if future.cancelled() or self.stop_requested or self.closed:
                    if not future.done():
                        future.set_exception(RuntimeError(CLOSING))
                    continue
                try:
                    result = await asyncio.get_running_loop().run_in_executor(self.executor, compute, request)
                except Exception:
                    if not future.done():
                        future.set_exception(RuntimeError("Local embedding computation failed"))
                else:
                    if not future.done():
                        if self.stop_requested or self.closed:
                            future.set_exception(RuntimeError(CLOSING))
                        else:
                            future.set_result(result)
            finally:
                # The worker may outlive its abandoned caller; keep its slot.
                admission.worker_done = True
                self._retire(admission)

    def begin_close(self):
        self.request_stop()
        if not self.closed:
            self.closed = True
            self.closing.set()
            # Reject admitted but precommit operations immediately, rather
            # than letting HTTP transport drain wait for the native worker.
            for admission in self.admissions:
                future = admission.future
                if future is not None and not future.done():
                    future.set_exception(RuntimeError(CLOSING))
            self.stop = asyncio.create_task(self.queue.put(None))

    async def close(self, timeout=5.0):
        self.begin_close()
        # One deadline from actual stop request, not after HTTP drain.
        deadline = self.stopped_at + timeout
        try:
            await asyncio.wait_for(asyncio.shield(self.worker), max(0, deadline - time.monotonic()))
            await self.stop
            loader = getattr(self.encoder, "_task", None)
            if loader is not None and not loader.done():
                await asyncio.wait_for(asyncio.shield(loader), max(0, deadline - time.monotonic()))
        finally:
            # Does not forcibly terminate already-running native compute.
            self.executor.shutdown(wait=False, cancel_futures=True)
