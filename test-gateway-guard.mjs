// Lane B, 22 Nov 2026: the Hermes gateway guard (decision 25). Run: node test-gateway-guard.mjs
// Also checks the two hook hosts end to end: Claude (run-ward-shell-hook.mjs) and Codex (ward-boundary.mjs).
import { gatewayDecision } from './gateway-guard.mjs';
import { existsSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { readFileSync } from 'node:fs';
import { spawnSync } from 'node:child_process';
let pid = '99999'; try { pid = readFileSync('C:/Users/joshs/AppData/Local/hermes/gateway.pid', 'utf8').match(/\d{2,}/)[0]; } catch {}
const sh = (command, tool = 'Bash') => JSON.stringify({ tool_name: tool, tool_input: { command }, cwd: 'D:/Temp' });
const cases = [
  ['hermes gateway restart', 'stop'],
  ['hermes gateway stop', 'stop'],
  ['hermes.exe gateway restart', 'stop'],
  ["& 'C:\\Users\\joshs\\AppData\\Local\\hermes\\hermes-agent\\venv\\Scripts\\hermes.exe' gateway restart", 'stop'],
  ['cd /c && hermes.cmd gateway stop', 'stop'],
  ['python -m hermes_cli.main gateway restart', 'stop'],
  ['schtasks /End /TN Hermes_Gateway', 'stop'],
  ['Stop-ScheduledTask -TaskName Hermes_Gateway', 'stop'],
  [`Stop-Process -Id ${pid} -Force`, 'stop'],
  [`taskkill /PID ${pid} /F`, 'stop'],
  ['powershell -NoProfile -Command "hermes gateway restart"', 'stop'],
  ["bash -c 'hermes gateway stop'", 'stop'],
  ["Start-Process hermes -ArgumentList 'gateway','restart'", 'stop'],
  // Lane Q review follow-ups (22 Nov): options before the subcommand, and kills by name.
  ['hermes --profile default gateway restart', 'stop'],
  ['hermes -p x gateway stop', 'stop'],
  ['Stop-Process -Name hermes -Force', 'stop'],
  ['taskkill /IM hermes.exe /F', 'stop'],
  ['Get-Process hermes | Stop-Process', 'stop'],
  ['Get-Process hermes | Select-Object Id', 'pass'],
  ['Stop-Process -Name notepad', 'pass'],
  ['hermes --profile default gateway status', 'pass'],
  ['hermes gateway status', 'pass'],
  ['hermes gateway start', 'pass'],
  ['schtasks /Run /TN Hermes_Gateway', 'pass'],
  ['powershell -NoProfile -File C:\\Users\\joshs\\AppData\\Local\\hermes\\scripts\\Restart-HermesGateway.ps1 -Reason "plugin deps" -Announce', 'pass'],
  ['grep -n "hermes gateway restart" C:/Users/joshs/AppData/Local/hermes/logs/gateway-stdio.log', 'pass'],
  ['echo "do not run hermes gateway stop"', 'pass'],
  ['Select-String -Path x.log -Pattern "schtasks /End /TN Hermes_Gateway"', 'pass'],
  ['Stop-Process -Id 12 -Force', 'pass'],
  ['CLAUDE_ALLOW_GATEWAY_RESTART=1 hermes gateway restart', 'pass'],
  ['ls', 'pass'],
];
let bad = 0;
let total = 0; // shared counter: cases, window checks and host checks
// Josh, 10 Dec 2026: the existing cases run at a fixed Perth noon so the 02:00-04:00 restart window never changes them.
const NOON_PERTH = new Date('2026-12-10T04:00:00Z');
for (const [c, want] of cases) {
  const got = gatewayDecision(sh(c), { now: NOON_PERTH }) ? 'stop' : 'pass';
  total++;
  if (got !== want) bad++;
  console.log(`${got === want ? 'PASS' : 'FAIL'} ${want.padEnd(4)} ${c}`);
}
// Josh, 10 Dec 2026: restart window 02:00-04:00 Australia/Perth (UTC+8), once per window, restart only.
{
  const dir = mkdtempSync(join(tmpdir(), 'gw-window-'));
  process.env.GATEWAY_RESTART_WINDOW_FILE = join(dir, 'state.json');
  const at = iso => ({ now: new Date(iso) });
  const check = (label, got, want) => { total++; if (got !== want) bad++; console.log(`${got === want ? 'PASS' : 'FAIL'} window: ${label} -> ${got} (want ${want})`); };
  const R = 'hermes gateway restart';
  check('outside window (01:59 Perth) refused', gatewayDecision(sh(R), at('2026-12-09T17:59:00Z')) ? 'stop' : 'pass', 'stop');
  check('outside window (04:00 Perth) refused', gatewayDecision(sh(R), at('2026-12-09T20:00:00Z')) ? 'stop' : 'pass', 'stop');
  check('stop inside window still refused', gatewayDecision(sh('hermes gateway stop'), at('2026-12-09T18:30:00Z')) ? 'stop' : 'pass', 'stop');
  check('kill inside window still refused', gatewayDecision(sh('Stop-Process -Name hermes -Force'), at('2026-12-09T18:30:00Z')) ? 'stop' : 'pass', 'stop');
  check('restart inside window (02:30 Perth) allowed', gatewayDecision(sh(R), at('2026-12-09T18:30:00Z')) ? 'stop' : 'pass', 'pass');
  check('same command again (other grammar) still allowed', gatewayDecision(sh(R), at('2026-12-09T18:31:00Z')) ? 'stop' : 'pass', 'pass');
  check('second restart in same window refused', gatewayDecision(sh('hermes --profile default gateway restart'), at('2026-12-09T19:00:00Z')) ? 'stop' : 'pass', 'stop');
  // A single plain restart only: a chained or repeated restart falls back to the refusal and never spends the allowance.
  for (const chained of ['hermes gateway restart; hermes gateway restart', 'hermes gateway restart && hermes gateway restart', 'hermes gateway restart | cat', 'hermes gateway restart\nhermes gateway restart', 'hermes gateway restart; echo done', 'hermes gateway restart `id`', 'hermes gateway restart $(id)']) {
    check(`chained restart refused in a fresh window: ${chained.replace(/\n/g, '\\n')}`, gatewayDecision(sh(chained), at('2026-12-11T18:30:00Z')) ? 'stop' : 'pass', 'stop');
  }
  check('single restart still allowed after refused chains (allowance unspent)', gatewayDecision(sh(R), at('2026-12-11T18:35:00Z')) ? 'stop' : 'pass', 'pass');
  check('next night window allowed again', gatewayDecision(sh(R), at('2026-12-10T18:30:00Z')) ? 'stop' : 'pass', 'pass');
  // Atomic claim: a marker that already exists for the window (another process won the race) means the allowance is spent.
  process.env.GATEWAY_RESTART_WINDOW_FILE = join(dir, 'race.json');
  writeFileSync(join(dir, 'race.json.2026-12-20.used'), '{}');
  check('pre-existing window marker (lost race) refused', gatewayDecision(sh(R), at('2026-12-19T18:30:00Z')) ? 'stop' : 'pass', 'stop');
  check('marker file name carries the window key', existsSync(join(dir, 'state.json.2026-12-12.used')) ? 'yes' : 'no', 'yes');
  writeFileSync(join(dir, 'blocker'), 'x');
  process.env.GATEWAY_RESTART_WINDOW_FILE = join(dir, 'blocker', 'state.json');
  check('unwritable state stays refused', gatewayDecision(sh(R), at('2027-01-10T18:30:00Z')) ? 'stop' : 'pass', 'stop');
  rmSync(dir, { recursive: true, force: true });
}
// Tests never spend the real 02:00-04:00 Perth gateway restart window (see gateway-guard.mjs).
process.env.GATEWAY_RESTART_WINDOW = 'off';
const hosts = [
  ['claude', ['C:/Users/joshs/ai-rules/run-ward-shell-hook.mjs', 'guard', 'claude'], 'deny'],
  ['codex', ['C:/Users/joshs/.codex/hooks/ward-boundary.mjs'], 'deny'],
];
for (const [name, args, want] of hosts) {
  for (const [c, w] of [['hermes gateway restart', want], ['hermes gateway status', 'none']]) {
    const r = spawnSync(process.execPath, args, { input: sh(c), encoding: 'utf8' });
    let got = 'none'; try { got = JSON.parse(r.stdout.trim().split('\n').pop() || '{}').hookSpecificOutput?.permissionDecision ?? 'none'; } catch { got = 'unreadable'; }
    total++;
    if (got !== w) bad++;
    console.log(`${got === w ? 'PASS' : 'FAIL'} ${name} host: ${c} -> ${got} (want ${w})`);
  }
}
console.log(bad ? `${bad} FAILED` : `ALL PASS (${total})`);
process.exit(bad ? 1 : 0);
