"""On-demand local OpenClaw checks; no restart, settings write, scheduler or model call."""
import json
from pathlib import Path
import subprocess
import sys
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

NATIVE_NODE = 'f1deb025c0f1b66aa3a1c25601e932919c7da8381df1b7cd8255c97d1f432269'
BROWSER_NODE = '8f4c0d755088672249e3309f3e8d194e9d36a47526f7056507524ae0bee5b45c'
RELAY_HEALTH_URL = 'http://127.0.0.1:18889/healthz'
RELAY_MARKER = b'josh-cloud-ws-relay-v1\n'
PHONE_HEALTH = Path('C:/Users/joshs/Tools/OpenClaw/CloudConnection/phone_health.py')
NODE_EXE = Path('C:/Users/joshs/Tools/OpenClaw/BrowserNode/runtime/node.exe')
PC_NODE_CONFIG = Path('C:/Users/joshs/.openclaw-windows-browser/openclaw.json')


class LocalOnlyRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError('Local API redirects are refused')


def collect_gateway_connection(opener=None):
    try:
        client = opener or build_opener(ProxyHandler({}), LocalOnlyRedirects())
        request = Request(RELAY_HEALTH_URL, method='GET')
        with client.open(request, timeout=5) as response:
            body = response.read(len(RELAY_MARKER) + 1)
            return response.status == 200 and body == RELAY_MARKER
    except Exception:
        return False


def collect_phone_health(runner=subprocess.run):
    try:
        result = runner(
            [sys.executable, '-B', str(PHONE_HEALTH), '--status'],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=120,  # lane E 22 Nov: serve budget 35 s + probe 50 s
            encoding='utf-8', creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        if result.returncode != 0:
            return False
        data = json.loads(result.stdout)
        return (isinstance(data, dict)
                and all(data.get(k) is True for k in ('local', 'private_route', 'tailnet_http', 'tailnet_ws')))
    except Exception:
        return False


def collect_browser_node_health(node_id=BROWSER_NODE, runner=subprocess.run):
    try:
        script = Path(__file__).resolve().with_name('hosted_health.mjs')
        result = runner(
            [str(NODE_EXE), str(script), '--node-health', node_id],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=75,  # lane E 22 Nov: node import + 30 s exec probe
            encoding='utf-8', creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        if result.returncode not in (0, 1) or len(result.stdout) > 4096:
            return False, False
        data = json.loads(result.stdout)
        if not isinstance(data, dict):
            return False, False
        connected, executed = data.get('browser_node'), data.get('local_execution')
        if type(connected) is not bool or type(executed) is not bool:
            return False, False
        # The probe exits 0 only after both checks pass and cannot execute while disconnected.
        if (result.returncode == 0) != executed or (executed and not connected):
            return False, False
        return connected, executed
    except Exception:
        return False, False


def collect_pc_exec_mode(path=PC_NODE_CONFIG):
    """True when the PC node's local exec mode is 'full', False otherwise, None when unreadable. Reads one field only."""
    try:
        path = Path(path)
        if path.stat().st_size > 1024 * 1024:
            return None
        mode = json.loads(path.read_text(encoding='utf-8-sig'))['tools']['exec']['mode']
        return mode == 'full' if isinstance(mode, str) else None
    except (OSError, ValueError, UnicodeError, KeyError, TypeError):
        return None


def collect_agent_browser_hidden(runner=subprocess.run, config_path=PC_NODE_CONFIG):
    """Lane E 22 Nov 2026 (Josh: OpenClaw's browser runs in the background, no pop-ups).
    True when every Chrome running on OpenClaw's agent 'openclaw' profile is headless; False when one shows a
    window; None when unknown. The 'visible' profile is allowed (it opens only on request)."""
    script = ("$ErrorActionPreference='Stop'; $p=Get-CimInstance Win32_Process -Filter \"Name='chrome.exe'\" | Where-Object { $_.CommandLine -match "
              "'openclaw-windows-browser.browser.openclaw.user-data' -and $_.CommandLine -notmatch '--type=' }; "
              "@{count=@($p).Count; visible=@($p | Where-Object { $_.CommandLine -notmatch '--headless' }).Count} | ConvertTo-Json -Compress")
    try:
        result = runner(['C:/Windows/System32/WindowsPowerShell/v1.0/powershell.exe', '-NoProfile', '-NonInteractive', '-Command', script],
                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=60, encoding='utf-8',
                        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if result.returncode != 0:
            return None
        data = json.loads(result.stdout)
        cfg = json.loads(Path(config_path).read_text(encoding='utf-8-sig')).get('browser', {})
        default_hidden = cfg.get('headless') is True and cfg.get('profiles', {}).get('openclaw', {}).get('headless', True) is True
        return bool(default_hidden and int(data.get('visible', 0)) == 0)
    except Exception:
        return None


def collect_checks(relay_fn=collect_gateway_connection,
                   phone_fn=collect_phone_health,
                   node_fn=collect_browser_node_health):
    checks = {
        'gateway_connection': bool(relay_fn()),
        'phone_gateway': bool(phone_fn()),
    }
    browser_ok, exec_ok = node_fn()
    checks['browser_node'] = bool(browser_ok)
    checks['local_execution'] = bool(exec_ok)
    return {
        'ok': all(checks.values()),
        'checks': checks,
        'observations': {'native_dispatch_checked': False},
        'browser_action': 'not_exercised',
        'cloud_originated_request': 'not_exercised',
        'pc_originated_gateway_round_trip': ('exercised_via_node_invoke' if exec_ok else 'unverified'),
        'scope': ('Local relay (/healthz), private tailnet route (phone_health --status), '
                  'Windows Browser (JOSH) registration and fixed system.run probe; '
                  'Store Tray dispatch is outside this probe; no repair actions.'),
    }


def main():
    result = collect_checks()
    print(json.dumps(result, separators=(',', ':')))
    return 0 if result['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
