"""Embedding interfaces. Retrieval vectors are not language-model soft prompts."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import re
import stat
from pathlib import Path
from typing import Protocol, Sequence

DIM = 256


def unit(values: Sequence[float]) -> list[float]:
    if len(values) != DIM or not all(math.isfinite(x) for x in values):
        raise ValueError("Invalid 256-dimensional embedding")
    norm = math.sqrt(sum(x * x for x in values))
    if not norm or not math.isfinite(norm):
        raise ValueError("Empty embedding")
    return [x / norm for x in values]


def input_text(value: str, cap: int = 2000) -> str:
    value = value.strip()
    if not value or len(value) > cap or any(ord(c) < 32 and c not in "\r\n\t" for c in value):
        raise ValueError(f"Expected nonempty text of at most {cap} characters")
    return value


class Encoder(Protocol):
    space: str

    def encode(self, text: str, *, query: bool = False) -> list[float]: ...


class HashFixture:
    """Explicit test mode only. Lexical, not semantic."""
    space = "hash-lexical-fixture-v1:256"

    def encode(self, text: str, *, query: bool = False) -> list[float]:
        out = [0.0] * DIM
        for word in re.findall(r"\w+|[^\s\w]", text.casefold()):
            key = hashlib.sha256(word.encode()).digest()
            out[int.from_bytes(key[:2], "little") % DIM] += 1 if key[2] & 1 else -1
        return unit(out)


def _nomic_checkpoint(path: Path, model_id: str) -> str:
    if not path.is_dir() or not (path / "model.safetensors").is_file():
        raise ValueError("A local Nomic safetensors model directory is required")
    config = json.loads((path / "config.json").read_text())
    if config.get("model_type") != "nomic_bert":
        raise ValueError("Expected the native Nomic BERT architecture")
    model_id = input_text(model_id, 100)
    marker = path / "VERSION"
    try:
        info = marker.lstat()
    except FileNotFoundError:
        pass  # An upstream checkpoint need not include our pilot's marker.
    else:
        if not stat.S_ISREG(info.st_mode) or not 1 <= info.st_size <= 102:
            raise ValueError("Invalid local model VERSION marker")
        try:
            with marker.open("rb") as stream:
                revision = stream.read(103).decode("ascii").removesuffix("\n").removesuffix("\r")
        except UnicodeDecodeError as exc:
            raise ValueError("Invalid local model VERSION marker") from exc
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,99}", revision):
            raise ValueError("Invalid local model VERSION marker")
        if revision != model_id:
            raise ValueError("--model-id does not match local model VERSION marker")
    return f"nomic-v1.5:matryoshka-256:{model_id}"


class Nomic:
    """Offline only, from an explicitly supplied immutable local checkpoint."""

    def __init__(self, path: Path, model_id: str):
        self.space = _nomic_checkpoint(path, model_id)
        from sentence_transformers import SentenceTransformer

        self.model = SentenceTransformer(
            str(path.resolve()), local_files_only=True, trust_remote_code=False,
            model_kwargs={"use_safetensors": True}, device="cpu",
        )

    def encode(self, text: str, *, query: bool = False) -> list[float]:
        import torch
        import torch.nn.functional as F

        prefix = "search_query: " if query else "search_document: "
        with torch.inference_mode():
            full = self.model.encode(prefix + text, convert_to_tensor=True, show_progress_bar=False)
            reduced = F.layer_norm(full, (full.shape[-1],))[:DIM]
        return unit(reduced.tolist())


class DeferredNomic:
    """Validate metadata now; share one offline load across semantic MCP calls."""

    def __init__(self, path: Path, model_id: str, *, wait_seconds: float = 10.0, executor=None):
        self.space = _nomic_checkpoint(path, model_id)
        self._path = path
        self._model_id = model_id
        self._wait_seconds = wait_seconds
        self._executor = executor
        self._task: asyncio.Task[Nomic | None] | None = None
        self._encoder: Nomic | None = None

    async def _load(self) -> Nomic | None:
        try:
            if self._executor is None:
                model = await asyncio.to_thread(Nomic, self._path, self._model_id)
            else:
                model = await asyncio.get_running_loop().run_in_executor(self._executor, Nomic, self._path, self._model_id)
            if model.space != self.space:
                raise RuntimeError("Embedding space changed during initialization")
            self._encoder = model
            return model
        except Exception as exc:
            logging.getLogger(__name__).error("Local embedding model failed to load (%s)",
                                              type(exc).__name__)
            return None

    async def ensure_ready(self) -> None:
        if self._encoder is not None:
            return
        if self._task is None:
            self._task = asyncio.create_task(self._load())
        # A caller's timeout or cancellation must not cancel the shared load.
        done, _ = await asyncio.wait({self._task}, timeout=self._wait_seconds)
        if not done:
            raise RuntimeError("Local embedding model is still loading. "
                               "No memory operation ran; retry this tool shortly.")
        if self._task.result() is None:
            raise RuntimeError("Local embedding model failed to load. "
                               "Check the local model files and dependencies, then restart the server.")

    def encode(self, text: str, *, query: bool = False) -> list[float]:
        if self._encoder is None:
            raise RuntimeError("Local embedding model has not loaded")
        if self._encoder.space != self.space:
            raise RuntimeError("Embedding space changed before computation")
        result = self._encoder.encode(text, query=query)
        if self._encoder.space != self.space:
            raise RuntimeError("Embedding space changed during computation")
        return result
