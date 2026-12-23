"""Opt-in host projection of a verified MCP recall reply; never executes a tool."""
from __future__ import annotations

from uuid import UUID


def _valid_id(row):
    if not isinstance(row, dict) or type(row.get("id")) is not str:
        return False
    try:
        return str(UUID(row["id"])) == row["id"]
    except ValueError:
        return False


def disposition(reply):
    """Classify structured status without sending original content to a model.

    The caller must trust the MCP endpoint. Labels are not authorization
    to open a source, verify a fact, or perform a consequential action.
    """
    if reply.isError is not False:
        return "tool_error"
    p=reply.structuredContent
    if not (isinstance(p,dict) and p.get("budget_unit")=="utf8_bytes"
            and type(p.get("memories")) is list
            and type(p.get("budget_limited")) is bool
            and type(p.get("conflicts_omitted")) is bool):
        return "unverified"
    rows=p["memories"]
    status=p.get("verification")
    if type(status) is not str:
        return "unverified"
    if (p["conflicts_omitted"] or "conflicts" in p
            or status in {"conflict_withheld","conflict_requires_review"}):
        return "conflict_review"
    if p["budget_limited"]:
        # Legacy contradictory status must not silently become a genuine miss.
        return "budget_retryable" if not rows and status=="budget_limited" else "incomplete"
    if not rows:
        if status=="no_candidates":
            return "no_match"
        if status in {"unavailable","insufficient","invalid","candidate_unavailable","record_changed"}:
            return "evidence_withheld"
        return "unverified"
    if len(rows)!=1 or not _valid_id(rows[0]):
        return "unverified"
    if status=="open_original" and "dsl" not in rows[0] and "vector_uri" not in rows[0]:
        return "source_review"
    if status=="answerable" and isinstance(rows[0].get("dsl"),str) and rows[0]["dsl"]:
        return "evidence_review"
    return "unverified"
