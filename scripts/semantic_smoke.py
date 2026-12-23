"""Run a real local embedding + MCP restart check using synthetic notes only."""
import argparse
import asyncio
import json
from pathlib import Path
import sys
import tempfile

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

NOTES = [
    "Decision: Revoke deployment credentials immediately when an engineer leaves.\nConstraint: Do not leave active access after the final day.",
    "Decision: Keep the full database backup in a separate location.\nConstraint: Restore a test copy once a month.",
    "Decision: Schedule the weekly product demo for Thursday afternoon.\nContext: Include the design and support teams.",
    "Döntés: Külső képek csak jóváhagyás után töltődhetnek be a levelezőben.",
    "Döntés: A felhasználó két monitoron külön ablakelrendezést szeretne.",
]
QUERIES = [
    ("How do we offboard a departing team member and remove their access?", 0),
    ("Where should the disaster recovery copy be kept and how often do we rehearse?", 1),
    ("Mikor jelenhetnek meg a távoli képek az e-mailben?", 3),
]


_WAIT = ("Local embedding model is still loading. "
         "No memory operation ran; retry this tool shortly.")
_SEMANTIC_TOOLS = frozenset({"memory_ingest", "memory_recall"})


async def call_after_startup(client, tool, args, *, attempts=8, pause=0.25, deadline=90):
    """Retry only the pinned server's explicit pre-operation loading reply."""
    if tool not in _SEMANTIC_TOOLS or attempts < 1:
        raise ValueError("Invalid smoke retry parameters")
    async with asyncio.timeout(deadline):
        for index in range(attempts):
            result = await client.call_tool(tool, args)
            if not (result.isError and result.structuredContent is None
                    and len(result.content) == 1
                    and result.content[0].type == "text"
                    and result.content[0].text == f"Error executing tool {tool}: {_WAIT}"):
                return result
            if index < attempts - 1:
                await asyncio.sleep(pause)
        return result


async def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory",type=Path)
    parser.add_argument("--model-id",help="Immutable upstream model revision; required without a VERSION marker")
    options=parser.parse_args()
    directory=options.directory.resolve()
    marker=directory/"VERSION"
    revision=options.model_id or (marker.read_text().strip() if marker.is_file() else None)
    if not revision:
        parser.error("Supply --model-id when the model has no VERSION marker")
    with tempfile.TemporaryDirectory() as tmp:
        params = StdioServerParameters(command=sys.executable, args=["-m", "ulm_mcp.server", "--model-path",
            str(directory), "--model-id", revision, "--store", tmp], env={
                "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1",
            })
        ids = []
        async with stdio_client(params) as transport:
            async with ClientSession(*transport) as client:
                await asyncio.wait_for(client.initialize(), timeout=20)
                for note in NOTES:
                    result = await call_after_startup(client, "memory_ingest", {"content": note, "source_model": "claude-fixture"})
                    assert not result.isError, result.content
                    ids.append(result.structuredContent["id"])
        passed = []
        async with stdio_client(params) as transport:
            async with ClientSession(*transport) as client:
                await asyncio.wait_for(client.initialize(), timeout=20)
                for query, answer in QUERIES:
                    result = await call_after_startup(client, "memory_recall", {"query": query, "output_mode": "hybrid"})
                    assert not result.isError, result.content
                    hits = result.structuredContent["memories"]
                    ok = bool(hits and hits[0]["id"] == ids[answer])
                    passed.append(ok)
                    print(json.dumps({"query":query,"top1":ok,"hits":len(hits)},ensure_ascii=False))
        print(f"top-1: {sum(passed)}/{len(passed)} (fixed smoke cases, not a quality benchmark)")
        if not all(passed):
            raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(main())
