"""Vendor v5 API backend: fixed HTTPS origin, instant extraction, no automatic retry."""
import http.client
import io
import json
import re
import socket
import subprocess
import sys
import pathlib
import urllib.error
import time
import urllib.parse
import urllib.request

API_ORIGIN = 'https://api.supermemory.ai'


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise RuntimeError('Redirect refused; bearer credentials remain on the fixed API origin')


class DeadlineReader(io.RawIOBase):
    """Check elapsed budget at each recv used by HTTP buffered readline/read."""
    def __init__(self, sock, remaining):
        self._sock=sock
        self._raw=sock.makefile('rb',buffering=0)
        self._remaining=remaining
    def readable(self):return True
    def readinto(self, buffer):
        self._sock.settimeout(self._remaining())
        return self._raw.readinto(buffer)
    def close(self):
        try:self._raw.close()
        finally:super().close()


class DeadlineSocket:
    def __init__(self,sock,remaining):self._sock=sock;self._remaining=remaining
    def __getattr__(self,name):return getattr(self._sock,name)
    def makefile(self,mode,*args,**kwargs):
        if mode!='rb':raise ValueError('Only HTTP binary response stream supported')
        return io.BufferedReader(DeadlineReader(self._sock,self._remaining))
    def sendall(self,data,*args,**kwargs):
        self._sock.settimeout(self._remaining())
        return self._sock.sendall(data,*args,**kwargs)


class DeadlineHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self,remaining):super().__init__();self._remaining=remaining
    def https_open(self,req):
        remaining=self._remaining
        class Connection(http.client.HTTPSConnection):
            def connect(self):
                self.timeout=remaining()
                def create(address, timeout=None, source_address=None):
                    # DNS is an OS call without a portable elapsed cancellation
                    # contract; check before/after, then budget each TCP attempt.
                    remaining()
                    addresses=socket.getaddrinfo(address[0],address[1],0,socket.SOCK_STREAM)
                    error=None
                    for family,kind,proto,_,endpoint in addresses:
                        sock=socket.socket(family,kind,proto)
                        try:
                            sock.settimeout(remaining())
                            if source_address:sock.bind(source_address)
                            sock.connect(endpoint)
                            remaining()
                            return sock
                        except OSError as exc:
                            error=exc;sock.close()
                    if error:raise error
                    raise OSError('No fixed-origin address resolved')
                self._create_connection=create
                http.client.HTTPConnection.connect(self)
                self.sock.settimeout(remaining())
                self.sock=self._context.wrap_socket(self.sock,server_hostname=self.host)
                remaining()
                self.sock=DeadlineSocket(self.sock,remaining)
        return self.do_open(Connection,req,context=self._context)


class ApiBackend:
    def __init__(self, *, credential, opener=None, sleeper=None, deadline=None, clock=None):
        self._isolated = opener is None
        self.opener = opener or urllib.request.build_opener(DeadlineHTTPSHandler(self.remaining), NoRedirect(), urllib.request.ProxyHandler({}))
        # Dedicated Windows Credential Manager target, or approved Linux secret injection.
        self._credential = credential
        self.sleep = sleeper or time.sleep
        self.clock = clock or time.monotonic
        self.deadline = deadline

    def remaining(self):
        remaining = 20.0 if self.deadline is None else self.deadline - self.clock()
        if remaining <= 0:
            raise TimeoutError('Shared operation deadline exhausted')
        return min(20.0, remaining)

    def configured(self):
        return bool(self._credential)

    def request(self, method, path, data=None):
        if not self._isolated:
            return self._request_in_process(method, path, data)
        # The worker owns transport only. Reservations and accepted IDs stay in
        # the parent, so cancellation cannot erase an acknowledged POST receipt.
        if not self._credential:
            raise PermissionError('Supermemory API credential is not configured; no request sent')
        route, separator, query = path.partition('?')
        if (method not in {'GET', 'POST'} or not re.fullmatch(r'/ns/[A-Za-z0-9_:-]+/(?:document(?:/[A-Za-z0-9_-]+)?|search)', route)
                or (separator and (method != 'GET' or query != 'include=memories'))):
            raise ValueError('Only explicit namespace data routes are permitted')
        started = self.clock()
        budget = self.remaining()
        payload = json.dumps({'credential': self._credential, 'method': method,
                              'path': path, 'data': data, 'budget': budget}).encode()
        child = subprocess.Popen([sys.executable, '-I', str(pathlib.Path(__file__).resolve()),
                                  '--transport-worker'], stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                 creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        timed_out = False
        try:
            output, _ = child.communicate(payload, timeout=max(0.001, budget - (self.clock() - started)))
        except subprocess.TimeoutExpired:
            # A Python thread cannot cancel native DNS. Terminate the transport
            # process and reap it before returning; no worker survives timeout.
            child.kill()
            output, _ = child.communicate()
            timed_out = True
            # A complete worker envelope already in the pipe is an acknowledgement,
            # even if interpreter teardown stalled. Parse only the full drained
            # stdout below; partial JSON remains delivery_unknown, never retried.
        except BaseException:
            if child.poll() is None:
                child.kill()
            child.communicate()
            raise
        if child.returncode and not timed_out:
            raise RuntimeError('Transport worker failed; delivery unknown; no automatic retry')
        try:
            envelope = json.loads(output)
            if envelope['state'] == 'ok':
                return envelope['result']
            if envelope['state'] == 'http_error':
                raise urllib.error.HTTPError(API_ORIGIN, envelope['code'], 'Provider rejected request', {}, None)
        except (ValueError, KeyError, TypeError):
            pass
        if timed_out:
            raise TimeoutError('Transport deadline exhausted; delivery unknown; no automatic retry') from None
        raise RuntimeError('Transport failed; delivery unknown; no automatic retry')

    def _request_in_process(self, method, path, data=None):
        key = self._credential
        if not key:
            raise PermissionError('Supermemory API credential is not configured; no request sent')
        route, separator, query = path.partition('?')
        if (method not in {'GET', 'POST'} or not re.fullmatch(r'/ns/[A-Za-z0-9_:-]+/(?:document(?:/[A-Za-z0-9_-]+)?|search)', route)
                or (separator and (method != 'GET' or query != 'include=memories'))):
            raise ValueError('Only explicit namespace data routes are permitted')
        payload = json.dumps(data).encode('utf-8') if data is not None else None
        request = urllib.request.Request(API_ORIGIN + path, data=payload, method=method,
                                         headers={'Authorization': 'Bearer ' + key,
                                                  'Content-Type': 'application/json'})
        # urllib has no automatic HTTP retry. No other origin or proxy receives the credential.
        with self.opener.open(request, timeout=self.remaining()) as response:
            # read1 bounds ordinary body reads more closely than read(n).
            # DeadlineReader also checks each recv inside HTTP buffered headers
            # and chunk framing, before those parsers return control here.
            # Re-arm the CPython HTTP
            # socket with the remaining total budget before each read.
            chunks=[]; size=0
            while True:
                remaining=self.remaining()
                sock=getattr(getattr(getattr(response, 'fp', None), 'raw', None), '_sock', None)
                if sock is not None:
                    sock.settimeout(remaining)
                elif self.deadline is not None and not getattr(response, 'deadline_test_transport', False):
                    raise RuntimeError('Deadline-capable HTTP response required')
                chunk=response.read1(min(8192,200001-size))
                # Retain a completed acknowledgement even if its final read used
                # the last fraction of the deadline; no optional readback follows.
                if not chunk:break
                chunks.append(chunk);size+=len(chunk)
                if size>200000:raise ValueError('Oversized API response')
                # JSON acknowledgement complete: retain it before optional work.
                try:return json.loads(b''.join(chunks))
                except (ValueError,UnicodeDecodeError):pass
            body=b''.join(chunks)
            if len(body) > 200000:
                raise ValueError('Oversized API response')
            return json.loads(body)

    def read_source(self, namespace, source):
        namespace_path = '/ns/' + urllib.parse.quote(namespace, safe='')
        document = self.request('GET', namespace_path + '/document/' + urllib.parse.quote(source, safe='') + '?include=memories')
        if document.get('id') != source:
            raise ValueError('GET document identity differs from save acknowledgement')
        if document.get('namespace', namespace) != namespace:
            raise ValueError('GET document namespace differs from the requested destination')
        return {'namespace': namespace, 'source_id': source, 'content': document.get('content'),
                'content_truncated': False, 'source_status': document.get('system', {}).get('status'),
                'dreaming_status': document.get('system', {}).get('dreamingStatus'),
                'extracted_entry_count': len([x for x in document.get('memories', [])
                                               if x.get('isLatest') and not x.get('isForgotten')])}

    def __call__(self, namespace, body):
        if self.deadline is None:self.deadline=self.clock()+65.0
        namespace_path = '/ns/' + urllib.parse.quote(namespace, safe='')
        result = self.request('POST', namespace_path + '/document', {
            'content': body, 'dreaming': 'instant', 'taskType': 'memory',
            'metadata': {'source': 'curated-save-only-adapter', 'captureMode': 'summary-only'}})
        source = result.get('id')
        if not isinstance(source, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', source):
            raise ValueError('No source receipt')
        accepted={'namespace':namespace,'source_id':source,'content':None,
                  'content_truncated':False,'source_status':'accepted_readback_unavailable'}
        info = {}
        # Same three-read bound as approved; wider spacing (0s, 3s, 6s after the
        # first) lets provider processing finish so more saves verify in-run.
        for index in range(3):
            try:
                if index:
                    delay=3.0*index
                    if self.remaining() <= delay:return accepted
                    self.sleep(delay)
                self.remaining()
                info = self.read_source(namespace, source)
            except Exception:
                return accepted
            state = info.get('source_status')
            if state == 'failed' or (state == 'done' and info.get('dreaming_status') == 'done'):
                break
        return info


def _transport_worker():
    # No state paths, credentials lookup, ledger access, subprocesses or retries.
    # Parent timeout includes interpreter startup, DNS, TLS, send and response.
    try:
        message = json.loads(sys.stdin.buffer.read(65537))
        budget = min(20.0, float(message['budget']))
        backend = ApiBackend(credential=message['credential'], deadline=time.monotonic() + budget)
        backend._isolated = False
        result = backend._request_in_process(message['method'], message['path'], message.get('data'))
        envelope = {'state': 'ok', 'result': result}
    except urllib.error.HTTPError as exc:
        envelope = {'state': 'http_error', 'code': exc.code}
    except Exception:
        envelope = {'state': 'transport_error'}
    sys.stdout.write(json.dumps(envelope))
    sys.stdout.flush()


if __name__ == '__main__' and sys.argv[1:] == ['--transport-worker']:
    _transport_worker()
