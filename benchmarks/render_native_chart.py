"""Generate native transport chart from exact recorded synthetic aggregate JSON."""
from render_charts import ROOT, OUT, svg, rect, t, INK, MUTED, BLUE, TEAL, GOLD
import json

def main():
    first = json.loads((ROOT / "benchmarks/native-results.json").read_text())
    extended = json.loads((ROOT / "benchmarks/native-long-results.json").read_text())
    assert first["protocol"] == "native-scripted-transport-v1"
    assert extended["protocol"] == "native-scripted-long-context-v1"
    assert first["actual_provider_calls"] == extended["actual_provider_calls"] == 0
    assert first["actual_http_requests"] == 36 and extended["actual_http_requests"] == 12
    rows = first["rows"] + extended["rows"]
    groups = []
    for notes in (0, 24, 96, 384):
        group = [r for r in rows if r["unrelated_notes"] == notes]
        assert len(group) == 4
        full, memory = (sum(r["arms"][arm]["request_body_bytes"] for r in group)
                        for arm in ("transcript","memory"))
        groups.append((notes, full, memory))
    max_bytes = 550_000
    assert all(f <= max_bytes and m <= max_bytes for _,f,m in groups)
    b = t(58,132,"Actual HTTP request body bytes from a native Codex CLI, four cases per group",21,MUTED)
    b += rect(58,161,20,20,BLUE,BLUE,4)+t(86,178,"Full transcript",19,MUTED)
    b += rect(330,161,20,20,TEAL,TEAL,4)+t(358,178,"Prefetched MCP evidence",19,MUTED)
    b += t(1136,178,"Shared scale: 0–550,000 bytes",16,MUTED,500,"end")
    for idx,(notes,full,memory) in enumerate(groups):
        y=207+idx*92
        b += rect(58,y,1084,82,fill="#17283c" if idx!=3 else "#13332f",stroke="#31485e" if idx!=3 else "#2b816d",rx=14)
        b += t(79,y+31,f"{notes} irrelevant notes",18,INK,650)
        diff=(full-memory)/full*100
        b += t(79,y+59,f"{abs(diff):.2f}% {'smaller' if diff>=0 else 'larger'}",21,TEAL if diff>=0 else GOLD,700)
        for j,(value,col) in enumerate(((full,BLUE),(memory,TEAL))):
            bar_y=y+17+j*31
            b += rect(287,bar_y,666,16,"#26394e","#26394e",8)
            b += rect(287,bar_y,666*value/max_bytes,16,col,col,8)
            b += t(1118,bar_y+15,f"{value:,}",19,INK,650,"end")
    b += t(600,609,"48 actual local requests • fixed non-model acknowledgements • 0 provider calls",22,INK,650,"middle")
    b += t(600,643,"Synthetic request-body measurement, not live model tokens or billing.",19,MUTED,500,"middle")
    OUT.mkdir(parents=True,exist_ok=True)
    svg("native-transport.svg","Longer history, smaller actual request body",
        "Native CLI scripted local transport measurement: 0 messages 0.91% larger, 24 messages 11.44% smaller, 96 messages 35.25% smaller, 384 messages 68.86% smaller. No actual provider calls or model generation.",677,b)

if __name__ == "__main__":
    main()
