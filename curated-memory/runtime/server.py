"""Inactive until a human-approved policy and securely injected API credential exist."""
import importlib
import json
import pathlib
import sys
import api_backend
import guard
import admission
import memory_ops
from credential_store import WindowsCredentialStore

READ_ONLY = '--read-only' in sys.argv

ROOT = pathlib.Path(__file__).resolve().parent
BOOT_RUNTIME_SHA256 = admission.runtime_identity(ROOT)
STATE = (pathlib.Path.home() / 'LocalNotes/BasicMemory/curated-supermemory' if sys.platform == 'win32'
         else pathlib.Path.home() / '.local/state/curated-supermemory')
POLICY = STATE / 'approved-policy.json'  # Shared across client copies, not shipped.
LEDGER = STATE / 'budget.sqlite'  # Provisioned once; missing/replaced ledger fails closed.
SCHEMA = {'type': 'object', 'additionalProperties': False,
          'required': ['namespace', 'topic_key', 'content', 'checked_nonclinical'],
          'properties': {
              'namespace': {'type': 'string', 'enum': sorted(guard.SCOPES)},
              'topic_key': {'type': 'string', 'minLength': 1, 'maxLength': 80},
              'content': {'type': 'string', 'minLength': 1, 'maxLength': 4096},
              'checked_nonclinical': {'type': 'boolean', 'const': True}}}


def dispatch(method, params, *, internal_writer=False, deadline=None):
    global BOOT_RUNTIME_SHA256
    if method == 'initialize':
        requested = params.get('protocolVersion')
        version = requested if requested in {'2025-11-25', '2025-06-18', '2025-03-26', '2024-11-05'} else '2025-06-18'
        return {'protocolVersion': version, 'capabilities': {'tools': {}},
                'serverInfo': {'name': 'curated-save-only', 'version': '1.0.0'}}
    if method == 'ping':
        return {}
    if method == 'resources/list':
        return {'resources': []}
    if method == 'resources/templates/list':
        return {'resourceTemplates': []}
    if method == 'prompts/list':
        return {'prompts': []}
    if method == 'tools/list':
        return {'tools': ([] if READ_ONLY else [{'name': 'save_curated_memory',
                           'description': 'Save one checked nonclinical note in an explicit approved space. '
                                          'No forgetting, URL/file upload, transcript capture or model inference. '
                                          'Budget and native approval must be installed by the human-approved setup. '
                                          'Queued acknowledgement is not extracted-memory proof.',
                           'inputSchema': SCHEMA,
                           'annotations': {'readOnlyHint': False, 'destructiveHint': False,
                                           'idempotentHint': True, 'openWorldHint': True}}]) + memory_ops.tools()}
    if method == 'tools/call':
        current_sha = admission.runtime_identity(ROOT)
        if BOOT_RUNTIME_SHA256 != current_sha:
            importlib.reload(guard)
            importlib.reload(api_backend)
            importlib.reload(admission)
            importlib.reload(memory_ops)
            BOOT_RUNTIME_SHA256 = admission.runtime_identity(ROOT)
        if params.get('name') in {'recall_context', 'memory_status'}:
            return memory_ops.dispatch(params['name'], params.get('arguments') or {})
        if params.get('name') != 'save_curated_memory':
            raise ValueError('Unknown tool; only curated saving is exposed')
        if READ_ONLY and not internal_writer:
            raise PermissionError('Direct writer disabled; lifecycle bridge is the sole writer')
        guard.candidate(params.get('arguments'))
        if not POLICY.is_file():
            raise PermissionError('No human-approved standing policy installed; no request sent')
        approval = json.loads(POLICY.read_text(encoding='utf-8'))
        if sys.platform != 'win32':
            raise PermissionError('This commissioned host admission is Windows-only')
        credential = admission.admit(approval, STATE, ROOT, WindowsCredentialStore().snapshot)
        backend = api_backend.ApiBackend(credential=credential, deadline=deadline)
        budget = guard.Budget(LEDGER, approval)
        try:
            result = guard.save(params.get('arguments'), budget, backend)
            result['account_fingerprint'] = approval['account_fingerprint']
            memory_ops.record_status('save', result)
            return {'content': [{'type': 'text', 'text': json.dumps(result)}],
                    'structuredContent': result,
                    'isError': result.get('state') in {'ingestion_failed', 'delivery_unknown'}}
        finally:
            budget.db.close()
    raise ValueError('Unsupported method')


def main():
    while True:
        line = sys.stdin.readline(65538)
        if not line:
            break
        if len(line) > 65536:
            raise SystemExit('Oversized protocol input; stopped before any provider operation')
        try:
            request = json.loads(line)
        except ValueError:
            print(json.dumps({'jsonrpc': '2.0', 'id': None, 'error': {'code': -32700, 'message': 'Invalid JSON'}}), flush=True)
            continue
        if not isinstance(request, dict) or 'id' not in request:
            continue
        try:
            result = dispatch(request.get('method'), request.get('params') or {})
            response = {'jsonrpc': '2.0', 'id': request['id'], 'result': result}
        except (PermissionError, ValueError) as exc:
            response = {'jsonrpc': '2.0', 'id': request['id'], 'error': {
                'code': -32602, 'message': f'Configuration or scoped input rejected: {exc}'}}
        except Exception:
            response = {'jsonrpc': '2.0', 'id': request['id'], 'error': {
                'code': -32603, 'message': 'Delivery unknown or transport failure; no automatic retry'}}
        print(json.dumps(response), flush=True)


if __name__ == '__main__':
    main()
