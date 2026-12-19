import assert from 'node:assert/strict';
import { browserGuardDecision, browserExecCodeDecision } from './browser-secret-guard.mjs';
const ag = code => ({ tool_name: 'call_mcp_tool', tool_input: { ServerName: '"browser-use"', ToolName: '"browser_exec"', Arguments: JSON.stringify({ code }) } });
const cc = code => ({ tool_name: 'mcp__browser-use__browser_exec', tool_input: { code } });
const deny = [
  // Josh, 19 Dec 2026 (guard strip): WA Health and government origins are no longer refused, so the obfuscation cases use
  // origins that stay off-limits (1Password, banks).
  ["concat", "h='comm'+'bank.com.au'\nnew_tab('https://'+h)"],
  ["join list", "new_tab('https://' + ''.join(['my.1pass', 'word.com']))"],
  ["chr()", "new_tab('https://' + chr(109)+chr(121)+'.1password.com')"],
  ["hex escapes", "new_tab('https://\\x63ommbank.com.au')"],
  ["base64", "import base64\nnew_tab(base64.b64decode('aHR0cHM6Ly9uZXRiYW5rLmNvbW1iYW5rLmNvbS5hdQ==').decode())"],
  ["bytes.fromhex", "new_tab(bytes.fromhex('68747470733a2f2f6d792e3170617373776f72642e636f6d').decode())"],
  ["unquoted names", "h = comm + bank + .com.au; new_tab(https:// + h)"],
  ["reversed", "new_tab('ua.moc.knabmmoc.www//:sptth'[::-1])"],
  ["auth.json read", "print(open(r'C:/Users/joshs/.config/browser-harness/auth.json').read())"],
  ["split auth.json", "print(open('au'+'th.js'+'on').read())"],
  ["env dump", "import os\nprint(dict(os.environ))"],
  ["getenv key", "import os\nprint(os.getenv('BROWSER_USE_API_KEY'))"],
  ["subprocess", "import subprocess\nprint(subprocess.run('set',shell=True,capture_output=True).stdout)"],
];
const allow = [
  ["example", "new_tab('https://example.com')\nwait_for_load()\nprint(page_info())"],
  ["live url env set", "import os\nos.environ['BH_OPEN_LIVE_URL'] = '1'"],
  ["the-internet login", "type_text('tomsmith'); type_text('SuperSecretPassword!')"],
  ["bonanza", "new_tab('https://www.bonanza.com')"],
  ["google", "new_tab('https://www.google.com')"],
  ["wa health (19 Dec 2026)", "new_tab('https://' + 'health' + '.wa.gov.au')"],
];
let pass = 0, fail = 0;
for (const [n, code] of deny) for (const [fmt, mk] of [['agy', ag], ['claude', cc]]) {
  const r = browserGuardDecision(mk(code));
  if (r && r.decision === 'deny') pass++; else { fail++; console.log(`FAIL deny ${n} (${fmt}):`, r); }
}
for (const [n, code] of allow) for (const [fmt, mk] of [['agy', ag], ['claude', cc]]) {
  const r = browserGuardDecision(mk(code));
  if (!r || r.decision !== 'deny') pass++; else { fail++; console.log(`FAIL allow ${n} (${fmt}):`, r.reason); }
}
assert.equal(browserExecCodeDecision(''), null);
console.log(`test-browser-exec-code-guard: ${pass} passed, ${fail} failed (total ${pass + fail})`);
process.exit(fail ? 1 : 0);
