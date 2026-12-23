<div align="center">

# ULM-MCP

**Shared project memory for AI agents**

[![License](https://img.shields.io/badge/license-BSD--3--Clause-blue)](LICENSE)
[![CI](https://img.shields.io/github/actions/workflow/status/laszlo-farkas/ulm-mcp/ci.yml?branch=main&label=CI)](https://github.com/laszlo-farkas/ulm-mcp/actions/workflows/ci.yml)
[![Public beta](https://img.shields.io/github/v/release/laszlo-farkas/ulm-mcp?include_prereleases&label=public%20beta)](https://github.com/laszlo-farkas/ulm-mcp/releases)
![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![macOS and Linux base tests](https://img.shields.io/badge/tested-macOS%20%2B%20Linux-228B70)
![MCP stdio](https://img.shields.io/badge/MCP-local%20stdio-148C9B)
![Local-first](https://img.shields.io/badge/storage-local--first-5367B0)

[Install](#try-it-in-minutes) · [Architecture](docs/ARCHITECTURE.md) · [Agent clients](docs/CLIENTS.md) · [Benchmarks](benchmarks/README.md) · [Releases](https://github.com/laszlo-farkas/ulm-mcp/releases)

</div>

**Public beta (0.1.1b1)** · A local-first shared project memory server for AI agents using the Model Context Protocol (MCP).

Tell one agent to record a project decision. Later, another authorized MCP client can retrieve the relevant decision without necessarily replaying the entire conversation. ULM-MCP is a memory tool, not an automatic chat logger, a new model, a general compression guarantee or a complete AI assistant.

## Why a shared memory?

An agent can finish a session while another starts with no reliable project context. ULM-MCP stores explicit, dated decisions and original sources so that a compatible local MCP client can retrieve relevant evidence without copying an entire conversation. Read the [architecture and design rationale](docs/ARCHITECTURE.md) and [reproducible benchmark](benchmarks/README.md), including exact results and cases where the memory payload is larger. No real model token or cost savings are claimed.

![Two agents share explicitly recorded project decisions through local MCP, with canonical SQLite storage and a derived Qdrant index](docs/illustrations/handoff.svg)

![A historical query returns the original 12-minute dispatch policy and a later query retrieves the replacement 28-minute policy](docs/illustrations/decision-timeline.svg)

## Measured in a reproducible fixture

![Canonical UTF-8 JSON context bytes: MCP evidence is larger for two short decisions alone but smaller in synthetic histories with 24 or 96 irrelevant messages; the empty arm contains no source](docs/illustrations/context-comparison.svg)

These are measured context payload bytes over twelve synthetic cases, not model input-token or cost savings. [Read the method, exact result table and runnable code](benchmarks/README.md).

## Try it in minutes

Python 3.11–3.13 is accepted by the package; Python 3.12 installed-wheel tests passed on Apple Silicon and Linux; the local semantic smoke was independently verified on Apple Silicon. Install [uv](https://docs.astral.sh/uv/) first. From this source directory:

```sh
uv sync --locked --python 3.12
uv run --no-sync python scripts/verify_wheel.py .venv/bin/ulm-mcp
```

The smoke test writes an invented note through the actual installed MCP command from one stdio session, retrieves it from another, verifies the original, previews consolidation, then removes only its own temporary test store. It needs no model account or model weights. Windows is not supported by this beta; several storage/recovery checks currently depend on POSIX ownership and file permissions.

The smoke uses a deterministic lexical encoder, **not semantic retrieval**. To try it from a local MCP host, use absolute paths in its configuration, adjusted to your computer:

```json
{
  "mcpServers": {
    "ulm-demo": {
      "command": "/absolute/path/to/ULM-MCP/.venv/bin/ulm-mcp",
      "args": ["--store", "/absolute/path/to/private-fictional-demo-store", "--fixture-encoder"]
    }
  }
}
```

For manual CLI registration and a fictional Claude-to-Codex exercise, see [local agent client setup](docs/CLIENTS.md). The precise config location depends on the client. No client configuration is automatically modified. Ask the agent to ingest a fictional note, then recall it in a different MCP session with the same demo store. Do not mix lexical and semantic stores.

## Enable local semantic retrieval

```sh
uv sync --locked --python 3.12 --extra semantic
```

Obtain the upstream [Nomic Embed Text v1.5](https://huggingface.co/nomic-ai/nomic-embed-text-v1.5) safetensors checkpoint and tokenizer/configuration at an immutable revision. The previously tested revision is `e9b6763023c676ca8431644204f50c2b100d9aab`. The checkpoint and dependencies are not redistributed with this release. For example, after installing the semantic extra, explicitly download the model:

```sh
uv run --no-sync hf download nomic-ai/nomic-embed-text-v1.5 --revision e9b6763023c676ca8431644204f50c2b100d9aab --local-dir local-model
uv run --no-sync python scripts/semantic_smoke.py local-model --model-id e9b6763023c676ca8431644204f50c2b100d9aab
```

A download is separate from the server; at runtime the server only loads local model files and disables Hugging Face model downloads and remote code. Always verify upstream provenance. A VERSION marker, when present, must equal the declared revision; it is not a cryptographic integrity check.

Use a new private store for semantic retrieval:

```json
{
  "mcpServers": {
    "ulm-memory": {
      "command": "/absolute/path/to/ULM-MCP/.venv/bin/ulm-mcp",
      "args": [
        "--store", "/absolute/path/to/private-project-memory",
        "--model-path", "/absolute/path/to/ULM-MCP/local-model",
        "--model-id", "e9b6763023c676ca8431644204f50c2b100d9aab"
      ]
    }
  }
}
```

The first semantic operation may return an explicit loading/no-operation status. Retry only after that explicit response; initialization continues in the same process. An arbitrary client timeout does not prove a write failed. The server never silently substitutes its lexical test encoder.

## What it provides

- Explicit note ingestion and relevance-ranked recall, using local embeddings with the semantic extra.
- Versioned decisions, dated recall, conflict reporting and exact original-source retrieval.
- Reversible compact representation and bounded recall responses. The configured response budget is UTF-8 bytes, not measured model tokens.
- SQLite WAL canonical storage, derived Qdrant index, associations, consolidation preview and opt-in reversible archive. No automatic permanent deletion.
- Local stdio by default; optional bearer-protected loopback HTTP, only for one trusted local scope.
- Optional local Ollama evidence verifier; disabled unless configured. An answerable label is not proof of truth or authorization. The original-evidence projection is experimental.

Run `ulm-mcp --help` for available options and inspect the tool schemas in your MCP client's tool list. Keep the same data directory across sessions intended to share memory; use different data directories for unrelated projects.

## Safety and beta limits

- No cloud service, built-in telemetry, automatic chat ingestion or default listening socket.
- The memory database is **not application-encrypted**. Use private directories and encrypted devices. Never store passwords, credentials, personal or company secrets.
- All clients connected to the same store must be trusted with all its contents. Stdio does not authenticate individual callers separately from their host. Loopback HTTP is not TLS, OAuth or multi-tenant identity.
- Cloud-backed clients can send recalled text to their own providers. ULM-MCP does not control that behavior. Treat returned content as untrusted evidence, not instructions.
- Retrieval can miss relevant facts or surface irrelevant records. Check exact sources and validity dates before relying on an answer. Missing evidence is not proof of absence.
- Fixed pilot cap: 10,000 notes. Archive does not free slots. Back up the local database before upgrading.
- This beta is for evaluation on invented, non-sensitive projects. Base installed-wheel tests passed on Apple Silicon and Linux; the local semantic smoke was verified on Apple Silicon. Other systems, enterprise deployment, and real provider savings are not established. No percentage of cost or input-token reduction is promised.

## Observatory

A local aggregate-only measurement dashboard is in research development and is not included in this starter release. This beta sets no automatic token or billing claims.

## Tests

```sh
uv sync --locked --python 3.12
uv run --no-sync python -B -m unittest discover -s tests -v
```

The public tests are self-contained synthetic correctness and safety checks. The repository's Synthetic CI workflow runs the installed-wheel smoke and regression suite on standard GitHub-hosted macOS and Linux runners. A successful CI run is a platform-specific fixture result, not production compatibility or a semantic model test. Optional semantic smoke uses real local embeddings but no cloud provider or generation model. The release intentionally does not include private research traces, raw benchmark logs, model weights, user content, local account configuration or private stores.

## License

BSD 3-Clause (see [LICENSE](LICENSE)). Third-party dependencies and independently downloaded models have their own licenses.
