# Reproducible evidence: synthetic context handoff v1

**Question:** Can the same factual decision move between two separate local MCP sessions without replaying the complete invented project history, and how large are the compared context payloads?

This is a deterministic systems test of ULM-MCP v0.1.1b1. It is not an AI model-answer benchmark. No generation model, external provider, model API key or real project data is used. It exercises the installed MCP command and an explicit fixture encoder.

## Reproduce

From the repository root, on Python 3.12:

```sh
uv sync --locked --python 3.12
uv run --no-sync python benchmarks/context_handoff.py .venv/bin/ulm-mcp
```

For a clean installed-wheel experiment, follow the repository's [CI workflow](../.github/workflows/ci.yml), which installs locked base dependencies, builds and installs a wheel into an isolated environment, and checks that the imported package originates there. The benchmark writes only disposable fictional stores under a temporary directory, closes sessions and removes its own temporary data.

Run twice to check that the aggregate observations reproduce. Numeric payload size can change when dependencies, serialization or implementation change; do not compare undocumented versions. The published result is [results.json](results.json), obtained from the independently installed public beta wheel on December 23, 2026. Two consecutive runs produced identical aggregate JSON.

## Frozen fixture design

- Two invented projects: Orchard parcel dispatch and Lighthouse equipment inspection. Each contains distinct keys, facets and source references.
- Each project has one original decision effective January 1 and one replacement effective February 1. The actual public MCP writer records both; it must pass the returned predecessor ID. It exits before a second installed MCP process opens the same store.
- Each reader asks the same explicit facet-scoped question at January 15 and February 15. The expected record is fixed by the input fixture, not chosen from retrieved output. For each date use 0, 24 and 96 irrelevant fictional messages in the full-history arm. These yield 12 matched positive comparisons.
- Both decision versions and the original source text appear in the full-history arm. The memory arm includes the question plus all explicit MCP recall/source arguments and both complete structured MCP responses; the exact candidate ID, source ref, validity start/end and original wording are checked.
- The empty-context arm contains the exact question but no prior evidence. It is not credited with a correct source. Four actual empty-store recall controls, two absent-facet controls and two explicit cross-store-facet queries must return no memories. No unrelated project data is available to the isolated store.
- All three arms are canonical JSON objects encoded as UTF-8 with fixed sorting and separators. This measures **context payload bytes**, not raw wire bytes, host-injected tool schemas, model API inputs, latency, or billed tokens. Tool responses may appear differently in an actual host. The full-history extractor is a deterministic fixture oracle, not a generation model.

## Results

![Measured UTF-8 JSON context payload bytes, with distinct scales explicitly labelled and no billed-token claim](../docs/illustrations/context-comparison.svg)

All 12 positive cases returned the exact dated source on both evidence-bearing arms. All eight negative controls returned no memory. The table sums four cases per history length (two projects x two dates) without dropping the unfavorable case.

| Irrelevant messages per history | Full history (bytes) | MCP evidence (bytes) | Empty context (bytes) | Relative MCP payload difference |
|---:|---:|---:|---:|---:|
| 0 | 3,912 | 5,260 | 556 | 34.46% larger |
| 24 | 26,436 | 5,260 | 556 | 80.10% smaller |
| 96 | 94,116 | 5,260 | 556 | 94.41% smaller |

Calculation: `100 * (full_context_bytes - memory_context_bytes) / full_context_bytes`, aggregated over each group. A negative result means memory evidence is larger. The reference baseline contains two authored decisions plus padding, not a naturally sampled developer corpus. The shorter empty context cannot recover the source.

## Interpretation

The existence of a bounded, exact handoff is a useful system property. In this controlled example, additional irrelevant chat makes the transcript larger while the relevant record stays fixed. The result is **not** a claim of 80% or 94% token or cost savings. In the short case ULM-MCP is worse on this metric. Even with long histories, real agent clients introduce repeated instructions, tool schemas, additional model calls, caching, response framing, retrieval failures and variable context construction. Those can outweigh payload savings.

The fixture uses an explicit known facet and lexical search text. It does not evaluate arbitrary paraphrases or unbiased semantic retrieval. The local semantic smoke test is separate. Cross-store tests demonstrate the behavior of separately selected store paths plus facets, not multi-tenant authorization.

## Next measurements

For real cross-model experiments, freeze a new synthetic corpus and rubric before running generation, use the same task and model settings in each arm, retain actual per-request input/output/cache token receipts, and record tool-call overhead and elapsed time. Report exact correct evidence, unsupported answers, abstentions, stale decisions and conflicts, not just average size. Include no-memory and full-history baselines, short contexts, no-answer tasks, cold and repeated turns, and failure cases. Billable usage can be claimed only when receipts establish it.

To regenerate these SVG illustrations from the recorded fixture results: `python benchmarks/render_charts.py`. The two architecture diagrams are explanatory, while the bar chart uses the actual result JSON.

## Actual native request size

See the [independent scripted native Codex transport evaluation](NATIVE-TRANSPORT.md), including the longer 384-message extension. The measured native HTTP body was 35.25% smaller for 96 messages and 68.86% smaller for 384 messages, not the context-only 94.41%. The full transcript and memory inputs were verified separately; no actual model generation or billed token saving was measured.
