// Stage 1 lane F (standing yes): D:/Backups and D:/Ward Flow are protected deletion targets, with D:/secrets.
//   node --test test-lane-f-protected-targets.mjs
// Synthetic envelopes only; no command is executed.
import assert from 'node:assert/strict';
import test from 'node:test';
import { protectDecision } from './protect-ward-flow.mjs';

const decide = command => (protectDecision(JSON.stringify({ tool_name: 'Bash', tool_input: { command }, cwd: 'C:/Temp' })) ? 'deny' : 'allow');

test('deleting D:/Backups, D:/Ward Flow or D:/secrets is blocked', () => {
  for (const c of ['rm -rf D:/Backups/old', 'rm -rf "D:/Ward Flow"', 'rm -rf /d/Backups', 'rm -rf D:/secrets', 'rm -rf D:/Archive/x',
    'Remove-Item -Recurse -Force C:/Users/joshs/Backups/old'])
    assert.equal(decide(c), 'deny', c);
});
test('listing them and look-alike names stay allowed', () => {
  for (const c of ['ls D:/Backups', 'cat "D:/Ward Flow/readme.txt"', 'rm -rf D:/Backups2-old', 'rm -rf D:/Temp/claude/x'])
    assert.equal(decide(c), 'allow', c);
});
test('reading/copying into Backups alongside temp-path cleanup stays allowed while real Backups deletes stay blocked', () => {
  const psBackupAndTempCleanup = [
    "$backup = 'C:/Users/joshs/Backups/claude-work/test-stage'",
    "$tmp = Join-Path ([IO.Path]::GetTempPath()) 'stage.tmp'",
    "[IO.File]::Copy('C:/Temp/src.txt', (Join-Path $backup 'src.txt'), $true)",
    'Remove-Item -LiteralPath $tmp -Force',
  ].join('\n');
  assert.equal(protectDecision(JSON.stringify({ tool_name: 'PowerShell', tool_input: { command: psBackupAndTempCleanup }, cwd: 'C:/Temp' })), null);

  const psHeredocBackupAndRemoteCleanup = [
    "@'",
    "root = Path('C:/Users/joshs/Backups/claude-work/stage')",
    "with (root / 'deploy.sh').open('xb') as f: pass",
    "script = '''",
    "fs.unlinkSync('/tmp/remote.tmp');",
    "fs.rmdirSync('/tmp/empty');",
    "'''",
    "'@ | python -B -",
  ].join('\n');
  assert.equal(protectDecision(JSON.stringify({ tool_name: 'exec_command', tool_input: { command: psHeredocBackupAndRemoteCleanup }, cwd: 'C:/Temp' })), null);

  const inlineNodeCopyAndTempUnlink = 'node -e "fs.copyFileSync(\'a.txt\', \'C:/Users/joshs/Backups/a.txt\'); fs.unlinkSync(\'C:/Temp/a.tmp\')"';
  assert.equal(decide(inlineNodeCopyAndTempUnlink), 'allow');

  // Real Backups deletions, obfuscations, and variable smuggling stay blocked.
  for (const bad of [
    'node -e "const p=\'C:/Users/joshs/Backups/x\'; fs.rmSync(p)"',
    'node -e "const [p]=[\'C:/Users/joshs/Backups/x\']; require(\'fs\').rmSync(p)"',
    'node -e "process.chdir(\'C:/Users/joshs/Backups\'); require(\'fs\').unlinkSync(\'x.txt\')"',
    'python -c "import os; os.chdir(\'C:/Users/joshs/Backups\'); os.unlink(\'x.txt\')"',
    'python -c "def f(): return \'C:/Users/joshs/Backups/x\'\nimport shutil; shutil.rmtree(f())"',
    "@'\nimport shutil\nshutil.rmtree(\n  'C:/Users/joshs/Backups/x'\n)\n'@ | python -",
    "@'\nimport os\nos.chdir('C:/Users/joshs/Backups')\nos.unlink('x.txt')\n'@ | python -",
    "$b = 'C:/Users/joshs/Backups/x'; Remove-Item -LiteralPath $b -Recurse",
    "$b = Join-Path 'C:/Users/joshs/Backups' 'x'; Remove-Item -LiteralPath $b -Recurse",
    "cat <<'EOF'\nrm -rf C:/Users/joshs/Backups/x\nEOF",
    'rm -rf C:\\Users\\joshs\\Back`ups\\x',
  ]) {
    assert.ok(protectDecision(JSON.stringify({ tool_name: 'PowerShell', tool_input: { command: bad }, cwd: 'C:/Temp' })), bad);
  }
});

// 3 Dec 2026 (PR 166 review): three variable-binding regressions found by independent review stay blocked.
const decideShell = (tool, command) => (protectDecision(JSON.stringify({ tool_name: tool, tool_input: { command }, cwd: 'C:/Temp' })) ? 'deny' : 'allow');
// Josh, 19 Dec 2026 (guard strip): whole-checkout deletes are no longer refused (work is recoverable); protected roots
// joined the same way stay blocked.
test('Join-Path nesting is decided from the child argument, so a joined protected root stays blocked', () => {
  assert.equal(decideShell('PowerShell', "$b = Join-Path 'D:/Backups' 'old'; Remove-Item -Recurse $b"), 'deny');
  assert.equal(decideShell('PowerShell', "$b = [IO.Path]::Combine('D:/secrets', 'x'); Remove-Item -Recurse $b"), 'deny');
  assert.equal(decideShell('PowerShell', "$b = Join-Path 'D:/Worktrees' 'repo'; Remove-Item -Recurse $b"), 'allow');
  assert.equal(decideShell('PowerShell', "$b = [IO.Path]::Combine('D:/Worktrees', 'repo'); Remove-Item -Recurse $b"), 'allow');
  assert.equal(decideShell('PowerShell', "$b = Join-Path 'D:/Worktrees/repo' 'notes.md'; Remove-Item $b"), 'allow');
  assert.equal(decideShell('PowerShell', "$b = Join-Path 'C:/Temp' 'scratch'; Remove-Item -Recurse $b"), 'allow');
});
test('a conditional reassignment keeps the earlier protected binding', () => {
  assert.equal(decideShell('PowerShell', "$b = 'C:/Users/joshs/Backups/x'; if ($false) { $b = 'C:/Temp/x' }; Remove-Item -Recurse $b"), 'deny');
  assert.equal(decideShell('PowerShell', "$b = 'C:/Users/joshs/Backups/x'\nif ($false) {\n  $b = 'C:/Temp/x'\n}\nRemove-Item -Recurse $b"), 'deny');
  assert.equal(decideShell('Bash', "b='C:/Users/joshs/Backups/x'; false && b='C:/Temp/x'; rm -rf \"$b\""), 'deny');
  assert.equal(decideShell('PowerShell', "$b = 'C:/Temp/a'; if ($x) { $b = 'C:/Temp/b' }; Remove-Item -Recurse $b"), 'allow');
});
test('braced ${name} references keep the variable name and stay blocked', () => {
  assert.equal(decideShell('Bash', "b='C:/Users/joshs/Backups/x'; rm -rf ${b}"), 'deny');
  assert.equal(decideShell('Bash', "b='C:/Users/joshs/Backups/x'; rm -rf \"${b}\""), 'deny');
  assert.equal(decideShell('PowerShell', "$b='C:/Users/joshs/Backups/x'; Remove-Item -Recurse ${b}"), 'deny');
  assert.equal(decideShell('Bash', "b='C:/Temp/x'; rm -rf ${b}"), 'allow');
});

// 3 Dec 2026 (PR 166 follow-up): coverage for inlineCodeScriptSafe, the here-string splitter and multiline parentheses.
test('inline node/python scripts: temp deletes pass, anything touching a protected root or hiding the target is blocked', () => {
  const B = 'C:/Users/joshs/Backups/x';
  assert.equal(decideShell('Bash', "node -e \"console.log(1); require('fs').rmSync('C:/Temp/x',{recursive:true})\""), 'allow');
  assert.equal(decideShell('Bash', "python -c \"import shutil; print(1); shutil.rmtree('C:/Temp/x')\""), 'allow');
  assert.equal(decideShell('Bash', `node -e "console.log(1); require('fs').rmSync('${B}',{recursive:true})"`), 'deny');
  assert.equal(decideShell('Bash', `node -e "const d='${B}'; console.log(1); require('fs').rmSync(d,{recursive:true})"`), 'deny');
  assert.equal(decideShell('Bash', `node -e "eval('1'); require('fs').rmSync('${B}',{recursive:true})"`), 'deny');
  assert.equal(decideShell('Bash', `python -c "import shutil; print(1); shutil.rmtree('${B}')"`), 'deny');
  assert.equal(decideShell('Bash', `python -c "import os; print(1); os.chdir('C:/Users/joshs/Backups'); import shutil; shutil.rmtree('x')"`), 'deny');
  assert.equal(decideShell('Bash', `node -e "console.log(1)" ; rm -rf ${B}`), 'deny');
  assert.equal(decideShell('Bash', `node -e "console.log('C:/Users/joshs/Backups'); console.log(2)"`), 'allow');
});
test('PowerShell here-strings do not merge a Backups copy with unrelated temp cleanup, and never hide a real delete', () => {
  const B = 'C:/Users/joshs/Backups/x';
  assert.equal(decideShell('PowerShell', `$s = @'\nline\n'@\nRemove-Item -Recurse ${B}`), 'deny');
  assert.equal(decideShell('PowerShell', `$s = @'\nline\n'@\nCopy-Item C:/Temp/a.txt ${B}/a.txt\nRemove-Item -Force C:/Temp/a.txt`), 'allow');
  assert.equal(decideShell('PowerShell', `$s = @"\n${B}\n"@\nRemove-Item -Force C:/Temp/a.txt`), 'allow');
  assert.equal(decideShell('PowerShell', `@'\nRemove-Item ${B}\n'@ | Set-Content C:/Temp/note.txt`), 'deny');
  assert.equal(decideShell('Bash', `python - <<'PY'\nprint(1)\nPY\nrm -rf C:/Temp/x`), 'allow');
  assert.equal(decideShell('Bash', `python - <<'PY'\nprint(1)\nPY\nrm -rf ${B}`), 'deny');
});
test('a newline inside an open parenthesis keeps one multiline call together (Backups target no longer hidden)', () => {
  assert.equal(decideShell('PowerShell', "Remove-Item -Recurse (\n  Join-Path 'C:/Users/joshs/Backups' 'x'\n)"), 'deny');
  assert.equal(decideShell('PowerShell', "Remove-Item -Recurse (\n  Join-Path 'C:/Temp' 'x'\n)"), 'allow');
  assert.equal(decideShell('PowerShell', "Copy-Item C:/Temp/a.txt (\n  Join-Path 'C:/Users/joshs/Backups' 'a.txt'\n)\nRemove-Item -Force C:/Temp/a.txt"), 'allow');
});

// 3 Dec 2026 (PR 166 second review): here-string bodies stay attached to their statement, and the inline-script
// exemption no longer applies when the target comes from outside the script or from argv/environment/stdin.
test('a PowerShell here-string body stays attached to its statement (LF and CRLF, single and double quoted)', () => {
  const P = 'C:/Users/joshs/Backups/x';
  for (const nl of ['\n', '\r\n']) {
    for (const c of [
      `Remove-Item -Recurse -Path @'${nl}${P}${nl}'@`,
      `Remove-Item -Recurse -Path (@'${nl}${P}${nl}'@).Trim()`,
      `Remove-Item -Recurse -Path @'${nl}${P}${nl}'@.Trim()`,
      `Remove-Item -Recurse -Path @"${nl}${P}${nl}"@`,
      `Remove-Item -Recurse -Path (@"${nl}${P}${nl}"@).Trim()`,
      `$p=@'${nl}${P}${nl}'@; Remove-Item $p`,
      `$p=@'${nl}${P}${nl}'@.Trim(); Remove-Item -Recurse $p`,
      `$p=@"${nl}${P}${nl}"@${nl}Remove-Item -Recurse $p`,
      `$p = (@'${nl}${P}${nl}'@).Trim()${nl}Remove-Item -Recurse -Force $p`,
    ]) assert.equal(decideShell('PowerShell', c), 'deny', JSON.stringify(c));
    // Unrelated cleanup after the closing terminator is still its own statement.
    assert.equal(decideShell('PowerShell', `$s = @'${nl}${P}${nl}'@${nl}Remove-Item -Force C:/Temp/a.txt`), 'allow', `unrelated cleanup ${JSON.stringify(nl)}`);
    assert.equal(decideShell('PowerShell', `Copy-Item C:/Temp/a.txt ${P}/a.txt${nl}Remove-Item -Force C:/Temp/a.txt`), 'allow');
  }
  assert.equal(decideShell('PowerShell', `Remove-Item -Recurse @'\n${'C:/Users/joshs/Backups/x'}\n`), 'deny', 'unterminated here-string fails closed');
});
test('inline scripts: a protected root outside the script is still blocked, including single-file deletes that main already blocked', () => {
  const P = 'C:/Users/joshs/Backups/x';
  assert.equal(decideShell('Bash', `python -c "import shutil,sys; shutil.rmtree(sys.argv[1])" ${P}`), 'deny');
  assert.equal(decideShell('Bash', `python3 -c "import shutil,sys; shutil.rmtree(sys.argv[1])" ${P}`), 'deny');
  assert.equal(decideShell('Bash', `node -e "require('fs').rmSync(process.argv[1],{recursive:true})" ${P}`), 'deny');
  assert.equal(decideShell('Bash', `python -c "import os,sys; print(1); os.unlink(sys.argv[1])" ${P}`), 'deny');
  assert.equal(decideShell('Bash', `node -e "console.log(1); require('fs').unlinkSync(process.argv[1])" ${P}`), 'deny');
  // Unchanged from main: a delete plus a protected name anywhere in the inline script stays blocked.
  assert.equal(decideShell('Bash', `node -e "console.log('C:/Users/joshs/Backups'); require('fs').rmSync('C:/Temp/x',{recursive:true})"`), 'deny');
  assert.equal(decideShell('Bash', `python -c "import shutil; print('C:/Users/joshs/Backups'); shutil.rmtree('C:/Temp/x')"`), 'deny');
  assert.equal(decideShell('Bash', `python -c "import os; print('C:/Users/joshs/Backups'); os.unlink('C:/Temp/a.txt')"`), 'deny');
});
test('inline argv/env/stdin backstop: recursive or whole-directory deletes are denied; single-file deletes of a non-protected path pass', () => {
  for (const c of [
    `python -c "import shutil,os; print(1); shutil.rmtree(os.environ['T'])"`,
    `python -c "import shutil,sys; print(1); shutil.rmtree(sys.argv[1])"`,
    `python -c "import shutil,sys; print(1); shutil.rmtree(sys.stdin.read().strip())"`,
    `python -c "import os,sys; print(1); os.removedirs(sys.argv[1])"`,
    `node -e "console.log(1); require('fs').rmSync(process.env.T,{recursive:true})"`,
    `node -e "console.log(1); require('fs').rmSync(process.argv[1],{recursive:true})"`,
    `node -e "console.log(1); require('fs').rmSync(require('fs').readFileSync(0,'utf8').trim(),{recursive:true})"`,
    `node -e "console.log(1); require('fs').promises.rmdir(process.env.T,{recursive:true})"`,
    `node -e "console.log(1); require('rimraf').sync(process.env.T)"`,
  ]) assert.equal(decideShell('Bash', c), 'deny', c);
  for (const c of [
    `python -c "import os,sys; print(1); os.unlink(sys.argv[1])"`,
    `python -c "import os,sys; print(1); os.remove(sys.argv[1])"`,
    `python -c "import os; print(1); os.unlink(os.environ['T'])"`,
    `python -c "import os,sys; print(1); os.unlink(sys.stdin.read().strip())"`,
    `python -c "from pathlib import Path; import sys; print(1); Path(sys.argv[1]).unlink()"`,
    `node -e "console.log(1); require('fs').unlinkSync(process.argv[1])"`,
    `node -e "console.log(1); require('fs').unlinkSync(process.env.T)"`,
    `node -e "console.log(1); require('fs').unlinkSync(require('fs').readFileSync(0,'utf8').trim())"`,
  ]) assert.equal(decideShell('Bash', c), 'allow', c);
});
test('a protected path piped into an inline delete script is denied; a non-protected path is not', () => {
  const P = 'C:/Users/joshs/Backups/x';
  const T = 'C:/Temp/a.txt';
  const pipes = [
    [`echo ${P} | node -e "console.log(1); require('fs').rmSync(require('fs').readFileSync(0,'utf8').trim())"`, 'deny'],
    [`echo ${T} | node -e "console.log(1); require('fs').rmSync(require('fs').readFileSync(0,'utf8').trim())"`, 'allow'],
    [`echo ${P} | python -c "import os,sys; print(1); os.unlink(sys.stdin.read().strip())"`, 'deny'],
    [`echo ${T} | python -c "import os,sys; print(1); os.unlink(sys.stdin.read().strip())"`, 'allow'],
    [`echo ${P} | python -c "import os; print(1); os.unlink(input())"`, 'deny'],
    [`echo ${T} | python -c "import os; print(1); os.unlink(input())"`, 'allow'],
    [`echo ${P} | python -c "import shutil,sys; print(1); shutil.rmtree(sys.stdin.read().strip())"`, 'deny'],
    [`echo ${T} | python -c "import shutil,sys; print(1); shutil.rmtree(sys.stdin.read().strip())"`, 'deny'],
  ];
  for (const [c, want] of pipes) assert.equal(decideShell('Bash', c), want, c);
});
// 3 Dec 2026: os.remove / os.removedirs (and the other single-file deletes) use the same deny as rm
// and Remove-Item when the target is a protected root, however the path arrives.
test('single-file and os.removedirs deletes of a protected root are denied, same as rm, however the path arrives', () => {
  const F = 'C:/Users/joshs/Backups/x.txt';
  const D = 'C:/Users/joshs/Backups/x';
  const denyBash = [
    `python -c "import os; print(1); os.remove('${F}')"`,
    `python -c "import os,sys; print(1); os.remove(sys.argv[1])" ${F}`,
    `T=${F} python -c "import os; print(1); os.remove(os.environ['T'])"`,
    `export T=${F}; python -c "import os; print(1); os.remove(os.environ['T'])"`,
    `echo ${F} | python -c "import os,sys; print(1); os.remove(sys.stdin.read().strip())"`,
    `python -c "import os; print(1); os.unlink('${F}')"`,
    `python -c "import os,sys; print(1); os.unlink(sys.argv[1])" ${F}`,
    `T=${F} python -c "import os; print(1); os.unlink(os.environ['T'])"`,
    `echo ${F} | python -c "import os,sys; print(1); os.unlink(sys.stdin.read().strip())"`,
    `echo ${F} | python -c "import os; print(1); os.unlink(input())"`,
    `python -c "import os; print(1); os.removedirs('${D}')"`,
    `python -c "import os,sys; print(1); os.removedirs(sys.argv[1])" ${D}`,
    `T=${D} python -c "import os; print(1); os.removedirs(os.environ['T'])"`,
    `python -c "from pathlib import Path; print(1); Path('${F}').unlink()"`,
    `python -c "from pathlib import Path; import sys; print(1); Path(sys.argv[1]).unlink()" ${F}`,
    `T=${F} python -c "from pathlib import Path; import os; print(1); Path(os.environ['T']).unlink()"`,
    `node -e "console.log(1); require('fs').unlinkSync('${F}')"`,
    `node -e "console.log(1); require('fs').unlinkSync(process.argv[1])" ${F}`,
    `T=${F} node -e "console.log(1); require('fs').unlinkSync(process.env.T)"`,
    `echo ${F} | node -e "console.log(1); require('fs').unlinkSync(require('fs').readFileSync(0,'utf8').trim())"`,
    `node -e "console.log(1); require('fs').unlink('${F}',()=>{})"`,
    `rm ${F}`,
  ];
  for (const c of denyBash) assert.equal(decideShell('Bash', c), 'deny', c);
  for (const c of [
    `Remove-Item ${F}`,
    `$env:T='${F}'; Remove-Item $env:T`,
    `$env:T='${F}'; python -c "import os; print(1); os.remove(os.environ['T'])"`,
  ]) assert.equal(decideShell('PowerShell', c), 'deny', c);
});
test('single-file deletes outside a protected root stay allowed, including through argv, env and stdin', () => {
  const T = 'C:/Temp/a.txt';
  const allowBash = [
    `python -c "import os; print(1); os.remove('${T}')"`,
    `python -c "import os,sys; print(1); os.remove(sys.argv[1])" ${T}`,
    `T=${T} python -c "import os; print(1); os.remove(os.environ['T'])"`,
    `export T=${T}; python -c "import os; print(1); os.remove(os.environ['T'])"`,
    `echo ${T} | python -c "import os,sys; print(1); os.remove(sys.stdin.read().strip())"`,
    `python -c "import os,sys; print(1); os.unlink(sys.argv[1])" ${T}`,
    `T=${T} python -c "import os; print(1); os.unlink(os.environ['T'])"`,
    `echo ${T} | python -c "import os; print(1); os.unlink(input())"`,
    `python -c "from pathlib import Path; import sys; print(1); Path(sys.argv[1]).unlink()" ${T}`,
    `node -e "console.log(1); require('fs').unlinkSync(process.argv[1])" ${T}`,
    `T=${T} node -e "console.log(1); require('fs').unlinkSync(process.env.T)"`,
    `echo ${T} | node -e "console.log(1); require('fs').unlinkSync(require('fs').readFileSync(0,'utf8').trim())"`,
    `rm ${T}`,
  ];
  for (const c of allowBash) assert.equal(decideShell('Bash', c), 'allow', c);
  for (const c of [
    `Remove-Item ${T}`,
    `$env:T='${T}'; Remove-Item $env:T`,
    `$env:T='${T}'; python -c "import os; print(1); os.remove(os.environ['T'])"`,
  ]) assert.equal(decideShell('PowerShell', c), 'allow', c);
});
