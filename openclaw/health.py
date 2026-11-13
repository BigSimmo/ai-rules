"""On-demand local OpenClaw checks; no restart, settings write, scheduler or model call."""
import json
from pathlib import Path
import sys
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

APP_STATE = Path('C:/Users/joshs/AppData/Local/Packages/OpenClawFoundation.OpenClaw_rfcbke2p71se2/LocalCache/Roaming/OpenClawTray')
NATIVE_NODE = '0e37b0da43c185137e66b357b6eba9c8d0d32d5f3580a8a7619b7a19c5e91d2b'
BROWSER_NODE = '8f4c0d755088672249e3309f3e8d194e9d36a47526f7056507524ae0bee5b45c'


class LocalOnlyRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError('Local API redirects are refused')


def call_tool(name, arguments=None):
    token = (APP_STATE / 'mcp-token.txt').read_text(encoding='utf-8-sig').strip()
    body = json.dumps({'jsonrpc': '2.0', 'id': 'local-health', 'method': 'tools/call',
                       'params': {'name': name, 'arguments': arguments or {}}}).encode()
    request = Request('http://127.0.0.1:8765/', data=body, method='POST',
                      headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'})
    opener = build_opener(ProxyHandler({}), LocalOnlyRedirects())
    with opener.open(request, timeout=8) as response:
        raw = response.read(262145)
    if len(raw) > 262144:
        raise ValueError('Response too large')
    result = json.loads(raw)
    if result.get('error') or result.get('result', {}).get('isError'):
        raise ValueError('API tool unavailable')
    text = ''.join(item['text'] for item in result['result']['content'] if item.get('type') == 'text')
    return json.loads(text)


def collect_gateway_connection(api=call_tool):
    try:
        status = api('app.status')
        return status.get('connectionStatus') == 'Connected' and status.get('nodeConnected') is True
    except Exception:
        return False


def collect_checks(api=call_tool):
    checks = {}
    native_browser_proxy_enabled = None
    checks['gateway_connection'] = collect_gateway_connection(api)
    try:
        value = api('app.settings.get', {'name': 'NodeBrowserProxyEnabled'})
        if type(value) is bool:
            native_browser_proxy_enabled = value
    except Exception:
        pass
    try:
        nodes = api('app.nodes')
        def online(node_id, capability):
            return any(n.get('NodeId') == node_id and n.get('IsOnline') is True
                       and capability in n.get('Capabilities', []) for n in nodes)
        checks['native_node'] = online(NATIVE_NODE, 'system')
        checks['browser_node'] = online(BROWSER_NODE, 'browser')
    except Exception:
        checks['native_node'] = checks['browser_node'] = False
    try:
        execution = api('system.run', {'command': ['C:\\Windows\\System32\\cmd.exe', '/d', '/s', '/c', 'echo OPENCLAW_HEALTH_OK'], 'timeoutMs': 5000})
        checks['local_execution'] = (execution.get('exitCode') == 0 and execution.get('success') is True
                                     and execution.get('timedOut') is False
                                     and execution.get('stdout', '').strip() == 'OPENCLAW_HEALTH_OK')
    except Exception:
        checks['local_execution'] = False
    return {'ok': all(checks.values()), 'checks': checks,
            'observations': {'native_browser_proxy_enabled': native_browser_proxy_enabled},
            'browser_action': 'not_exercised',
            'cloud_originated_request': 'not_exercised',
            'scope': 'Current local API, configured nodes and fixed local command; optional desktop proxy state is informational; no repair actions.'}


def main():
    result = collect_checks()
    print(json.dumps(result, separators=(',', ':')))
    return 0 if result['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
