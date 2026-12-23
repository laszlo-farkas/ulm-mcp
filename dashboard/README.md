# ULM-MCP Observatory

A small, self-contained offline report for the reviewed public synthetic benchmarks. It is not a live monitoring dashboard or a token-usage calculator. It displays the canonical context payload and actual native HTTP body metrics separately, sums all four matched cases per group, includes the unfavorable short-history examples and shows the empty control separately.

Download the [standalone HTML file](observatory.html) (use GitHub's raw/download button) and open it locally in a browser. It contains no scripts, external assets, analytics, live data imports or network calls.

## Reproduce

From a checkout of this repository, with Python 3.11+:

```sh
python3 dashboard/build_observatory.py
python3 dashboard/build_observatory.py --check
python3 -B -m unittest discover -s dashboard -v
```

The standard library is sufficient. The optional native or semantic dependencies are not needed. The generator reads only the three already-reviewed public fixture JSON files in `benchmarks/`. It verifies their pinned SHA-256 values before parsing, checks the expected protocols, matched cases, evidence and control conditions, then writes the deterministic report atomically. Any missing, changed, oversized or unrecognized file fails before writing. There is deliberately no import option for personal, production or other benchmark data. Updating the fixtures requires reviewing the new public evidence and deliberately updating the pins and tests; do not turn off validation.

See the [context handoff methodology](../benchmarks/README.md) and [native transport methodology](../benchmarks/NATIVE-TRANSPORT.md). A smaller payload or request body is not a measured token, billing, latency or reasoning-quality improvement.
