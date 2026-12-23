# Native client transport: longer histories

The [context handoff fixture](README.md) shows that the relevant evidence can remain bounded while a hypothetical transcript grows. A production agent host also adds a substantial fixed request envelope. To measure that difference rather than assume payload bytes equal API usage, this second, independent experiment captures the **actual HTTP request body** emitted by the installed Codex CLI.

The experiment ran on macOS with Codex CLI 0.172.0 and the independently installed ULM-MCP 0.1.1b1 wheel. The server is a local, scripted HTTP sink that returns a fixed acknowledgement, not an actual model. No real provider credentials, generation calls, or company or personal data are involved. It is not a benchmark of model reasoning, token usage, latency, or cost.

![Actual native request body sizes for synthetic context histories of different lengths](../docs/illustrations/native-transport.svg)

## Reproduce

The optional native transport harness requires macOS, a trusted existing Codex CLI 0.172.0 binary, and a working OS egress sandbox. It is not needed to use ULM-MCP. From the repository root, install the base dependencies and package as described in the README. Then run:

```sh
uv run --no-sync python benchmarks/native_transport.py .venv/bin/ulm-mcp "$(command -v codex)"
uv run --no-sync python benchmarks/native_transport.py .venv/bin/ulm-mcp "$(command -v codex)" --extended
```

The version and egress tests are mandatory. The runner stops if the expected CLI, operating system sandbox, or isolation is unavailable. It makes no permanent client configuration changes. Do not disable sandboxing or replace the loopback sink with a real provider.

The experiment initially rejected the CLI's fixture-model metadata warning. It now explicitly permits only the known exact synthetic-model fallback warning, records its presence in every observation, and rejects any other completed action or tool use. The artificial model metadata and scripted response are a further limitation: a real provider request may differ.

## What is measured

The unchanged fixed context fixture records dated decisions in two stores via actual MCP writer processes and verifies the exact original on independent reader processes. The positive cases supply the same verified three arms as before: full transcript, scoped prefetched memory evidence and no context. The first protocol captures 36 HTTP requests (12 matched cases x 3 arms). Each arm uses a fresh temporary Codex home, no MCP catalog, one reviewed prompt, the same fictional model identifier and same scripted server. In the memory arm the actual retrieved response and query arguments are forwarded as data; they are not model-generated summaries.

The second, declared extension takes the same four source-verified date/project cases and adds 384 invented irrelevant discussion messages to the full transcript. It captures another 12 requests. It does not change the earlier protocol, nor does it represent a randomly sampled production transcript.

The OS sandbox denies network access except the sink's exact loopback port, and a separate probe confirms another local listener is blocked. The runner checks one request, exact reviewed prompt, valid request framing, absent MCP tool catalog, unchanged private configuration and fixed acknowledgement. It captures only actual UTF-8 HTTP body bytes and known prompt bytes; it does not persist raw requests or access account configuration. The result reports zero generation-model and external provider calls, and null billed tokens. Scripted zero usage fields are not billing observations.

## Results

Both protocols were run twice on December 23, 2026. Each produced identical aggregate JSON on repetition: [36-request results](native-results.json) and [12-request longer-context extension](native-long-results.json).

| Irrelevant messages per history | Full transcript request bytes | MCP evidence request bytes | Empty request bytes | MCP relative difference |
|---:|---:|---:|---:|---:|
| 0 | 167,052 | 168,568 | 163,360 | 0.91% larger |
| 24 | 190,344 | 168,568 | 163,360 | 11.44% smaller |
| 96 | 260,328 | 168,568 | 163,360 | 35.25% smaller |
| 384 | 541,404 | 168,568 | 163,360 | 68.86% smaller |

Each row sums four matched cases, two invented projects at two fixed dates. In the longest fixture the native HTTP body was **372,836 bytes smaller** across the four cases. The evidence remained exact in the preceding MCP source verification. Empty context does not carry the original source and is not credited with an answer. The endpoint returned only a scripted acknowledgement, so no arm receives a real model-answer accuracy score.

Compare this table with the context-only metric (94.41% lower in the 96-message example). The 96-message native request-body reduction is 35.25%, not 94.41%. The difference is host framing, instructions and tools that do not disappear when the evidence shrinks. The first arm is slightly worse, and even with long histories these values are tied to this exact synthetic host, model placeholder and prompt construction. Actual model-driven MCP tool calls can require additional separate requests, and a cloud provider may use caching or different serialization. This test is intentionally a prefetched, single-request transport comparison, not a claim about a standard Codex or Claude agent turn with live tools.

Reproduce the graphic using `python benchmarks/render_native_chart.py`. Future live-model tests need a separate approved synthetic protocol, actual input/output/cache receipts and independent answer-quality assessment.
