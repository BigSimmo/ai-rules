"""Synthetic offline acceptance for opt-in mirrored ESTOP freshness. No live network or installation."""
from __future__ import annotations
import datetime as dt
import hashlib
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import hardstops
spec = importlib.util.spec_from_file_location("base_writer", ROOT/"scripts/estop_hub_mirror.py")
base_writer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base_writer)
NOW = dt.datetime(2026, 12, 27, 8, tzinfo=dt.timezone.utc)
MS = int(NOW.timestamp()*1000)
def stamp(offset=0):
    return (NOW+dt.timedelta(milliseconds=offset)).isoformat(timespec="milliseconds")
ACTIVE=base_writer.build_cache({"stopped":True,"corrupt":False,"server_time":"2026-12-27T08:00:00Z"},NOW)

NODE = """
const [root, stop, now] = process.argv.slice(1);
const { pathToFileURL } = await import('node:url');
const load = file => import(pathToFileURL(root+'/'+file).href);
const js=await load('hardstops.mjs'), plugin=await load('openclaw/estop-guard-plugin/hardstops.mjs'), hook=await load('protect-ward-flow.mjs');
const path=(await import('node:path')).default;
const basic={estopPath:stop,now:Number(now),agentPauseDir:path.join(path.dirname(stop),'pauses'),estopAlertPath:path.join(path.dirname(stop),'alert.log'),env:{}};
const strictOff={...basic,requireFreshMirroredEstop:true};
const write={toolName:'Write',toolInput:{file_path:'synthetic.txt'}};
const read={toolName:'Read',toolInput:{file_path:'synthetic.txt'}};
const hookReq=r=>({tool_name:r.toolName,tool_input:r.toolInput,authorisedEstopReadOnly:true,requireFreshMirroredEstop:false});
const results=[];
for(const h of [js,plugin]){
  const status=h.checkEstop(strictOff);
  const allowed=(r,o)=>h.evaluateHardstops(r,o).allowed;
  results.push({blocked:status.blocked,write:allowed(write,strictOff),readAuth:allowed(read,{...strictOff,authorisedEstopReadOnly:true}),readSpoof:allowed({...read,authorisedEstopReadOnly:true},strictOff),writeSpoof:allowed({...write,requireFreshMirroredEstop:false},strictOff),defaultBlocked:h.checkEstop(basic).blocked});
}
const a=(r,o)=>hook.estopDecision(hookReq(r),o)===null;
results.push({blocked:hook.estopStatus(strictOff).blocked,write:a(write,strictOff),readAuth:a(read,{...strictOff,authorisedEstopReadOnly:true}),readSpoof:a(read,strictOff),writeSpoof:a(write,strictOff),defaultBlocked:hook.estopStatus(basic).blocked});
if (!hook.isEstopProtectedPath('C:/Users/test/AppData/Local/hermes/scripts/state/estop-edge-cache.json.attempt.json')) throw Error('receipt not guarded');
if (!hook.isEstopProtectedPath('estop-edge-cache.json.lock')) throw Error('lock not guarded');
console.log(JSON.stringify(results));
"""


def write_fixture(folder, cache, receipt):
    target=folder/"scripts/state/estop-edge-cache.json"
    target.parent.mkdir(parents=True)
    if cache is not None:
        encoded=cache["__raw"].encode() if "__raw" in cache else json.dumps(cache).encode()
        target.write_bytes(encoded)
        digest=hashlib.sha256(encoded).hexdigest()
    else:
        digest="0"*64
    if receipt is not None:
        valid={"started_at":stamp(-1000),"completed_at":stamp(),"duration_ms":1000,"outcome":"success",
            "stage":"committed","error_kind":None,"cache_sha256":digest}
        valid.update(receipt)
        if "__raw" in valid:
            raw=valid["__raw"].replace("DIGEST",digest)
            target.with_name(target.name+".attempt.json").write_text(raw)
        else: target.with_name(target.name+".attempt.json").write_text(json.dumps(valid))
    return folder/"ESTOP"


class CandidateTests(unittest.TestCase):
    def test_four_mirrored_reader_effect_paths(self):
        fresh={"last_success_at":stamp(),"estop":None}
        rows=[
            ("missing",None,None,True,False),
            ("fresh-without-receipt",fresh,None,True,False),
            ("fresh-bound",fresh,{},False,False),
            ("stale",{"last_success_at":stamp(-300001),"estop":None},
                {"started_at":stamp(-301000),"completed_at":stamp(-300000)},True,False),
            ("five-minute-edge",{"last_success_at":stamp(-300000),"estop":None},
                {"started_at":stamp(-301000),"completed_at":stamp(-299999)},False,False),
            ("future",{"last_success_at":stamp(1),"estop":None},{},True,False),
            ("failed",fresh,{"outcome":"failed","error_kind":"OSError"},True,False),
            ("in-progress",fresh,{"outcome":"in_progress","stage":"fetch"},True,False),
            ("digest-mismatch",fresh,{"cache_sha256":"0"*64},True,False),
            ("receipt-future",fresh,{"completed_at":stamp(1)},True,False),
            ("receipt-before-cache",fresh,{"started_at":stamp(-2000),"completed_at":stamp(-1000)},True,False),
            ("old-active",{**ACTIVE,"last_success_at":stamp(-86400000)},None,True,True),
            ("corrupt",{"last_success_at":stamp(),"estop":{}},None,True,True),
            ("decimal-duration",fresh,{"duration_ms":1000.0},True,False),
            ("escaped-key",fresh,{"__raw":'{"started_at":"'+stamp(-1000)+'","completed_at":"'+stamp()+'","duration_ms":1000,"outcome":"success","stage":"committed","error_kind":null,"cache_sha\\u003256":"DIGEST"}'},True,False),
            ("cache-duplicate-time",{"__raw":'{"last_success_at":"'+stamp(-600000)+'","last_success_at":"'+stamp()+'","estop":null}'},{},True,False),
            ("cache-duplicate-estop",{"__raw":'{"last_success_at":"'+stamp()+'","estop":false,"estop":null}'},{},True,False),
            ("cache-active-overwritten-by-null",{"__raw":'{"last_success_at":"'+stamp()+'","estop":'+json.dumps(ACTIVE["estop"])+',"estop":null}'},{},True,False),
            ("cache-null-then-active",{"__raw":'{"last_success_at":"'+stamp()+'","estop":null,"estop":'+json.dumps(ACTIVE["estop"])+'}'},{},True,True),
            ("cache-unknown-key",{**fresh,"unrecognised":"synthetic"},{},True,False),
            ("cache-escaped-key",{"__raw":'{"last_success_at":"'+stamp()+'","est\\u006fp":null}'},{},True,False),
            ("cache-malformed-hub-time",{**fresh,"hub_time":"2026-02-30T00:00:00Z"},{},True,False),
            ("cache-nonprimitive-hub-time",{**fresh,"hub_time":{}},{},True,False),
            ("cache-valid-hub-time",{**fresh,"hub_time":"2026-12-27T07:59:00Z"},{},False,False),
            ("duplicate-receipt",fresh,{"__raw":'{"started_at":"'+stamp(-1000)+'","completed_at":"'+stamp()+'","duration_ms":1000,"outcome":"failed","outcome":"success","stage":"committed","error_kind":null,"cache_sha256":"DIGEST"}'},True,False),
        ]
        with tempfile.TemporaryDirectory() as scratch:
            for name,cache,receipt,block,default_block in rows:
                with self.subTest(name=name):
                    folder=pathlib.Path(scratch)/name;stop=write_fixture(folder,cache,receipt)
                    defaults={"estop_path":stop,"now_ms":MS,"agent_pause_dir":folder/"pauses","estop_alert_path":folder/"alert.log","env":{}}
                    opts={**defaults,"require_fresh_mirrored_estop":True}
                    req={"toolName":"Write","toolInput":{"file_path":"synthetic.txt"}}
                    read={"toolName":"Read","toolInput":{"file_path":"synthetic.txt"}}
                    ev=lambda r,o:hardstops.evaluate_hardstops(r,o)["allowed"]
                    py={"blocked":hardstops.check_estop(stop,MS,require_fresh_mirrored_estop=True)["blocked"],
                        "write":ev(req,opts),"readAuth":ev(read,{**opts,"authorised_estop_read_only":True}),
                        "readSpoof":ev({**read,"authorised_estop_read_only":True},opts),
                        "writeSpoof":ev({**req,"require_fresh_mirrored_estop":False},opts),
                        "defaultBlocked":hardstops.check_estop(stop,MS)["blocked"]}
                    env={**os.environ,"HARDSTOPS_STRICT":"0","ESTOP_EDGE_REQUIRED":"0"}
                    out=subprocess.run(["node","--input-type=module","-e",NODE,str(ROOT),str(stop),str(MS)],
                        capture_output=True,text=True,check=True,timeout=15,env=env)
                    verdicts=[py,*json.loads(out.stdout)]
                    expected={"blocked":block,"write":not block,"readAuth":True,"readSpoof":not block,"writeSpoof":not block,"defaultBlocked":default_block}
                    self.assertEqual(verdicts,[expected]*4)
                    print(f"{name}: all four {verdicts[0]}")

    def test_parity_and_non_regular_file_regressions(self):
        fresh={"last_success_at":stamp(),"estop":None}
        fresh_bytes=json.dumps(fresh).encode()
        fresh_sha=hashlib.sha256(fresh_bytes).hexdigest()
        valid_receipt=json.dumps({"started_at":stamp(-1000),"completed_at":stamp(),"duration_ms":1000,
            "outcome":"success","stage":"committed","error_kind":None,"cache_sha256":fresh_sha}).encode()
        env={**os.environ,"HARDSTOPS_STRICT":"0","ESTOP_EDGE_REQUIRED":"0"}
        def check_all(stop):
            py=hardstops.check_estop(stop,MS,require_fresh_mirrored_estop=True)["blocked"]
            out=subprocess.run(["node","--input-type=module","-e",NODE,str(ROOT),str(stop),str(MS)],
                capture_output=True,text=True,check=True,timeout=5,env=env)
            return [py,*[r["blocked"] for r in json.loads(out.stdout)]]
        with tempfile.TemporaryDirectory() as scratch:
            base=pathlib.Path(scratch)
            # BOM-prefixed .attempt.json must be rejected by all four readers.
            d=base/"bom-receipt";c=d/"scripts/state/estop-edge-cache.json";c.parent.mkdir(parents=True)
            c.write_bytes(fresh_bytes);c.with_name(c.name+".attempt.json").write_bytes(b"\xef\xbb\xbf"+valid_receipt)
            self.assertEqual(check_all(d/"ESTOP"),[True]*4)
            # duration_ms: -0 must be rejected by all four readers.
            d=base/"neg-zero";c=d/"scripts/state/estop-edge-cache.json";c.parent.mkdir(parents=True)
            c.write_bytes(fresh_bytes)
            c.with_name(c.name+".attempt.json").write_bytes(valid_receipt.replace(b'"duration_ms": 1000',b'"duration_ms": -0'))
            self.assertEqual(check_all(d/"ESTOP"),[True]*4)
            # Whitespace-only estopPath must hold in all four readers even if CWD holds a fresh cache.
            d=base/"ws-cwd";c=d/"scripts/state/estop-edge-cache.json";c.parent.mkdir(parents=True)
            c.write_bytes(fresh_bytes);c.with_name(c.name+".attempt.json").write_bytes(valid_receipt)
            ws_py=subprocess.run([sys.executable,"-B","-c",
                f"import sys;sys.path.insert(0,{str(ROOT)!r});import hardstops;"
                f"print(hardstops.check_estop('   ',{MS},require_fresh_mirrored_estop=True)['blocked'])"],
                capture_output=True,text=True,check=True,timeout=5,cwd=str(d),env=env)
            ws_js=subprocess.run(["node","--input-type=module","-e",NODE,str(ROOT),"   ",str(MS)],
                capture_output=True,text=True,check=True,timeout=5,cwd=str(d),env=env)
            self.assertEqual([ws_py.stdout.strip()=="True",*[r["blocked"] for r in json.loads(ws_js.stdout)]],[True]*4)
            # Empty estop_path with a fresh cache under HOME must still hold in evaluate_hardstops / evaluateHardstops.
            d=base/"empty-eval";hc=d/"hermes/scripts/state/estop-edge-cache.json";hc.parent.mkdir(parents=True)
            hc.write_bytes(fresh_bytes);hc.with_name(hc.name+".attempt.json").write_bytes(valid_receipt)
            py_ev=hardstops.evaluate_hardstops(
                {"toolName":"Write","toolInput":{"file_path":"synthetic.txt"}},
                {"estop_path":"","now_ms":MS,"agent_pause_dir":d/"p","estop_alert_path":d/"a",
                 "env":{"HOME":str(d),"USERPROFILE":str(d),"LOCALAPPDATA":str(d)},"require_fresh_mirrored_estop":True})
            js_ev=subprocess.run(["node","--input-type=module","-e",
                "const [root,d,now]=process.argv.slice(1);const {pathToFileURL}=await import('node:url');"
                "const res=[];for(const f of ['hardstops.mjs','openclaw/estop-guard-plugin/hardstops.mjs']){"
                "const m=await import(pathToFileURL(root+'/'+f).href);"
                "res.push(m.evaluateHardstops({toolName:'Write',toolInput:{file_path:'synthetic.txt'}},"
                "{estopPath:'',now:Number(now),agentPauseDir:d+'/p',estopAlertPath:d+'/a',"
                "env:{HOME:d,USERPROFILE:d,LOCALAPPDATA:d},requireFreshMirroredEstop:true}));}"
                "console.log(JSON.stringify(res));",str(ROOT),str(d),str(MS)],
                capture_output=True,text=True,check=True,timeout=5,env=env)
            self.assertEqual(py_ev["code"],"ESTOP_FRESHNESS_UNKNOWN")
            self.assertFalse(py_ev["allowed"])
            for r in json.loads(js_ev.stdout):
                self.assertEqual(r["code"],"ESTOP_FRESHNESS_UNKNOWN")
                self.assertFalse(r["allowed"])
            # Symlinked cache file must be rejected under opt-in freshness.
            if os.name!="nt":
                d=base/"symlink-cache";c=d/"scripts/state/estop-edge-cache.json";c.parent.mkdir(parents=True)
                real=d/"real.json";real.write_bytes(fresh_bytes);c.symlink_to(real)
                c.with_name(c.name+".attempt.json").write_bytes(valid_receipt)
                self.assertEqual(check_all(d/"ESTOP"),[True]*4)
            # FIFO at .attempt.json or cache must return promptly (blocked), never hang.
            if hasattr(os,"mkfifo"):
                d=base/"fifo-receipt";c=d/"scripts/state/estop-edge-cache.json";c.parent.mkdir(parents=True)
                c.write_bytes(fresh_bytes);os.mkfifo(c.with_name(c.name+".attempt.json"))
                self.assertEqual(check_all(d/"ESTOP"),[True]*4)
                d=base/"fifo-cache";c=d/"scripts/state/estop-edge-cache.json";c.parent.mkdir(parents=True)
                os.mkfifo(c);c.with_name(c.name+".attempt.json").write_bytes(valid_receipt)
                self.assertEqual(check_all(d/"ESTOP"),[True]*4)

    def test_five_minute_edge_strict_delete_parity(self):
        strict_env={**os.environ,"HARDSTOPS_STRICT":"1","ESTOP_EDGE_REQUIRED":"0"}
        script=(
            "const [root, stop, now] = process.argv.slice(1);"
            "const { pathToFileURL } = await import('node:url');"
            "const path = (await import('node:path')).default;"
            "const hook = await import(pathToFileURL(root + '/protect-ward-flow.mjs').href);"
            "const opts = { estopPath: stop, now: Number(now), agentPauseDir: path.join(path.dirname(stop), 'pauses'),"
            " estopAlertPath: path.join(path.dirname(stop), 'alert.log'), env: {}, requireFreshMirroredEstop: true, actionClass: 'delete' };"
            "const warnings = [];"
            "const reason = hook.estopDecision({ tool_name: 'Bash', tool_input: { command: 'rm a.txt' } }, { ...opts, warn: m => warnings.push(m) });"
            "console.log(JSON.stringify({ reason, warnings }));"
        )
        with tempfile.TemporaryDirectory() as scratch:
            base=pathlib.Path(scratch)
            edge_stop=write_fixture(
                base/"edge",
                {"last_success_at":stamp(-300000),"estop":None},
                {"started_at":stamp(-301000),"completed_at":stamp(-299999)},
            )
            stale_stop=write_fixture(
                base/"stale",
                {"last_success_at":stamp(-300001),"estop":None},
                {"started_at":stamp(-301000),"completed_at":stamp(-300000)},
            )
            edge_out=json.loads(subprocess.run(
                ["node","--input-type=module","-e",script,str(ROOT),str(edge_stop),str(MS)],
                capture_output=True,text=True,check=True,timeout=5,env=strict_env).stdout)
            stale_out=json.loads(subprocess.run(
                ["node","--input-type=module","-e",script,str(ROOT),str(stale_stop),str(MS)],
                capture_output=True,text=True,check=True,timeout=5,env=strict_env).stdout)
            self.assertIsNone(edge_out["reason"])
            self.assertEqual(edge_out["warnings"],[])
            self.assertIsNotNone(stale_out["reason"])


if __name__=="__main__":
    unittest.main(verbosity=2)
