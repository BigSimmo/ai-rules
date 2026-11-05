"""Offline real-child tests. Generated fixtures never contact a provider."""
import importlib.util
import json
import pathlib
import subprocess
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

ROOT=pathlib.Path(__file__).resolve().parents[1]/'runtime'
SOURCE=(ROOT/'api_backend.py').read_text()

class Tests(unittest.TestCase):
    def fixture(self, folder, preamble, name='fixture'):
        path=pathlib.Path(folder)/(name+'.py')
        path.write_text(SOURCE.replace('    # No state paths, credentials lookup, ledger access, subprocesses or retries.',preamble+'\n    # No state paths, credentials lookup, ledger access, subprocesses or retries.'))
        spec=importlib.util.spec_from_file_location(name,path)
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        return module

    def timed(self, module, call):
        children=[];real=subprocess.Popen
        def spawn(*args,**kw):
            child=real(*args,**kw);children.append(child);return child
        started=time.monotonic()
        with patch.object(module.subprocess,'Popen',side_effect=spawn):
            result=call()
        elapsed=time.monotonic()-started
        self.assertTrue(children)
        self.assertTrue(all(child.poll() is not None for child in children),'unreaped transport child')
        self.assertLess(elapsed,8.0)
        return result,elapsed,len(children)

    def test_native_dns_stall_is_killed_and_reaped(self):
        with tempfile.TemporaryDirectory() as folder:
            module=self.fixture(folder,"    socket.getaddrinfo = lambda *a, **kw: time.sleep(30)")
            backend=module.ApiBackend(credential='synthetic',deadline=time.monotonic()+3.0)
            def call():
                with self.assertRaises(TimeoutError):
                    backend.request('POST','/ns/codex_continuity/document',{'content':'synthetic'})
            _,elapsed,count=self.timed(module,call)
            self.assertEqual(count,1)
            print(json.dumps({'case':'dns_stall','elapsed_seconds':round(elapsed,3),'children':count,'reaped':True}))

    def test_stalled_http_after_post_keeps_accepted_id(self):
        seen=[]
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args): pass
            def do_POST(self):
                self.rfile.read(int(self.headers.get('Content-Length',0)));seen.append('POST')
                body=b'{"id":"synthetic_accepted_id"}'
                self.send_response(200);self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body);self.wfile.flush()
            def do_GET(self):
                seen.append('GET');time.sleep(5)
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            with tempfile.TemporaryDirectory() as folder:
                module=self.fixture(folder,"    global API_ORIGIN\n    API_ORIGIN = 'http://127.0.0.1:%s'" % server.server_port)
                backend=module.ApiBackend(credential='synthetic',deadline=time.monotonic()+4.0)
                result,elapsed,count=self.timed(module,lambda:backend('codex_continuity','synthetic'))
                self.assertEqual(result['source_id'],'synthetic_accepted_id')
                self.assertEqual(result['source_status'],'accepted_readback_unavailable')
                self.assertEqual(seen,['POST','GET'])
                self.assertEqual(count,2)
                print(json.dumps({'case':'ack_then_http_stall','elapsed_seconds':round(elapsed,3),'children':count,'reaped':True,'accepted_id_retained':True,'requests':seen}))
        finally:
            server.shutdown();server.server_close();thread.join()

    def test_completed_worker_returns_json(self):
        with tempfile.TemporaryDirectory() as folder:
            module=self.fixture(folder,"    ApiBackend._request_in_process = lambda *args, **kwargs: {'id':'synthetic_id'}")
            backend=module.ApiBackend(credential='synthetic',deadline=time.monotonic()+4)
            result,_,count=self.timed(module,lambda:backend.request('POST','/ns/codex_continuity/document',{}))
            self.assertEqual(result,{'id':'synthetic_id'});self.assertEqual(count,1)

    def test_unknown_post_reservation_is_retained_and_not_retried(self):
        # Exercise the installed guard without live admission, ledger or providers.
        spec=importlib.util.spec_from_file_location('fixture_guard',r'C:\Users\joshs\LocalNotes\BasicMemory\curated-supermemory\runtime\guard.py')
        guard=importlib.util.module_from_spec(spec);spec.loader.exec_module(guard)
        class Budget:
            state=None
            def reserve(self,*args):
                return {'duplicate':self.state is not None,'reservation_id':'synthetic_reservation','state':self.state or 'reserved'}
            def finish(self,ident,state,*args):self.state=state
        args={'namespace':'codex_continuity','topic_key':'fixture-timeout','content':'2026-11-06. Synthetic fixture. Offline test.','checked_nonclinical':True}
        budget=Budget()
        with tempfile.TemporaryDirectory() as folder:
            module=self.fixture(folder,"    socket.getaddrinfo = lambda *a, **kw: time.sleep(30)")
            backend=module.ApiBackend(credential='synthetic',deadline=time.monotonic()+3.0)
            def call():
                with self.assertRaises(RuntimeError):guard.save(args,budget,backend)
            _,_,count=self.timed(module,call)
            self.assertEqual(budget.state,'delivery_unknown');self.assertEqual(count,1)
            fresh=module.ApiBackend(credential='synthetic',deadline=time.monotonic()+1)
            with patch.object(module.subprocess,'Popen',side_effect=AssertionError('duplicate must not spawn')):
                result=guard.save(args,budget,fresh)
            self.assertEqual(result['new_remote_calls'],0)
            self.assertEqual(result['state'],'delivery_unknown')

    def test_completed_ack_survives_worker_teardown_stall(self):
        with tempfile.TemporaryDirectory() as folder:
            module=self.fixture(folder,"    import atexit\n    atexit.register(lambda: time.sleep(30))\n    ApiBackend._request_in_process = lambda *args, **kwargs: {'id':'synthetic_teardown_ack'}")
            backend=module.ApiBackend(credential='synthetic',deadline=time.monotonic()+3.0)
            result,elapsed,count=self.timed(module,lambda:backend.request('POST','/ns/codex_continuity/document',{}))
            self.assertEqual(result,{'id':'synthetic_teardown_ack'});self.assertEqual(count,1)
            print(json.dumps({'case':'ack_then_teardown_stall','elapsed_seconds':round(elapsed,3),'ack_retained':True,'reaped':True}))

    def test_incomplete_ack_during_teardown_is_unknown(self):
        with tempfile.TemporaryDirectory() as folder:
            module=self.fixture(folder,"    sys.stdout.write('{\"state\":\"ok\",\"result\":'); sys.stdout.flush(); time.sleep(30)")
            backend=module.ApiBackend(credential='synthetic',deadline=time.monotonic()+3.0)
            def call():
                with self.assertRaises(TimeoutError):backend.request('POST','/ns/codex_continuity/document',{})
            _,_,count=self.timed(module,call)
            self.assertEqual(count,1)

    def test_validation_precedes_worker(self):
        with tempfile.TemporaryDirectory() as folder:
            module=self.fixture(folder,'    pass')
            with patch.object(module.subprocess,'Popen',side_effect=AssertionError('must not spawn')):
                with self.assertRaises(PermissionError):module.ApiBackend(credential='').request('POST','/ns/codex_continuity/document')
                with self.assertRaises(ValueError):module.ApiBackend(credential='synthetic').request('DELETE','/ns/codex_continuity/document')
                with self.assertRaises(TimeoutError):module.ApiBackend(credential='synthetic',deadline=time.monotonic()-1).request('POST','/ns/codex_continuity/document')

if __name__=='__main__': unittest.main(verbosity=2)
