"""Opt-in MCP client example: retry one empty, verified budget omission."""
from __future__ import annotations

import asyncio
from collections.abc import Mapping

from scripts.recall_disposition import disposition


def _byte_cap(value):
    return type(value) is int and 256 <= value <= 8192


async def recall_once_with_headroom(client, arguments: Mapping, *, ceiling: int, timeout: float = 25):
    """Call memory_recall, allowing one larger cap chosen by the trusted caller.

    This does not retry transport errors, uncertain responses, nonempty
    results, conflicts, or ordinary misses. It never interprets recalled text.
    The second response remains authoritative, even when still incomplete.
    """
    args=dict(arguments)
    initial=args.get("max_tokens_budget",600)
    if not (_byte_cap(initial) and _byte_cap(ceiling) and initial <= ceiling):
        raise ValueError("Recall caps must be ordered integer UTF-8 byte limits (256–8192)")
    async with asyncio.timeout(timeout):
        first=await client.call_tool("memory_recall",args)
        if ceiling<=initial or disposition(first)!="budget_retryable":
            return first
        return await client.call_tool("memory_recall",{**args,"max_tokens_budget":ceiling})
