<div align="center">

<img src="docs/illustrations/ulm-mcp-logo.png" width="96" height="96" alt="ULM-MCP logo" />

# ULM-MCP

**Shared project memory for AI agents**

[![License](https://img.shields.io/badge/license-BSD--3--Clause-blue)](LICENSE)
[![CI](https://img.shields.io/github/actions/workflow/status/laszlo-farkas/ulm-mcp/ci.yml?branch=main&label=CI)](https://github.com/laszlo-farkas/ulm-mcp/actions/workflows/ci.yml)
[![Public beta](https://img.shields.io/github/v/release/laszlo-farkas/ulm-mcp?include_prereleases&label=public%20beta)](https://github.com/laszlo-farkas/ulm-mcp/releases)
![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![macOS and Linux base tests](https://img.shields.io/badge/tested-macOS%20%2B%20Linux-228B70)
![MCP stdio](https://img.shields.io/badge/MCP-local%20stdio-148C9B)
![Local-first](https://img.shields.io/badge/storage-local--first-5367B0)

[Install](#try-it-in-minutes) · [Architecture](docs/ARCHITECTURE.md) · [Agent clients](docs/CLIENTS.md) · [Benchmarks](benchmarks/README.md) · [Releases](https://github.com/laszlo-farkas/ulm-mcp/releases) · [Feedback](#feedback-and-ideas) · [Support](#support)

</div>

**Public beta (0.1.1b1)** · A local-first shared project memory server for AI agents using the Model Context Protocol (MCP).

The install commands, platform badges and published measurements on this page refer to that public beta. Unreleased candidate notes describe source under review, not a downloadable update. Private development version ordering is not a public upgrade path.

**The problem is not only long conversations. It is the cost of delegating work between agents.**

I started ULM-MCP because multi-agent workflows can spend a surprising amount of context explaining the project to the next agent before it even starts the task. A coordinator using an agent harness may have to repeat prior decisions, constraints, rationale and relevant history every time it delegates work to a fresh worker. The more agents involved, the more opportunities there are to repeat that context.

ULM-MCP gives cooperating agents a shared, source-aware project memory. Instead of passing the whole conversation, a coordinator can record important decisions once and an authorized worker can retrieve the relevant original evidence when needed. The task itself and its specific instructions still belong in the handoff. ULM-MCP complements orchestration and agent harnesses; it is not an orchestrator, an automatic chat logger, a new model or a guarantee of savings.

## Watch the concept

[![Watch the ULM-MCP delegation explainer: a coordinator repeatedly passes prior context to a worker](docs/illustrations/delegation-video-preview.png)](https://youtu.be/E1qpZDXeajE)

[Watch on YouTube (1:58)](https://youtu.be/E1qpZDXeajE) · [Project website](https://laszlo-farkas.com/apps/ulm-mcp/)

## Try it in minutes

Install [uv](https://docs.astral.sh/uv/getting-started/installation/), then run one command. No repository clone or model download:

```sh
uv tool install --python 3.12 'ulm-mcp @ https://github.com/laszlo-farkas/ulm-mcp/releases/download/v0.1.1b1/ulm_mcp-0.1.1b1-py3-none-any.whl#sha256=365432e0bbb5637988c818a622b667d3b042bfc1a9bf605fbd6968a03f8ca074'
```

Verify the command with `"$(uv tool dir --bin)/ulm-mcp" --help`. Python 3.12 base installed-wheel tests passed on Apple Silicon and Linux; Windows is not supported in this beta. The wheel version and SHA-256 are pinned; dependencies resolve within the package's version ranges.

- [Complete installation guide](docs/INSTALL.md): quick install, one-shot uvx, exact model download, and uninstall.
- [Configure Claude Code or Codex](docs/CLIENTS.md): local MCP connection and a fictional handoff exercise.
- [Reproducible source installation](docs/INSTALL.md#5-reproducible-development-install): locked dependencies and actual two-session MCP smoke.
- [Back up or prepare a recovery copy](docs/INSTALL.md#6-back-up-or-prepare-a-recovery-copy): private SQLite snapshots using the source-clone scripts.

## Enable local semantic retrieval

The quick installation supports an explicit lexical fixture for a fictional demo. For actual local semantic recall, install the `semantic` extra and download Nomic Embed Text v1.5 separately at the documented upstream revision. See the [complete semantic installation steps](docs/INSTALL.md#2-add-semantic-retrieval-optional). Model weights are not bundled or fetched automatically; use a different memory store from the lexical fixture.

## Why a shared memory?

An agent can finish a session while another starts with no reliable project context. ULM-MCP stores explicit, dated decisions and original sources so that a compatible local MCP client can retrieve relevant evidence without copying an entire conversation. Read the [architecture and design rationale](docs/ARCHITECTURE.md) and [reproducible benchmark](benchmarks/README.md), including exact results and cases where the memory payload is larger. No real model token or cost savings are claimed.

![Two agents share explicitly recorded project decisions through local MCP, with canonical SQLite storage and a derived Qdrant index](docs/illustrations/handoff.svg)

![A historical query returns the original 12-minute dispatch policy and a later query retrieves the replacement 28-minute policy](docs/illustrations/decision-timeline.svg)

## Measured in a reproducible fixture

![Canonical UTF-8 JSON context bytes: MCP evidence is larger for two short decisions alone but smaller in synthetic histories with 24 or 96 irrelevant messages; the empty arm contains no source](docs/illustrations/context-comparison.svg)

**The larger the irrelevant history, the more room there is to reduce repeated context.** In this fixed synthetic example, the scoped MCP evidence was 94.41% smaller than the full context containing 96 irrelevant messages; the shortest case was 34.46% larger. [Read the method, exact result table and runnable code](benchmarks/README.md).

The separate native Codex scripted transport test includes the real host request framing. At 384 irrelevant fictional messages, the actual outgoing HTTP body was **68.86% smaller** across four matched cases (541,404 vs 168,568 bytes). The 96-message body was 35.25% smaller; no model was invoked.

![Actual native HTTP request body bytes, showing larger gains for longer synthetic histories](docs/illustrations/native-transport.svg)

[Reproduce the actual native transport experiment](benchmarks/NATIVE-TRANSPORT.md). Neither context size nor HTTP body bytes are billed tokens, model-answer quality or cost savings.

[Explore the offline benchmark Observatory](dashboard/README.md), a self-contained report generated from the same reviewed public synthetic measurements.

## What it provides

- Explicit note ingestion and relevance-ranked recall, using local embeddings with the semantic extra.
- Versioned decisions, dated recall, conflict reporting and exact original-source retrieval.
- Reversible compact representation and bounded recall responses. The configured response budget is UTF-8 bytes, not measured model tokens.
- SQLite WAL canonical storage, derived Qdrant index, associations, consolidation preview and opt-in reversible archive. No automatic permanent deletion.
- Local stdio by default; optional bearer-protected loopback HTTP, only for one trusted local scope.
- Optional local Ollama evidence verifier; disabled unless configured. An answerable label is not proof of truth or authorization. The original-evidence projection is experimental.

**Unreleased development candidate:** one-call exact original recall is being evaluated. The published v0.1.1b1 wheel does not support this mode. See [candidate behavior and limits](docs/ARCHITECTURE.md#unreleased-exact-original-recall). The download instructions above still install the published beta.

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

The Observatory is an aggregate-only fixture report accompanying the source repository and the development candidate's source archive, not part of the installed wheel. It reproduces the documented public synthetic measurements; it does not collect automatic token or billing data.

## Tests

```sh
uv sync --locked --python 3.12
uv run --no-sync python -B -m unittest discover -s tests -v
```

The public tests are self-contained synthetic correctness and safety checks. The repository's Synthetic CI workflow runs the installed-wheel smoke and regression suite on standard GitHub-hosted macOS and Linux runners. A successful CI run is a platform-specific fixture result, not production compatibility or a semantic model test. Optional semantic smoke uses real local embeddings but no cloud provider or generation model. The release intentionally does not include private research traces, raw benchmark logs, model weights, user content, local account configuration or private stores.

## Feedback and ideas

I'd love to hear what you think of ULM-MCP. Ideas, suggestions, questions, and critical feedback are all welcome, especially if you've tried sharing memory between different agents. Please [open an issue](https://github.com/laszlo-farkas/ulm-mcp/issues) with your thoughts. A small, reproducible example using fictional data is particularly helpful for investigating unexpected results.

Thank you for trying this early beta and helping shape what it becomes.

## Support

Optional PayPal tips help support ongoing development and maintenance. ULM-MCP remains completely free and open source.

<a href="https://paypal.me/laszlofarkas78/5USD">
  <img src="https://img.shields.io/badge/Buy%20me%20a%20coffee-$5-FF8406?style=for-the-badge&logo=buymeacoffee&logoColor=white" alt="Buy me a coffee ($5)">
</a>
&nbsp;
<a href="https://paypal.me/laszlofarkas78">
  <img src="https://img.shields.io/badge/Support%20this%20project-Any%20amount-168B75?style=for-the-badge&logo=paypal&logoColor=white" alt="Support this project (choose any amount)">
</a>

## License

BSD 3-Clause (see [LICENSE](LICENSE)). Third-party dependencies and independently downloaded models have their own licenses.
