"""Render only ULM-MCP's three reviewed public synthetic aggregate fixtures.

No dependencies, imports from the memory service, live data or network access.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
from pathlib import Path
import tempfile

ROOT = Path(__file__).resolve().parents[1]
PINS = {
    "results.json": "ced561778652accb89cc3a41ac3f6fec562cdeb42a300705104a0eb5e60ee9ea",
    "native-results.json": "399bd9609a9ea0571a78f37a7f7bf84cf2fbf3b9d79556352bb65f184cca18eb",
    "native-long-results.json": "173faa2a0b97081b27337818535b2042f319e1bc5bd5c8c3d4d9599efee45415",
}
SYNTHETIC_CASES = {
    (p, date) for p in ("orchard", "lighthouse")
    for date in ("2026-01-15T00:00:00Z", "2026-02-15T00:00:00Z")
}
LIMIT = 64 * 1024


def require(good: bool, message: str) -> None:
    if not good:
        raise ValueError(message)


def public_fixture(root: Path, name: str) -> dict:
    require(name in PINS, "Unrecognized public fixture")
    directory = root / "benchmarks"
    path = directory / name
    require(not directory.is_symlink() and not path.is_symlink() and path.is_file(),
            f"{name}: expected an ordinary public fixture file")
    with path.open("rb") as stream:
        raw = stream.read(LIMIT + 1)
    require(len(raw) <= LIMIT, f"{name}: fixture too large")
    require(hashlib.sha256(raw).hexdigest() == PINS[name],
            f"{name}: differs from reviewed public fixture; no report produced")
    data = json.loads(raw)
    require(type(data) is dict, f"{name}: expected an object")
    return data


def keys(obj: dict, expected: str) -> None:
    require(type(obj) is dict and set(obj) == set(expected.split()), "Unexpected fixture shape")


def positive(value: int) -> int:
    require(type(value) is int and 0 < value <= 10_000_000, "Invalid byte measurement")
    return value


def validate_cases(rows: list, notes: tuple[int, ...]) -> None:
    require(type(rows) is list and len(rows) == len(notes)*4, "Unexpected matched case count")
    pairs = [(r["unrelated_notes"], r["project"], r["as_of"]) for r in rows]
    require(all(type(r["unrelated_notes"]) is int for r in rows), "Invalid history length")
    require(len(set(pairs)) == len(rows) and set(pairs) == {
        (n, p, date) for n in notes for p, date in SYNTHETIC_CASES
    }, "Missing, duplicate or unrecognized synthetic cases")


def context_groups(d: dict) -> tuple[list[tuple[int,int,int,int]], tuple[int,int,int]]:
    keys(d, "absent_facet_controls actual_model_generation_calls billed_tokens client_package_version "
            "cross_store_facet_controls empty_store_controls encoder external_provider_calls metric protocol rows")
    require(d["protocol"] == "synthetic-context-handoff-v1"
            and d["client_package_version"] == "0.1.1b1"
            and d["encoder"] == "deterministic lexical fixture"
            and d["actual_model_generation_calls"] == d["external_provider_calls"] == 0
            and d["billed_tokens"] is None, "Not the supported synthetic context fixture")
    require(type(d["rows"]) is list, "Invalid rows")
    for r in d["rows"]:
        keys(r, "as_of full_context_bytes full_source_exact memory_context_bytes memory_source_exact "
                "no_memory_context_bytes no_memory_source_exact project unrelated_notes")
        require(r["full_source_exact"] is True and r["memory_source_exact"] is True
                and r["no_memory_source_exact"] is False, "Unverified evidence/control")
        for field in ("full_context_bytes", "memory_context_bytes", "no_memory_context_bytes"):
            positive(r[field])
    notes=(0,24,96)
    validate_cases(d["rows"], notes)
    controls=tuple(d[k] for k in ("empty_store_controls","absent_facet_controls","cross_store_facet_controls"))
    require(controls == (4,2,2), "Missing negative controls")
    groups=[]
    for n in notes:
        rows=[r for r in d["rows"] if r["unrelated_notes"]==n]
        groups.append((n, *(sum(r[k] for r in rows) for k in (
            "full_context_bytes","memory_context_bytes","no_memory_context_bytes"))))
    return groups, controls


def native_groups(d: dict, protocol: str, notes: tuple[int,...]) -> list[tuple[int,int,int,int]]:
    keys(d, "actual_generation_model_turns actual_http_requests actual_provider_calls billed_tokens "
            "egress_probe fixture_protocol native_cli protocol rows scripted_acknowledgements")
    count=len(notes)*4*3
    require(d["protocol"] == protocol and d["native_cli"] == "codex-cli 0.172.0"
            and d["fixture_protocol"] == "synthetic-context-handoff-v1"
            and d["actual_generation_model_turns"] == d["actual_provider_calls"] == 0
            and d["billed_tokens"] is None
            and d["actual_http_requests"] == d["scripted_acknowledgements"] == count,
            "Not the supported scripted transport fixture")
    keys(d["egress_probe"], "allowed_loopback_port other_loopback_port_blocked")
    require(all(v is True for v in d["egress_probe"].values()), "Missing isolation checks")
    require(type(d["rows"]) is list, "Invalid rows")
    for r in d["rows"]:
        keys(r, "arms as_of project unrelated_notes")
        keys(r["arms"], "empty memory transcript")
        for a in r["arms"].values():
            keys(a, "fixture_model_metadata_warning prompt_utf8_bytes request_body_bytes")
            require(a["fixture_model_metadata_warning"] is True, "Unexpected fixture metadata")
            require(positive(a["request_body_bytes"]) >= positive(a["prompt_utf8_bytes"]),
                    "Body smaller than prompt")
    validate_cases(d["rows"], notes)
    groups=[]
    for n in notes:
        rows=[r for r in d["rows"] if r["unrelated_notes"]==n]
        groups.append((n, *(sum(r["arms"][k]["request_body_bytes"] for r in rows)
                           for k in ("transcript","memory","empty"))))
    return groups


def pct(full: int, memory: int) -> str:
    return f"{abs(100*(full-memory)/full):.2f}% {'smaller' if memory<=full else 'larger'}"


def metric_panel(ident: str, title: str, sub: str, groups: list[tuple[int,int,int,int]]) -> str:
    scale=max(max(row[1:]) for row in groups)
    rows=[]
    for notes,full,memory,empty in groups:
        bars=[]
        for label, style, value in (("Full history", "full", full), ("MCP evidence", "memory", memory),
                                    ("Empty control", "empty", empty)):
            label = "Full transcript" if ident=="native" and style=="full" else label
            bars.append(f'<div class="series"><span>{label}</span><strong>{value:,} B</strong>'
                        f'<meter class="{style}" min="0" max="{scale}" value="{value}" '
                        f'aria-label="{label}, {value:,} bytes">{value:,} bytes</meter></div>')
        rows.append(f'<article class="group" data-notes="{notes}"><div class="group-head">'
                    f'<h3>{notes} irrelevant messages</h3><span class="delta {"gain" if memory<=full else "overage"}">'
                    f'{pct(full,memory)}</span></div>{"".join(bars)}</article>')
    return f'''<section class="panel" id="{ident}" aria-labelledby="{ident}-title">
<div class="eyebrow">{ "01 / CONTEXT PAYLOAD" if ident=="context" else "02 / NATIVE TRANSPORT" }</div>
<h2 id="{ident}-title">{html.escape(title)}</h2><p>{html.escape(sub)}</p>
<p class="scale">Shared scale within this panel: 0 to {scale:,} bytes. Sum of four matched cases per group.</p>
{"".join(rows)}</section>'''


STYLE = """
:root{color-scheme:dark;--bg:#0b1524;--panel:#132438;--ink:#eef6ff;--muted:#a9bfd5;--teal:#3adabf;--blue:#6ca9ff;--gold:#ffbf70;--line:#34495e}
*{box-sizing:border-box}body{margin:0;background:radial-gradient(ellipse at 98% 0%,#123d42 0%,transparent 55%),var(--bg);color:var(--ink);font:16px/1.5 system-ui,sans-serif}
main{width:min(1370px,100%);margin:auto;padding:clamp(16px,3vw,44px)}
h1,h2,h3,p{margin:0}h1{font-size:clamp(30px,5vw,54px);line-height:1.13;letter-spacing:-.03em}h2{font-size:clamp(20px,3vw,28px);line-height:1.2}
h3{font-size:16px}p{color:var(--muted);margin-top:10px}.eyebrow{font-size:12px;letter-spacing:.13em;text-transform:uppercase;font-weight:750;color:var(--teal);margin-bottom:10px}
.hero{padding-bottom:22px;border-bottom:1px solid var(--line);margin-bottom:22px}
.hero p{max-width:84ch}.hero .headline-results{color:var(--ink)}.headline-results strong{color:var(--teal)}.notice{border-left:3px solid var(--gold);padding:10px 14px;background:#1f2938;border-radius:4px;margin-top:18px;color:var(--ink)}
.stats,.panels{display:grid;gap:15px}.stats{grid-template-columns:repeat(4,minmax(0,1fr));margin-bottom:22px}
.stat,.panel,.foot{border:1px solid var(--line);border-radius:16px;background:var(--panel);padding:18px;min-width:0}
.stat strong{font-size:clamp(25px,4vw,36px);line-height:1.1;display:block;color:var(--teal);font-variant-numeric:tabular-nums}
.stat p{font-size:13px}.panels{grid-template-columns:repeat(2,minmax(0,1fr))}
.scale{font-size:13px;margin:12px 0 16px}.group{border:1px solid var(--line);border-radius:12px;padding:12px;margin:10px 0;background:#102033}.group:last-child{margin-bottom:0}
.group-head{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:8px;margin-bottom:12px}
.delta{font-size:14px;font-weight:750;white-space:nowrap}.gain{color:var(--teal)}.overage{color:var(--gold)}
.series{display:grid;grid-template-columns:minmax(0,1fr) max-content;gap:2px 8px;align-items:center;margin-top:8px;font-size:13px;color:var(--muted)}
.series strong{font-variant-numeric:tabular-nums;color:var(--ink);font-weight:620}.series meter{grid-column:1/-1;width:100%;height:13px;appearance:none;-webkit-appearance:none;display:block;background:transparent}
meter::-webkit-meter-bar{background:#263b50;border:0;border-radius:5px;height:7px}meter::-webkit-meter-optimum-value{background:var(--blue);border-radius:5px}meter.memory::-webkit-meter-optimum-value{background:var(--teal)}meter.empty::-webkit-meter-optimum-value{background:#93a6bc}
meter::-moz-meter-bar{background:var(--blue);border-radius:5px}meter.memory::-moz-meter-bar{background:var(--teal)}meter.empty::-moz-meter-bar{background:#93a6bc}
.foot{margin-top:16px}.foot h3{margin-top:14px}.foot h3:first-of-type{margin-top:0}.foot p,.foot li{max-width:100ch}.foot li{color:var(--muted);font-size:14px;overflow-wrap:anywhere}
code{font:13px ui-monospace,monospace;overflow-wrap:anywhere}ul{padding-left:22px;margin:8px 0}footer{color:var(--muted);font-size:12px;margin-top:18px}
@media(max-width:850px){.panels{grid-template-columns:1fr}.stats{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media(max-width:400px){.stat,.panel,.foot{padding:12px}.group{padding:10px}.stats,.panels{gap:10px}.series{font-size:12px}h3{font-size:14px}}
@media print{body{background:white;color:black}.panel,.stat,.foot,.group,.notice{background:white;color:black;break-inside:avoid}.series strong,p,.series,.foot li,footer{color:black}.gain,.overage,.eyebrow,.stat strong{color:#174a44}}
"""


def render_report(root: Path = ROOT) -> str:
    context, controls=context_groups(public_fixture(root,"results.json"))
    native=native_groups(public_fixture(root,"native-results.json"),"native-scripted-transport-v1",(0,24,96))
    native+=native_groups(public_fixture(root,"native-long-results.json"),"native-scripted-long-context-v1",(384,))
    return f'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>ULM-MCP Observatory | Public synthetic evidence</title><style>{STYLE}</style></head>
<body><main><header class="hero"><div class="eyebrow">ULM-MCP / Public beta 0.1.1b1</div>
<h1>Observatory</h1><p>Measured handoff evidence from the reviewed public synthetic fixtures. Two invented projects, two fixed dates and separate local MCP sessions.</p>
<p class="headline-results"><strong>{pct(context[-1][1],context[-1][2])}</strong> context payload at 96 irrelevant messages; <strong>{pct(native[-1][1],native[-1][2])}</strong> native request body at 384. Separate metrics, not predictions.</p>
<p class="notice"><strong>Offline fixture report, not live usage.</strong> Bytes are not billed tokens, costs, latency or model-answer accuracy. No live generation, provider calls, telemetry or real project data.</p></header>
<section class="stats" aria-label="Verified fixture facts">
<div class="stat"><strong>12/12</strong><p>Exact dated sources on both context evidence arms</p></div>
<div class="stat"><strong>{sum(controls)}/{sum(controls)}</strong><p>Negative controls returned no memory: {controls[0]} empty stores, {controls[1]} absent facets, {controls[2]} cross-store facets</p></div>
<div class="stat"><strong>48</strong><p>Actual local native HTTP requests; scripted acknowledgements</p></div>
<div class="stat"><strong>0</strong><p>Generation model calls and external provider calls; billed tokens unavailable</p></div>
</section><div class="panels">
{metric_panel("context","Canonical UTF-8 JSON context bytes","Compared context payloads, including explicit MCP arguments and complete structured responses. Excludes host transport framing.",context)}
{metric_panel("native","Native Codex HTTP request body bytes","Actual captured outgoing bodies to a scripted local HTTP sink, native CLI 0.172.0. Includes host envelope and reviewed prompts.",native)}
</div><section class="foot">
<h3>What the comparison means</h3>
<p>At 96 irrelevant messages the context payload is {pct(context[-1][1],context[-1][2])}, while the native body is {pct(native[2][1],native[2][2])}. Different metrics, different scales. At 384 messages, the native body is {native[-1][1]-native[-1][2]:,} bytes smaller across four matched cases.</p>
<p>Short cases are deliberately retained: MCP evidence is larger in both metrics at zero irrelevant messages. Empty is the no-evidence control; it is not credited with recovering a source. The transport endpoint returned only a scripted acknowledgement. Exact source verification comes from the preceding deterministic MCP checks, not a model answer.</p>
<p>These figures describe only these fixed fictional histories, fixture encoder, explicit facets and prefetched inputs. They do not predict production token use, billing, arbitrary semantic retrieval, live tools or model performance.</p>
<h3>Reviewed public inputs</h3><ul>
{"".join(f"<li><code>benchmarks/{name}</code><br><code>SHA-256: {digest}</code></li>" for name,digest in PINS.items())}
</ul></section><footer>Generated locally from pinned public aggregates. No scripts, external assets, storage, upload controls or network connections.</footer></main></body></html>
'''


def main() -> None:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Verify committed sample matches the pinned fixtures")
    args=parser.parse_args()
    target=ROOT/"dashboard"/"observatory.html"
    try:
        # Validate all inputs before any write.
        output=render_report().encode("utf-8")
        if args.check:
            require(target.is_file() and not target.is_symlink(), "Expected an ordinary committed sample")
            with target.open("rb") as stream:
                require(stream.read(len(output)+1) == output, "Generated report differs from committed sample")
            print("Public Observatory sample matches reviewed fixtures")
        else:
            with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".observatory-", delete=False) as stream:
                temporary=Path(stream.name)
                try:
                    stream.write(output)
                    stream.flush()
                except BaseException:
                    temporary.unlink(missing_ok=True)
                    raise
            try:
                temporary.replace(target)
            finally:
                temporary.unlink(missing_ok=True)
            print("Generated dashboard/observatory.html")
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(1,f"Observatory: {error}\n")


if __name__ == "__main__":
    main()
