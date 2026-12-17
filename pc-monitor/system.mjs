/**
 * The Windows layer for pc-monitor. Every PowerShell query selects named fields only: never MainWindowTitle,
 * Path, CommandLine, event Message, the clipboard or screen. Nothing here takes text from a caller except a process
 * ID (a number) and an exe or estate-ctl service name read from pc-monitor's own lists.
 */
import { execFile, spawn } from 'node:child_process';
import net from 'node:net';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

function ps(script, { timeout = 20_000 } = {}) {
  return new Promise((resolve, reject) => {
    execFile('powershell.exe', ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-Command', script], { timeout, windowsHide: true, maxBuffer: 8 * 1024 * 1024 }, (err, stdout) => {
      if (err) return reject(new Error('PowerShell query failed'));
      try { resolve(JSON.parse(stdout || 'null')); } catch { reject(new Error('PowerShell returned unreadable output')); }
    });
  });
}

let lastCpu = os.cpus();
function cpuPercent() {
  const cur = os.cpus();
  let idle = 0, total = 0;
  cur.forEach((c, i) => {
    const p = lastCpu[i] || c;
    const t = Object.values(c.times).reduce((a, b) => a + b, 0) - Object.values(p.times).reduce((a, b) => a + b, 0);
    idle += c.times.idle - p.times.idle;
    total += t;
  });
  lastCpu = cur;
  return total > 0 ? Math.max(0, Math.min(100, 100 * (1 - idle / total))) : NaN;
}

const HEALTH_PS = `
$o = Get-CimInstance Win32_OperatingSystem
$d = @(Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=3' | ForEach-Object { [pscustomobject]@{ id = $_.DeviceID; size = [double]$_.Size; free = [double]$_.FreeSpace } })
$pend = (Test-Path 'HKLM:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Component Based Servicing\\RebootPending') -or (Test-Path 'HKLM:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\WindowsUpdate\\Auto Update\\RebootRequired')
[pscustomobject]@{ boot = $o.LastBootUpTime.ToUniversalTime().ToString('o'); mem_total = [double]$o.TotalVisibleMemorySize * 1024; mem_free = [double]$o.FreePhysicalMemory * 1024; commit_total = [double]$o.TotalVirtualMemorySize * 1024; commit_free = [double]$o.FreeVirtualMemory * 1024; disks = $d; pending_restart = [bool]$pend } | ConvertTo-Json -Compress -Depth 4`;

export function nodeHealth({ statfs = fs.statfsSync, now = Date.now() } = {}) {
  const disks = [];
  for (const letter of 'CDEFGHIJKLMNOPQRSTUVWXYZ') {
    try {
      const s = statfs(`${letter}:\\`);
      const size = Number(s.blocks) * Number(s.bsize);
      if (size > 0) disks.push({ id: `${letter}:`, size, free: Number(s.bavail) * Number(s.bsize) });
    } catch { /* no such drive */ }
  }
  return {
    boot: new Date(now - os.uptime() * 1000).toISOString(),
    mem_total: os.totalmem(), mem_free: os.freemem(),
    commit_total: 0, commit_free: 0, disks, pending_restart: null, source: 'node',
  };
}

function processesPs(sampleCpu) {
  return `
$n = [Environment]::ProcessorCount
$a = @{}
${sampleCpu ? 'foreach ($p in Get-Process) { try { $a[$p.Id] = $p.TotalProcessorTime.TotalSeconds } catch {} }; Start-Sleep -Milliseconds 1000' : ''}
$out = foreach ($p in Get-Process) {
  $st = $null; try { $st = $p.StartTime.ToUniversalTime().ToString('o') } catch {}
  $c1 = $null; $c0 = $null; try { $c1 = $p.TotalProcessorTime.TotalSeconds } catch {}
  if ($a.ContainsKey($p.Id)) { $c0 = $a[$p.Id] }
  $pct = $null; if ($c1 -ne $null -and $c0 -ne $null) { $pct = [math]::Round((($c1 - $c0) / $n) * 100, 1) }
  [pscustomobject]@{ name = $p.ProcessName; pid = $p.Id; memory = [double]$p.WorkingSet64; cpu_pct = $pct; start = $st }
}
@($out) | ConvertTo-Json -Compress`;
}

const OUTLOOK_PS = `
$since = (Get-Date).AddDays(-7)
$ev = @(Get-WinEvent -FilterHashtable @{ LogName = 'Application'; Id = 1000, 1002; StartTime = $since } -ErrorAction SilentlyContinue | Where-Object { $_.Properties.Count -gt 0 -and ([string]$_.Properties[0].Value) -ieq 'OUTLOOK.EXE' } | ForEach-Object { [pscustomobject]@{ id = $_.Id; t = $_.TimeCreated.ToUniversalTime().ToString('o') } })
$p = Get-Process -Name OUTLOOK -ErrorAction SilentlyContinue | Select-Object -First 1
[pscustomobject]@{ running = [bool]$p; responding = $(if ($p) { [bool]$p.Responding } else { $null }); memory = $(if ($p) { [double]$p.WorkingSet64 } else { 0 }); events = $ev } | ConvertTo-Json -Compress -Depth 4`;

const SAFE_EXE_RE = /^[A-Za-z0-9._-]{1,64}\.exe$/;
const SAFE_SERVICE_RE = /^[A-Za-z0-9._-]{1,64}$/;

export function windowsSystem({ env = process.env } = {}) {
  return {
    selfPid: process.pid,
    parentPid: process.ppid,
    cpuPercent,
    // PowerShell can take tens of seconds when the PC is busy; fall back to Node's own readings
    // (no commit charge or pending-restart flag) so pc_health always answers quickly.
    health: () => ps(HEALTH_PS, { timeout: 12_000 }).catch(() => nodeHealth()),
    processes: async ({ sampleCpu = false } = {}) => {
      const r = await ps(processesPs(sampleCpu), { timeout: 30_000 });
      return Array.isArray(r) ? r : r ? [r] : [];
    },
    outlook: () => ps(OUTLOOK_PS, { timeout: 30_000 }),
    serviceState: async name => {
      if (!SAFE_SERVICE_RE.test(name)) return null;
      // Native sc.exe (<50 ms) instead of a PowerShell Get-Service spawn. Returns e.g. 'Running' / 'Stopped', or null.
      return await new Promise(resolve => {
        execFile('sc.exe', ['query', name], { timeout: 5000, windowsHide: true }, (err, stdout) => {
          if (err || !stdout) return resolve(null);
          const m = stdout.match(/STATE\s*:\s*\d+\s+([A-Za-z_]+)/i);
          if (!m) return resolve(null);
          const s = m[1].toLowerCase();
          resolve(s.charAt(0).toUpperCase() + s.slice(1));
        });
      });
    },
    portListening: port => new Promise(resolve => {
      const s = net.connect({ host: '127.0.0.1', port: Number(port) });
      const done = v => { s.destroy(); resolve(v); };
      s.setTimeout(1500, () => done(false));
      s.once('connect', () => done(true));
      s.once('error', () => done(false));
    }),
    healthOk: async url => {
      try { const r = await fetch(url, { signal: AbortSignal.timeout(3000) }); return r.ok; } catch { return false; }
    },
    launch: exe => new Promise((resolve, reject) => {
      if (!SAFE_EXE_RE.test(exe)) return reject(new Error('program entry is not a plain exe name'));
      // Started from the Windows folder, which only admins can write to, so a look-alike exe dropped in pc-monitor's
      // own folder (writable by any program running as Josh) is never picked up by the bare-name search.
      const winDir = process.env.SystemRoot || 'C:\\Windows';
      execFile('powershell.exe', ['-NoProfile', '-NonInteractive', '-Command', `Start-Process -FilePath '${exe}' -WorkingDirectory $env:SystemRoot`], { timeout: 20_000, windowsHide: true, cwd: winDir }, err => (err ? reject(new Error('could not open the program')) : resolve()));
    }),
    // Posts WM_CLOSE to every visible top-level window of that one process (modern apps such as Windows 11 Notepad
    // report no MainWindowHandle, so CloseMainWindow alone does nothing). Window titles are never read.
    closeGracefully: pid => ps(`
$sig = @'
using System; using System.Runtime.InteropServices;
public static class PcMonWin {
  public delegate bool EnumProc(IntPtr h, IntPtr l);
  [DllImport("user32.dll")] public static extern bool EnumWindows(EnumProc f, IntPtr l);
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr h, uint m, IntPtr w, IntPtr l);
  public static int CloseAll(uint target) {
    int n = 0;
    EnumWindows((h, l) => { uint p; GetWindowThreadProcessId(h, out p); if (p == target && IsWindowVisible(h)) { PostMessage(h, 0x0010, IntPtr.Zero, IntPtr.Zero); n++; } return true; }, IntPtr.Zero);
    return n;
  }
}
'@
if (-not ('PcMonWin' -as [type])) { Add-Type -TypeDefinition $sig }
[PcMonWin]::CloseAll(${Number(pid) >>> 0}) | ConvertTo-Json`),
    forceClose: pid => ps(`Stop-Process -Id ${Number(pid)} -Force -ErrorAction SilentlyContinue; 'true'`),
    restartConnector: service => new Promise(resolve => {
      if (!SAFE_SERVICE_RE.test(service)) return resolve({ ok: false, why: 'bad service name' });
      const script = path.join(env.LOCALAPPDATA || path.join(os.homedir(), 'AppData', 'Local'), 'hermes', 'pc-control', 'estate-ctl.py');
      const child = spawn('python', [script, 'restart', service, '--json'], { windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] });
      let out = '';
      child.stdout.on('data', b => { if (out.length < 65536) out += b; });
      const timer = setTimeout(() => child.kill(), 180_000);
      child.on('error', () => { clearTimeout(timer); resolve({ ok: false, why: 'could not start estate-ctl' }); });
      child.on('close', code => {
        clearTimeout(timer);
        let j = null; try { j = JSON.parse(out); } catch {}
        resolve({ ok: code === 0 && (!j || j.ok !== false), why: j?.reason ? String(j.reason).slice(0, 120) : code === 0 ? null : `estate-ctl exit ${code}` });
      });
    }),
  };
}
