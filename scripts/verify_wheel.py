"""Smoke-check isolated wheel install over its actual installed MCP command."""
import argparse
import asyncio
from pathlib import Path
import tempfile

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def run(executable):
    with tempfile.TemporaryDirectory(prefix="ulm-wheel-smoke-") as work:
        params=StdioServerParameters(command=str(executable),
            args=["--fixture-encoder","--store",str(Path(work)/"memory")])
        async with stdio_client(params) as a, stdio_client(params) as b:
            async with ClientSession(*a) as writer, ClientSession(*b) as reader:
                await asyncio.gather(writer.initialize(),reader.initialize())
                text="Boreal Observatory tracking uses SQLite, except temporary rehearsals."
                saved=await writer.call_tool("memory_ingest",{"content":text,"source_model":"wheel-smoke"})
                assert not saved.isError
                key=saved.structuredContent["id"]
                found=await reader.call_tool("memory_recall",{"query":text,"output_mode":"dsl"})
                assert not found.isError and key in {x["id"] for x in found.structuredContent["memories"]}
                original=await reader.call_tool("memory_get_source",{"id":key})
                assert not original.isError and original.structuredContent["sources"][0]["content"]==text
                preview=await reader.call_tool("memory_consolidate",{})
                assert not preview.isError and preview.structuredContent["permanently_deleted"]==0
                assert preview.structuredContent["retained_decision_evidence"]==[]
    print("Wheel install: two installed MCP clients, ingest/recall/source/consolidation OK.")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("executable",type=Path)
    opt=parser.parse_args()
    asyncio.run(run(opt.executable.resolve()))
