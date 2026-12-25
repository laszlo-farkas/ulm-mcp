"""Private staged pure verifier request ownership, no authoritative DB work.

Only the exact internally prepared verifier request goes to this owner.
Candidate/source preparation and post-response authority checks stay with
the caller. A native/network worker can outlive a cancelled local request.
"""
from __future__ import annotations

import asyncio
import math
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from collections.abc import Callable

@dataclass(frozen=True, eq=False)
class VerificationWork:
    verifier: Callable
    question: str
    candidates: tuple[tuple[str, str], ...]
    deadline: float | None = None

def work(verifier, question, candidates):
    # CLI LocalEvidence exposes the deadline-aware pure request method.
    # Preserve synchronous callable compatibility for test/library verifiers.
    timeout = getattr(verifier, "timeout", None)
    deadline = (time.monotonic() + timeout
                if type(timeout) in (int, float) and math.isfinite(timeout) and timeout > 0
                and callable(getattr(verifier, "verify_until", None)) else None)
    return VerificationWork(verifier, question, tuple(candidates.items()), deadline)

def execute(request):
    # The worker receives only immutable synthetic/authorized candidate text,
    # never Memory, an SQL connection, or a commit callback.
    if request.deadline is None:
        return request, request.verifier(request.question, dict(request.candidates))
    if time.monotonic() >= request.deadline:
        return request, {"route": "unavailable"}
    result = request.verifier.verify_until(request.question, dict(request.candidates), request.deadline)
    if time.monotonic() >= request.deadline:
        result = {"route": "unavailable"}
    return request, result

def finish(steps, request, result):
    if result[0] is not request:
        raise RuntimeError("Evidence verification request identity changed")
    try:
        steps.send(result[1])
    except StopIteration as done:
        return done.value
    raise RuntimeError("Expected one evidence verification request")

def run_sync(steps):
    try:
        try:
            request = next(steps)
        except StopIteration as done:
            return done.value
        return finish(steps, request, execute(request))
    finally:
        steps.close()

@dataclass(eq=False)
class Admission:
    caller_done: bool = False
    worker_done: bool = False
    future: asyncio.Future | None = None

CLOSING = "Evidence verifier closing; no memory retrieval or write completed"
FULL = "Evidence verifier queue full; no memory retrieval or write completed"

class VerifierOwner:
    """One bounded, separate owner for local verifier HTTP requests."""
    def __init__(self, verifier, *, capacity=2):
        self.verifier = verifier
        self.capacity = capacity
        self.pending = 0
        self.admissions = set()
        self.queue = asyncio.Queue(maxsize=capacity)
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ulm-evidence")
        self.worker = asyncio.create_task(self._run())
        self.stop_requested = False
        self.stopped_at = None
        self.closed = False
        self.stop = None

    def request_stop(self):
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

    async def run(self, steps):
        admission = None
        try:
            self.check_open()
            # Conflict/no-candidate paths may finish without a verifier. Do
            # not make their exact fail-closed behavior depend on queue space.
            try:
                request = next(steps)
            except StopIteration as done:
                return done.value
            self.check_open()
            if type(request) is not VerificationWork or request.verifier is not self.verifier:
                raise RuntimeError("Evidence verification request identity mismatch")
            if request.deadline is not None and time.monotonic() >= request.deadline:
                return finish(steps, request, (request, {"route": "unavailable"}))
            if self.pending >= self.capacity:
                raise RuntimeError(FULL)
            future = asyncio.get_running_loop().create_future()
            admission = Admission(future=future)
            self.admissions.add(admission)
            self.pending += 1
            def observed(f):
                if not f.cancelled():
                    f.exception()
            future.add_done_callback(observed)
            try:
                self.queue.put_nowait((request, admission))
            except BaseException:
                admission.worker_done = True
                raise
            try:
                if request.deadline is None:
                    result = await future
                else:
                    # One observation budget includes queue delay; local
                    # abandonment cannot release a still-running work slot.
                    try:
                        result = await asyncio.wait_for(asyncio.shield(future),
                                max(0, request.deadline-time.monotonic()))
                    except TimeoutError:
                        future.cancel()
                        result = (request, {"route": "unavailable"})
            except asyncio.CancelledError:
                future.cancel()
                raise
            self.check_open()
            if request.deadline is not None and time.monotonic() >= request.deadline:
                result = (request, {"route": "unavailable"})
            # No await between this guard and the exact final source/window/
            # conflict recheck and access-accounting transaction.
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
            request, admission = job
            future = admission.future
            try:
                if future.cancelled() or self.stop_requested or self.closed:
                    if not future.done():
                        future.set_exception(RuntimeError(CLOSING))
                    continue
                try:
                    result = await asyncio.get_running_loop().run_in_executor(self.executor, execute, request)
                except Exception:
                    if not future.done():
                        future.set_exception(RuntimeError("Local evidence verification failed"))
                else:
                    if not future.done():
                        if self.stop_requested or self.closed:
                            future.set_exception(RuntimeError(CLOSING))
                        else:
                            future.set_result(result)
            finally:
                # A cancelled caller retains its slot until actual worker
                # retirement during service lifetime.
                admission.worker_done = True
                self._retire(admission)

    def begin_close(self):
        self.request_stop()
        if not self.closed:
            self.closed = True
            for admission in self.admissions:
                future = admission.future
                if future is not None and not future.done():
                    future.set_exception(RuntimeError(CLOSING))
            self.stop = asyncio.create_task(self.queue.put(None))

    async def close(self, timeout=5.0):
        self.begin_close()
        deadline = self.stopped_at + timeout
        try:
            await asyncio.wait_for(asyncio.shield(self.worker), max(0, deadline - time.monotonic()))
            await self.stop
        finally:
            # No Python API can forcibly interrupt an already-running local
            # socket/native worker. It may keep this process alive.
            self.executor.shutdown(wait=False, cancel_futures=True)
