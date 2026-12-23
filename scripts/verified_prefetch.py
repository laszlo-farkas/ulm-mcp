"""Opt-in historical decision prefetch from a caller-bound, trusted MCP session.

This never runs a model. A server verification label is not a proof of
relevance; the result is evidence for review, not an answer or instruction.
"""
from __future__ import annotations

import asyncio
import json

from scripts.recall_disposition import disposition
from ulm_mcp.dsl import decode, encode
from ulm_mcp.storage import validate_facet
from ulm_mcp.temporal import KEY, REFERENCE, render, timestamp

def _within(value, cap):
    try:
        return len(json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()) <= cap
    except (ValueError, TypeError, UnicodeError, RecursionError):
        return False

def _held(reason):
    return {"action": "withhold", "reason": reason}

def _read(reply, cap, date):
    value = getattr(reply, "structuredContent", None)
    if (getattr(reply, "isError", None) is not False or type(value) is not dict
            or value.get("as_of") != date or not _within(value, cap)):
        return None
    return value

def _decision(row, date):
    if (not isinstance(row.get("decision_key"), str) or not KEY.fullmatch(row["decision_key"])
            or not isinstance(row.get("source_ref"), str) or not REFERENCE.fullmatch(row["source_ref"])):
        return False
    try:
        point = timestamp(date)
        start = timestamp(row.get("valid_from"))
        end = timestamp(row["valid_until"]) if "valid_until" in row else None
        return start <= point and (end is None or point < end)
    except ValueError:
        return False

async def prefetch_verified_decision(client, *, question: str, as_of: str,
                                    required_facet: str, recall_cap=4096,
                                    source_cap=4096, timeout=25):
    """Use one explicitly dated, facet-scoped recall and at most one source read.

    The caller, NOT retrieved content, selects the project-bound session,
    question, date and facet. No automatic retry, project expansion, or model
    call. Transport failures and missing evidence never become a valid packet.
    """
    if (type(question) is not str or not question.strip() or len(question)>2000
            or type(required_facet) is not str or not required_facet
            or len(required_facet)>64
            or any(type(cap) is not int or not 256<=cap<=8192 for cap in (recall_cap, source_cap))
            or type(timeout) not in (int,float) or not 0<timeout<=60):
        raise ValueError("Invalid reviewed prefetch options")
    validate_facet(required_facet)
    date=render(timestamp(as_of))
    args={"query":question,"as_of":date,"required_facet":required_facet,
          "output_mode":"dsl","max_tokens_budget":recall_cap}
    try:
        async with asyncio.timeout(timeout):
            reply=await client.call_tool("memory_recall",args)
            body=_read(reply,recall_cap,date)
            if body is None or body.get("mode")!="dsl":
                return _held("unusable_recall")
            route=disposition(reply)
            if route not in ("evidence_review","source_review"):
                return _held(route)
            row=body["memories"][0]
            if not _decision(row,date) or "vector_uri" in row:
                return _held("invalid_decision_window")
            if route=="evidence_review":
                try:
                    raw=decode(row["dsl"])
                    if not raw.strip() or encode(raw)!=row["dsl"]:
                        return _held("invalid_dsl")
                except (ValueError,TypeError,UnicodeError,RecursionError):
                    return _held("invalid_dsl")
                return {"action":"review_evidence","recall":body}
            source=await client.call_tool("memory_get_source",{"id":row["id"],"as_of":date,"max_bytes":source_cap})
            original=_read(source,source_cap,date)
            if (original is None or set(original)!={"sources","status","as_of"}
                    or original["status"]!="found" or type(original["sources"]) is not list
                    or len(original["sources"])!=1):
                return _held("source_unavailable")
            item=original["sources"][0]
            if (type(item) is not dict or set(item)!={"id","content","source_model","source_ref"}
                    or item["id"]!=row["id"] or item["source_ref"]!=row["source_ref"]
                    or type(item["content"]) is not str or not item["content"].strip()
                    or type(item["source_model"]) is not str or not item["source_model"].strip()):
                return _held("source_mismatch")
            return {"action":"review_evidence","recall":body,"original_source":original}
    except asyncio.CancelledError:
        raise
    except Exception:
        # The session may be broken; never retry an uncertain call.
        return _held("transport_failure")
