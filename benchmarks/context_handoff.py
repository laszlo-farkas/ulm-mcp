"""Reproduce a synthetic, local MCP handoff and count context payload bytes.

No model calls, no billing estimates, no private workspace data. This is a
fixture correctness test and a payload-size comparison, not a model benchmark.
"""
from __future__ import annotations

import argparse
import asyncio
import json
from importlib.metadata import version
from pathlib import Path
import tempfile

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

JAN = "2026-01-01T00:00:00Z"
FEB = "2026-02-01T00:00:00Z"
DATES = ("2026-01-15T00:00:00Z", "2026-02-15T00:00:00Z")
HISTORY_SIZES = (0, 24, 96)
PROJECTS = (
    ("orchard", "Orchard parcel dispatch policy", "dispatch_policy",
     "Dispatch parcels every 12 minutes.", "Dispatch parcels every 28 minutes.",
     "Batch parcels to avoid unnecessary journeys.", "Apply only to fictional orchard parcels."),
    ("lighthouse", "Lighthouse equipment inspection policy", "inspection_policy",
     "Inspect equipment every 3 days.", "Inspect equipment every 8 days.",
     "Coordinate maintenance with available staff.", "Apply only to fictional lighthouse equipment."),
)
# Fixed invented chatter; no production conversations.
CHATTER = (
    "Review the formatting of the fictional inventory screen. "
    "The sample icon is decorative; adjust spacing after the display review. "
    "No new project decision was recorded in this note. "
)
def byte_size(value):
    return len(json.dumps(value, ensure_ascii=False, sort_keys=True,
                          separators=(",", ":"), allow_nan=False).encode("utf-8"))

def original(record):
    return ("Decision: " + record["decision"] + "\nContext: " + record["rationale"]
            + "\nConstraint: " + record["constraint"])

def assert_result(reply):
    if reply.isError or type(reply.structuredContent) is not dict:
        raise AssertionError("MCP reply was not a successful structured result")
    return reply.structuredContent

def records(project):
    slug, query, facet, first, second, rationale, constraint = project
    return [
        dict(decision_key=slug + ".policy", decision=decision, rationale=rationale,
             constraint=constraint, source_model="fictional-writer",
             source_ref=f"SYN-{slug.upper()}-{index + 1}", valid_from=when,
             search_text_en=query, facets=[facet])
        for index, (decision, when) in enumerate(zip((first, second), (JAN, FEB)))
    ]

def transcript(records, notes):
    # The full transcript includes both original decisions, in order; no
    # pre-computed answer is embedded. The padding is clearly fictional.
    return [{"role": "writer", "decision_record": rec} for rec in records] + [
        {"role": "writer", "message": f"Invented discussion {i + 1}: {CHATTER}"}
        for i in range(notes)
    ]

def full_source(history, date, facet):
    eligible = [r["decision_record"] for r in history if "decision_record" in r
                and facet in r["decision_record"]["facets"]
                and r["decision_record"]["valid_from"] <= date]
    return max(eligible, key=lambda x: x["valid_from"]) if eligible else None

async def run(executable, *, observe_context=None):
    """Optional in-process observer receives only these fixed fictional payloads."""
    rows = []
    with tempfile.TemporaryDirectory(prefix="ulm-context-handoff-") as work:
        written = {}
        for project in PROJECTS:
            slug, question, facet, *_ = project
            authored = records(project)
            params = StdioServerParameters(command=str(executable),
                 args=["--fixture-encoder", "--store", str(Path(work) / slug)])
            empty = StdioServerParameters(command=str(executable),
                 args=["--fixture-encoder", "--store", str(Path(work) / (slug + "-empty"))])
            # Writer exits completely before the reader opens the same store.
            async with asyncio.timeout(60), stdio_client(params) as io, ClientSession(*io) as writer:
                await writer.initialize()
                first = assert_result(await writer.call_tool("memory_record_decision", authored[0]))
                second = assert_result(await writer.call_tool("memory_record_decision",
                               {**authored[1], "replaces": first["id"]}))
                ids = [first["id"], second["id"]]
            written[slug] = (authored, params, empty, ids)
        # Both separate stores already contain their decisions before reading either.
        for project in PROJECTS:
            slug, question, facet, *_ = project
            authored, params, empty, ids = written[slug]
            async with asyncio.timeout(90), stdio_client(params) as io, ClientSession(*io) as reader:
                await reader.initialize()
                for idx, date in enumerate(DATES):
                    req = {"query": question, "required_facet": facet, "as_of": date,
                           "output_mode": "dsl", "limit": 1, "max_tokens_budget": 4096}
                    q = {"query": question, "required_facet": facet, "as_of": date}
                    expected = authored[idx]
                    for notes in HISTORY_SIZES:
                        rec = assert_result(await reader.call_tool("memory_recall", req))
                        assert len(rec["memories"]) == 1, rec
                        item = rec["memories"][0]
                        assert item["id"] == ids[idx] and item["source_ref"] == expected["source_ref"], item
                        assert item["valid_from"] == expected["valid_from"]
                        assert item.get("valid_until") == (FEB if idx == 0 else None)
                        source_req = {"id": item["id"], "as_of": date, "max_bytes": 4096}
                        src = assert_result(await reader.call_tool("memory_get_source", source_req))
                        assert src["status"] == "found" and len(src["sources"]) == 1, src
                        assert src["sources"][0]["id"] == ids[idx]
                        assert src["sources"][0]["source_ref"] == expected["source_ref"]
                        assert src["sources"][0]["content"] == original(expected)
                        history = transcript(authored, notes)
                        full = full_source(history, date, facet)
                        assert full == expected
                        memory_payload = {"question": q, "recall_args": req,
                                          "recall_response": rec, "source_args": source_req,
                                          "source_response": src}
                        if observe_context is not None:
                            observe_context({"project": slug, "as_of": date, "unrelated_notes": notes},
                                            {"transcript": {"question": q, "history": history},
                                             "memory": memory_payload,
                                             "empty": {"question": q, "history": []}})
                        rows.append(dict(project=slug, as_of=date, unrelated_notes=notes,
                             full_context_bytes=byte_size({"question": q, "history": history}),
                             memory_context_bytes=byte_size(memory_payload),
                             no_memory_context_bytes=byte_size({"question": q, "history": []}),
                             full_source_exact=True, memory_source_exact=True,
                             no_memory_source_exact=False))
                missing = assert_result(await reader.call_tool("memory_recall", {
                    "query": question, "required_facet": "absent_policy", "as_of": DATES[-1],
                    "output_mode": "dsl", "limit": 1, "max_tokens_budget": 4096}))
                assert not missing["memories"], missing
                foreign = next(candidate for candidate in PROJECTS if candidate[0] != slug)
                cross_scope = assert_result(await reader.call_tool("memory_recall", {
                    "query": foreign[1], "required_facet": foreign[2], "as_of": DATES[-1],
                    "output_mode": "dsl", "limit": 1, "max_tokens_budget": 4096}))
                assert not cross_scope["memories"], cross_scope
            async with asyncio.timeout(60), stdio_client(empty) as io, ClientSession(*io) as reader:
                await reader.initialize()
                for date in DATES:
                    control = assert_result(await reader.call_tool("memory_recall", {
                         "query": question, "required_facet": facet, "as_of": date,
                         "output_mode": "dsl", "limit": 1, "max_tokens_budget": 4096}))
                    assert not control["memories"], control
    return {"protocol": "synthetic-context-handoff-v1",
            "metric": "canonical UTF-8 JSON bytes of compared context payloads, including explicit MCP arguments and complete structured responses; not transport framing or model tokens",
            "encoder": "deterministic lexical fixture",
            "client_package_version": version("ulm-mcp"),
            "actual_model_generation_calls": 0, "external_provider_calls": 0,
            "billed_tokens": None, "rows": rows,
            "empty_store_controls": 4, "absent_facet_controls": 2,
            "cross_store_facet_controls": 2}

if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("executable", type=Path, help="Absolute path to the installed ulm-mcp command")
    opt = p.parse_args()
    print(json.dumps(asyncio.run(run(opt.executable.resolve())), indent=2, sort_keys=True))
