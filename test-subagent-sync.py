"""Offline fixture checks for Codex-only subagent policy sync. No live files touched."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parent
BASH = Path('C:/Program Files/Git/bin/bash.exe')
fixture = Path(tempfile.mkdtemp(prefix='codex-subagent-sync-'))
source = fixture / 'rules'
home = fixture / 'home'
source.mkdir()
shutil.copyfile(ROOT / 'sync.sh', source / 'sync.sh')
(source / 'codex-subagent-rule.md').write_text('CANONICAL POLICY\n', encoding='utf-8')
(source / 'core.md').write_text('SHARED CORE\n', encoding='utf-8')
(source / 'working-rules.md').write_text('SHARED REFERENCE\n', encoding='utf-8')
target = home / '.codex/AGENTS.md'
target.parent.mkdir(parents=True)
begin = '<!-- BEGIN:codex-subagent-allocation (fixture) -->\n'
end = '<!-- END:codex-subagent-allocation -->\n'
original = 'PRESERVE BEFORE\n' + begin + 'OLD POLICY\n' + end + 'PRESERVE AFTER\n'
target.write_text(original, encoding='utf-8')
others = []
for rel, marker in [('.claude/CLAUDE.md', 'josh-rules-core'),
                    ('.gemini/config/GEMINI.md', 'josh-rules-core'),
                    ('.gemini/config/skills/collaboration-policy/SKILL.md', 'josh-rules-reference')]:
    path = home / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f'<!-- BEGIN:{marker} (fixture) -->\nKEEP OTHER TOOL\n<!-- END:{marker} -->\n', encoding='utf-8')
    others.append((path, path.read_bytes()))
env = dict(os.environ, HOME=home.as_posix())

def run(*args):
    return subprocess.run([str(BASH), (source / 'sync.sh').as_posix(), *args],
                          env=env, capture_output=True, text=True, timeout=45)

r = run('--codex-subagents', '--check')
assert r.returncode == 1 and 'DIFFERS' in r.stdout, r.stdout + r.stderr
assert target.read_text(encoding='utf-8') == original, 'check changed the target'
assert all(p.read_bytes() == b for p, b in others), 'other tool changed'
print('PASS: drift check is read-only and scoped')
r = run('--codex-subagents')
assert r.returncode == 0 and 'updated' in r.stdout, r.stdout + r.stderr
updated = target.read_text(encoding='utf-8')
assert updated.startswith('PRESERVE BEFORE\n') and updated.endswith('PRESERVE AFTER\n')
assert '\nCANONICAL POLICY\n' in updated and 'OLD POLICY' not in updated
assert all(p.read_bytes() == b for p, b in others), 'other tool changed'
print('PASS: sync changes only the dedicated block')
before = target.read_bytes()
assert run('--codex-subagents').returncode == 0
assert run('--check', '--codex-subagents').returncode == 0
assert target.read_bytes() == before
print('PASS: idempotence and either option order')
for bad in ['NO MARKERS\n', begin + begin + end, end + begin]:
    target.write_text(bad, encoding='utf-8')
    before = target.read_bytes()
    assert run('--codex-subagents').returncode != 0, 'invalid markers accepted'
    assert target.read_bytes() == before, 'invalid target mutated'
print('PASS: missing, duplicate and reversed markers fail without mutation')
target.write_text(original, encoding='utf-8')
(source / 'codex-subagent-rule.md').rename(source / 'saved-rule.md')
assert run('--codex-subagents').returncode != 0, 'missing source accepted'
assert target.read_text(encoding='utf-8') == original, 'missing source erased target policy'
for blank in ['', '\n', ' \t\r\n']:
    (source / 'codex-subagent-rule.md').write_text(blank, encoding='utf-8')
    assert run('--codex-subagents').returncode != 0, 'empty/whitespace source accepted'
    assert target.read_text(encoding='utf-8') == original, 'blank source erased target policy'
print('PASS: missing, empty and whitespace-only source fail without mutation')
assert run('--unknown').returncode == 2
assert all(p.read_bytes() == b for p, b in others)
print('PASS: unknown options rejected; other tool files preserved')
print(f'Fixtures retained at {fixture}')
