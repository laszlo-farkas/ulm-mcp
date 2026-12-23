"""Measure actual native Codex HTTP request bodies to a scripted loopback sink.
This is macOS-only and requires Codex 0.172.0. No external model or account is
used. No raw requests are saved; only aggregate byte measurements are emitted.
"""
from __future__ import annotations

import argparse
import asyncio
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile

from context_handoff import run, transcript

MODEL = "ulm-synthetic-model"
ACK = "Scripted ULM transport acknowledgement; no model answer."
FIXTURE_KEY = "ulm-local-fixture-not-a-secret"
EXPECTED_VERSION = "codex-cli 0.172.0"
SANDBOX = "/usr/bin/sandbox-exec"
DENY = "(version 1)(allow default)(deny network*)"
MAX_REQUEST_BYTES = 512 * 1024

def canonical(val):
    return json.dumps(val, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False)

def unique_object(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("Repeated JSON key")
        out[key] = value
    return out

def reject_constant(_):
    raise ValueError("Non-JSON constant")

def egress_profile(port):
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("Bad fixture port")
    return DENY + f'(allow network-outbound (remote ip "localhost:{port}"))'

def private_env(home):
    return {"HOME": str(home), "CODEX_HOME": str(home / ".codex"),
            "TMPDIR": str(home), "PATH": "/usr/bin:/bin",
            "ULM_FIXTURE_KEY": FIXTURE_KEY}

def probe():
    # Verify a different listener is denied before any native fixture requests.
    with tempfile.TemporaryDirectory(prefix="ulm-egress-probe-") as raw, \
         socket.socket() as allowed, socket.socket() as blocked:
        home=Path(raw)
        for listener in (allowed, blocked):
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            listener.settimeout(1)
        a,b=[x.getsockname()[1] for x in (allowed,blocked)]
        code = """
import errno,socket,sys
for p, permitted in ((int(sys.argv[1]),True),(int(sys.argv[2]),False)):
    with socket.socket() as client:
        client.settimeout(1)
        try:
            client.connect(("127.0.0.1",p))
        except OSError as err:
            if permitted or err.errno not in (errno.EPERM, errno.EACCES):
                raise
        else:
            if not permitted: raise RuntimeError("Other port unexpectedly accessible")
"""
        subprocess.run([SANDBOX,"-p",egress_profile(a),sys.executable,"-IBc",code,str(a),str(b)],
                       env=private_env(home),cwd=home,stdin=subprocess.DEVNULL,
                       capture_output=True,timeout=5,check=True)
        allowed.accept()[0].close()
        try:
            conn,_=blocked.accept()
        except TimeoutError:
            pass
        else:
            conn.close()
            raise RuntimeError("Unexpected second listener request")
    return {"allowed_loopback_port": True, "other_loopback_port_blocked": True}

class Sink(HTTPServer):
    def __init__(self,prompt):
        self.prompt=prompt
        self.requests=0
        self.measurement=None
        super().__init__(("127.0.0.1",0), Capture)
        self.timeout=10

    def get_request(self):
        sock,addr=super().get_request()
        sock.settimeout(4)
        return sock,addr

class Capture(BaseHTTPRequestHandler):
    def log_message(self,*_):
        pass

    def refuse(self,status=400):
        self.send_response(status)
        self.send_header("Content-Length","0")
        self.send_header("Connection","close")
        self.end_headers()
        self.close_connection=True

    def do_POST(self):
        s=self.server
        s.requests+=1
        if s.requests!=1 or self.path!="/v1/responses":
            return self.refuse(404)
        if self.headers.get_all("Authorization",[])!=["Bearer "+FIXTURE_KEY]:
            return self.refuse(403)
        if self.headers.get_all("Transfer-Encoding") or self.headers.get_all("Content-Encoding"):
            return self.refuse(415)
        lengths=self.headers.get_all("Content-Length",[])
        if len(lengths)!=1 or not re.fullmatch(r"[0-9]{1,6}",lengths[0]):
            return self.refuse()
        size=int(lengths[0])
        if size>MAX_REQUEST_BYTES:
            return self.refuse(413)
        try:
            body=self.rfile.read(size)
            if len(body)!=size:
                return self.refuse()
            val=json.loads(body,object_pairs_hook=unique_object,parse_constant=reject_constant)
            if val["model"]!=MODEL: return self.refuse(422)
            user=[p["text"] for item in val["input"] if item.get("role")=="user"
                  for p in item.get("content",[]) if p.get("type")=="input_text"]
            if user.count(s.prompt)!=1: return self.refuse(422)
            # No MCP catalog or tool output; the fixture passes prefetched context
            # as a single reviewed prompt, exactly the same host for all arms.
            if any(t.get("name","").startswith("mcp__") for t in val["tools"]):
                return self.refuse(422)
            if any(i.get("type")=="function_call_output" for i in val["input"]):
                return self.refuse(422)
            s.measurement={"request_body_bytes":len(body),
                           "prompt_utf8_bytes":len(s.prompt.encode("utf-8"))}
            return self.emit_ack()
        except (ValueError,TypeError,KeyError,OSError,AttributeError):
            return self.refuse()

    def emit_ack(self):
        part={"type":"output_text","text":ACK,"annotations":[]}
        item={"id":"msg_ulm_scripted","type":"message","role":"assistant",
              "status":"completed","content":[part]}
        response={"id":"resp_ulm_scripted","object":"response","status":"completed",
                  "model":MODEL,"output":[item],
                  "usage":{"input_tokens":0,"output_tokens":0,"total_tokens":0}}
        events=[
            {"type":"response.output_item.added","output_index":0,"item":{**item,"content":[],"status":"in_progress"}},
            {"type":"response.content_part.added","item_id":item["id"],"output_index":0,"content_index":0,"part":{**part,"text":""}},
            {"type":"response.output_text.delta","item_id":item["id"],"output_index":0,"content_index":0,"delta":ACK},
            {"type":"response.output_text.done","item_id":item["id"],"output_index":0,"content_index":0,"text":ACK},
            {"type":"response.content_part.done","item_id":item["id"],"output_index":0,"content_index":0,"part":part},
            {"type":"response.output_item.done","output_index":0,"item":item},
            {"type":"response.completed","response":response}
        ]
        self.send_response(200)
        self.send_header("Content-Type","text/event-stream")
        self.send_header("Connection","close")
        self.end_headers()
        for event in events:
            self.wfile.write(("event: "+event["type"]+"\ndata: "+json.dumps(event)+"\n\n").encode())
        self.wfile.flush()
        self.close_connection=True

def capture(codex,payload):
    # No arbitrary incoming prompt; payload originates only from the fixed
    # context_handoff.run fixture observer, after source verification.
    prompt="Fictional context transport fixture. Do not execute actions.\n"+canonical(payload)
    with tempfile.TemporaryDirectory(prefix="ulm-native-transport-") as raw, Sink(prompt) as sink:
        home=Path(raw)
        cfg=home/".codex"; cfg.mkdir(mode=0o700)
        work=home/"work"; work.mkdir(mode=0o700)
        config=(f'model = "{MODEL}"\nmodel_provider = "ulm_local"\napproval_policy = "never"\nweb_search = "disabled"\n'
                '[model_providers.ulm_local]\nname = "ULM synthetic loopback fixture"\n'
                f'base_url = "http://127.0.0.1:{sink.server_port}/v1"\n'
                'env_key = "ULM_FIXTURE_KEY"\nwire_api = "responses"\nrequest_max_retries = 0\nstream_max_retries = 0\n')
        p=cfg/"config.toml"
        p.write_text(config); p.chmod(0o600)
        env=private_env(home)
        check=subprocess.run([SANDBOX,"-p",DENY,str(codex),"mcp","list","--json"],
                             env=env,cwd=work,stdin=subprocess.DEVNULL,capture_output=True,timeout=10,check=True)
        assert json.loads(check.stdout)==[], "Unexpected MCP catalog"
        with ThreadPoolExecutor(1) as pool:
            worker=pool.submit(sink.handle_request)
            completed=subprocess.run([SANDBOX,"-p",egress_profile(sink.server_port),str(codex),
                 "exec","--ephemeral","--skip-git-repo-check","--sandbox","read-only","--json",prompt],
                 cwd=work,env=env,stdin=subprocess.DEVNULL,capture_output=True,timeout=22)
            worker.result(timeout=6)
        assert sink.requests==1 and sink.measurement is not None and completed.returncode==0, "One-request fixture refused"
        assert p.read_text()==config, "Private fixture config changed"
        events=[json.loads(line) for line in completed.stdout.splitlines()]
        turns=[e for e in events if e.get("type")=="turn.completed"]
        items=[e.get("item",{}) for e in events if e.get("type")=="item.completed"]
        answers=[i.get("text") for i in items if i.get("type")=="agent_message"]
        assert len(turns)==1 and answers==[ACK], "Missing scripted acknowledgement"
        warnings = [i for i in items if i.get("type") != "agent_message"]
        expected_warning = f"Model metadata for `{MODEL}` not found. Defaulting to fallback metadata; this can degrade performance and cause issues."
        assert len(warnings)==1 and warnings[0].get("type")=="error" and warnings[0].get("message")==expected_warning, "Unexpected action, warning, or tool use"
        return {**sink.measurement, "fixture_model_metadata_warning": True}

def main():
    if not __debug__:
        raise SystemExit("Assertions must be enabled for this fixture; no turn was run")
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ulm",type=Path,help="Installed ULM-MCP executable")
    parser.add_argument("codex",type=Path,help="Trusted installed Codex CLI 0.172.0")
    parser.add_argument("--extended",action="store_true",help="Run a separate fixed 384-note longer-history extension (12 requests)")
    opt=parser.parse_args()
    if sys.platform!="darwin" or not Path(SANDBOX).is_file():
        raise SystemExit("Required macOS egress sandbox unavailable; no native turn run")
    codex=opt.codex.resolve()
    with tempfile.TemporaryDirectory(prefix="ulm-native-version-") as raw:
        home=Path(raw)
        v=subprocess.run([SANDBOX,"-p",DENY,str(codex),"--version"],env=private_env(home),
                         cwd=home,stdin=subprocess.DEVNULL,capture_output=True,check=True,timeout=10)
        assert v.stdout.decode().strip()==EXPECTED_VERSION,"Unverified native CLI version"
    confinement=probe()
    cases=[]
    fixture=asyncio.run(run(opt.ulm.resolve(),observe_context=lambda case,arms:cases.append((case,arms))))
    assert len(cases)==len(fixture["rows"])==12
    if opt.extended:
        extended=[]
        for case,arms in cases:
            if case["unrelated_notes"]!=96: continue
            authored=[record["decision_record"] for record in arms["transcript"]["history"] if "decision_record" in record]
            assert len(authored)==2
            long_history={"question":arms["transcript"]["question"],"history":transcript(authored,384)}
            extended.append(({**case,"unrelated_notes":384},{**arms,"transcript":long_history}))
        cases=extended
        assert len(cases)==4
    observations=[]
    for case,arms in cases:
        row={**case,"arms":{}}
        for arm in ("transcript","memory","empty"):
            row["arms"][arm]=capture(codex,arms[arm])
        observations.append(row)
    result={"protocol":"native-scripted-long-context-v1" if opt.extended else "native-scripted-transport-v1","native_cli":EXPECTED_VERSION,
            "fixture_protocol":fixture["protocol"],"egress_probe":confinement,
            "actual_http_requests":len(observations)*3,"scripted_acknowledgements":len(observations)*3,
            "actual_provider_calls":0,"actual_generation_model_turns":0,
            "billed_tokens":None,"rows":observations}
    print(json.dumps(result,indent=2,sort_keys=True))

if __name__=="__main__":
    main()
