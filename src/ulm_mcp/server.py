"""CLI entry point. Keep stdout reserved before importing embedding dependencies."""
from __future__ import annotations

import argparse
import asyncio
import logging
import os
from pathlib import Path
import re
import sys


async def serve(args, protocol, bearer):
    import anyio
    from mcp.server.stdio import stdio_server

    from .app import create_server, maintenance
    from .encoder import DeferredNomic, HashFixture
    from .evidence import LocalEvidence
    from .storage import Memory

    # Leave headroom for localhost HTTP clients that default to a 5s read
    # timeout. The shared load continues when this wait expires.
    wait_seconds = 2.0 if args.transport == "streamable-http" else 10.0
    encoder = (HashFixture() if args.fixture_encoder else
               DeferredNomic(args.model_path, args.model_id, wait_seconds=wait_seconds))
    evidence = (LocalEvidence(args.evidence_model,args.evidence_digest,args.evidence_port)
                if args.evidence_model and not args.no_evidence_check else None)
    if args.original_evidence:
        evidence.original_evidence=True
    memory = Memory(args.store, encoder)
    try:
        server = create_server(memory, allow_archive=args.allow_archive, evidence=evidence,
                               ensure_encoder=getattr(encoder, "ensure_ready", None),
                               original_evidence=args.original_evidence)
        async with maintenance(memory, interval=args.consolidate_every, allow_archive=args.allow_archive):
            if args.transport == "stdio":
                # Stable SDK transport; the FastMCP underlying Server handle is SDK-version tested.
                async with stdio_server(stdout=anyio.wrap_file(protocol)) as (read, write):
                    core = server._mcp_server
                    await core.run(read, write, core.create_initialization_options())
            else:
                import uvicorn
                from .http import LocalBearer

                wrapped = LocalBearer(server.streamable_http_app(), bearer)
                config = uvicorn.Config(wrapped, host="127.0.0.1", port=args.port,
                    proxy_headers=False, access_log=False, server_header=False,
                    log_level="warning", limit_concurrency=32)
                await uvicorn.Server(config).serve()
    finally:
        memory.close()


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
        sys.stdout.flush()
        with os.fdopen(os.dup(1), "w", encoding="utf-8", newline="\n", closefd=True) as protocol:
            # C/C++ dependencies can write straight to fd 1, bypassing sys.stdout.
            os.dup2(2, 1)
            asyncio.run(serve(args, protocol, None))
    else:
        asyncio.run(serve(args, None, bearer))


if __name__ == "__main__":
    main()
