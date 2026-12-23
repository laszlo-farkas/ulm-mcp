"""Generate documented ULM-MCP SVG illustrations using only stdlib.

The context chart uses the exact grouped totals from results.json.
The architecture and timeline are explanatory diagrams, not measured data.
"""
from pathlib import Path
from html import escape
import json

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "illustrations"
INK = "#e9f1fb"
MUTED = "#a9bad0"
BLUE = "#59a5fa"
TEAL = "#42d5bd"
GOLD = "#f4b65d"
BG = "#0e1929"
PANEL = "#17283c"
BORDER = "#31485e"

def t(x, y, value, size=24, color=INK, weight=400, anchor="start"):
    return f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-family="-apple-system,BlinkMacSystemFont,Arial,sans-serif" font-size="{size}" font-weight="{weight}" fill="{color}">{escape(str(value))}</text>'

def rect(x,y,w,h,fill=PANEL,stroke=BORDER,rx=18):
    return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{fill}" stroke="{stroke}"/>'

def arrow(x1,y1,x2,y2,color=BLUE,bidirectional=False):
    start = ' marker-start="url(#arrow)"' if bidirectional else ""
    return f'<path d="M{x1} {y1} L{x2} {y2}" stroke="{color}" stroke-width="3" fill="none"{start} marker-end="url(#arrow)"/>'

def box(x,y,w,h,headline,lines,accent=BLUE):
    body = rect(x,y,w,h) + rect(x+18,y+18,5,h-36,accent,accent,2) + t(x+37,y+48,headline,25,INK,650)
    for i,line in enumerate(lines):
        body += t(x+37,y+81+i*27,line,18,MUTED)
    return body

def svg(name,title,desc,height,body):
    data = f'''<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="{height}" viewBox="0 0 1200 {height}" role="img" aria-labelledby="title description">
<title id="title">{escape(title)}</title><desc id="description">{escape(desc)}</desc>
<defs><marker id="arrow" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto-start-reverse"><path d="M0 0 L8 4 L0 8 Z" fill="{BLUE}"/></marker></defs>
<rect width="1200" height="{height}" rx="24" fill="{BG}"/>
<rect x="34" y="34" width="8" height="61" rx="4" fill="{TEAL}"/>
{t(58,61,"ULM-MCP",20,TEAL,700)}
{t(58,94,title,30,INK,700)}
{body}
</svg>'''
    (OUT/name).write_text(data + "\n")

def architecture():
    b=t(58,132,"Explicit project memory, not replayed conversations",21,MUTED)
    b+=box(58,190,300,142,"Agent A",["Records an approved","dated decision"],BLUE)
    b+=box(842,190,300,142,"Agent B",["Requests relevant evidence","with date and facet"],TEAL)
    b+=box(430,190,340,142,"Local MCP server",["Validates, ranks and","returns bounded evidence"],TEAL)
    b+=arrow(358,241,430,241); b+=arrow(842,280,770,280)
    b+=arrow(770,222,842,222)
    b+=box(66,400,480,140,"SQLite / canonical store",["Original text, source, versions","Validity window and conflict state"],BLUE)
    b+=box(654,400,480,140,"Qdrant / derived index",["Lexical fixture or local embeddings","Ranks candidates; not a truth authority"],TEAL)
    b+=arrow(540,332,305,400,bidirectional=True); b+=arrow(660,332,890,400,bidirectional=True)
    b+=t(600,590,"One explicitly selected local store  •  no automatic chat recording",21,MUTED,500,"middle")
    svg("handoff.svg","Two agents, one project memory",
        "Agent A writes an approved decision. Agent B requests bounded evidence from the same local MCP server. Canonical SQLite data and a derived Qdrant index remain distinct.",626,b)

def timeline():
    b=t(58,132,"An invented policy changes; old evidence remains available for a historical query.",21,MUTED)
    b+=box(62,183,490,143,"12-minute dispatch",["SYN-ORCHARD-1","Valid Jan 1 to Feb 1 (exclusive)"],BLUE)
    b+=box(648,183,490,143,"28-minute dispatch",["SYN-ORCHARD-2","Valid from Feb 1; replaces prior ID"],TEAL)
    b+=arrow(552,254,648,254)
    b+=t(602,236,"update",17,MUTED,500,"middle")
    b+=f'<path d="M305 326 V365 M895 326 V365" fill="none" stroke="{BORDER}" stroke-width="2"/>'
    b+=t(305,391,"Jan 15 query → 12 minutes",23,BLUE,650,"middle")
    b+=t(895,391,"Feb 15 query → 28 minutes",23,TEAL,650,"middle")
    b+=t(600,443,"Exact original source + date, not just the most similar text",21,MUTED,500,"middle")
    svg("decision-timeline.svg","Versioned decisions survive handoff",
        "Fictional 12-minute dispatch policy valid until February 1, replaced by a 28-minute policy. Historical and current queries retrieve their corresponding records.",480,b)

def context_chart():
    d=json.loads((ROOT/"benchmarks/results.json").read_text())
    assert d["protocol"]=="synthetic-context-handoff-v1"
    rows=d["rows"]
    groups=[]
    for notes in (0,24,96):
        selected=[r for r in rows if r["unrelated_notes"]==notes]
        assert len(selected)==4 and all(r["memory_source_exact"] and r["full_source_exact"] for r in selected)
        f,m,e=[sum(r[k] for r in selected) for k in ("full_context_bytes","memory_context_bytes","no_memory_context_bytes")]
        groups.append((notes,f,m,e))
    b=t(58,132,"Total UTF-8 JSON context bytes per four matched synthetic cases",21,MUTED)
    b+=rect(66,162,20,20,BLUE,BLUE,4)+t(94,180,"Full transcript",19,MUTED)
    b+=rect(306,162,20,20,TEAL,TEAL,4)+t(334,180,"MCP evidence",19,MUTED)
    b+=rect(532,162,20,20,GOLD,GOLD,4)+t(560,180,"Empty context (no source)",19,MUTED)
    for i,(notes,f,m,e) in enumerate(groups):
        x=58+i*374; y=218; w=336; panel_h=335
        limit=6000 if i==0 else 100000
        b+=rect(x,y,w,panel_h)
        b+=t(x+24,y+40,f"{notes} irrelevant messages",22,INK,650)
        b+=t(x+24,y+64,f"Scale 0–{limit:,} bytes",16,MUTED)
        for j,(value,col,label) in enumerate(((f,BLUE,"Transcript"),(m,TEAL,"MCP"),(e,GOLD,"Empty"))):
            line=y+106+j*62
            b+=t(x+24,line,label,18,MUTED,500)
            b+=t(x+w-24,line,f"{value:,}",19,INK,650,"end")
            b+=rect(x+24,line+11,w-48,12,"#26394e","#26394e",6)
            # Tiny baseline remains proportionate to its actual length.
            b+=rect(x+24,line+11,(w-48)*value/limit,12,col,col,6)
        diff=(f-m)/f*100
        label=f"{abs(diff):.2f}% {'smaller' if diff>=0 else 'larger'}"
        b+=t(x+w/2,y+314,label,23,TEAL if diff>=0 else GOLD,700,"middle")
    b+=t(600,593,"12/12 exact source handoffs  •  8/8 negative controls",23,INK,650,"middle")
    b+=t(600,627,"Illustrative fixture, not model input tokens, billed usage, latency or cost.",19,MUTED,500,"middle")
    svg("context-comparison.svg","What changes as history gets longer?",
        "Four comparisons at each history length; full transcript 3912, 26436 and 94116 bytes versus MCP 5260 bytes at each length. Empty context 556 bytes, no exact source. First panel has its own explicitly labelled scale. Synthetic byte measurement only.",663,b)

if __name__=="__main__":
    OUT.mkdir(parents=True,exist_ok=True)
    architecture()
    timeline()
    context_chart()
