"""Offline fixture checks for Codex-only subagent policy sync. No live files touched."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parent
tracked_fixtures = subprocess.run(
    ['git', '-C', str(ROOT), 'ls-files', '--', 'implementation/sync-fixtures'],
    check=True, capture_output=True,
)
assert not tracked_fixtures.stdout, 'generated sync fixtures must stay out of the Git index'
WINDOWS_BASH = Path('C:/Program Files/Git/bin/bash.exe')
BASH = str(WINDOWS_BASH) if WINDOWS_BASH.is_file() else shutil.which('bash')
if BASH is None:
    raise RuntimeError('bash is required for the sync fixture')
temporary = tempfile.TemporaryDirectory(prefix='codex-subagent-sync-')
fixture = Path(temporary.name)
source = fixture / 'rules'
home = fixture / 'home'
source.mkdir()
for name in ('sync.sh', 'sync_source.py', 'sync_delivery.py', 'sync-contract.json', 'rules-watch.py',
             'tools/instruction-review/managed_sections.py'):
    (source / name).parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ROOT / name, source / name)
# The fixture's remote is a local folder, so its copy of the script expects that instead of GitHub.
script = (source / 'sync_source.py').read_text(encoding='utf-8')
assert script.count("\nORIGIN = r'") == 1
(source / 'sync_source.py').write_text(script.replace("\nORIGIN = r'", "\nORIGIN = r'.+|"), encoding='utf-8')
(source / 'codex-subagent-rule.md').write_text('OLD POLICY\n', encoding='utf-8')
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
env = dict(os.environ, HOME=home.as_posix(), GIT_ALLOW_PROTOCOL='file',
           RULES_DELIVERED_HASHES=(fixture / 'delivered-hashes.json').as_posix(),
           GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull)

def git(*args):
    return subprocess.run(['git', '-C', str(source), '-c', 'user.name=Fixture',
                           '-c', 'user.email=fixture@example.invalid', *args],
                          env=env, check=True, capture_output=True, text=True)

def publish_fixture():
    git('add', '-A', '--', 'codex-subagent-rule.md')
    git('commit', '-qm', 'Publish fixture source')

# A local file remote exposes the fixture's published branch without network access.
git('init', '-q', '-b', 'main')
git('remote', 'add', 'origin', source.as_posix())
# Only a known release snapshot qualifies for automatic replacement.
git('commit', '--allow-empty', '-qm', 'Initial fixture')
git('checkout', '-qb', 'old-policy')
publish_fixture()
git('checkout', '-q', 'main')
git('merge', '--no-ff', '-qm', 'Release previous policy', 'old-policy')
(source / 'codex-subagent-rule.md').write_text('CANONICAL POLICY\n', encoding='utf-8')
publish_fixture()

def run(*args):
    return subprocess.run([BASH, (source / 'sync.sh').as_posix(), *args],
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

# An isolated rules worktree must be able to generate its private outputs without
# installing its snapshot over another task's live client instructions.
from sync_delivery import DERIVED_COPIES, DERIVED_RULES
sections = {key: f'NEW {key.upper()}' for key in DERIVED_RULES}
sections.update({'core': 'NEW CORE', 'detail': 'NEW DETAIL', 'curated': 'NEW MEMORY'})
(source / 'global-rules.md').write_text('\n'.join(
    f'<!-- BEGIN:global-rules-{key} -->\n{body}\n<!-- END:global-rules-{key} -->'
    for key, body in sections.items()) + '\n<!-- BEGIN:global-rules-cursor -->\nNever use Cursor cloud agents.\n<!-- END:global-rules-cursor -->\n', encoding='utf-8')
for fname in (*DERIVED_RULES.values(), *DERIVED_COPIES.keys()):
    p = source / fname
    if not p.exists():
        p.write_text('OLD\n', encoding='utf-8')
(source / 'curated-supermemory-saving.md').write_text('OLD MEMORY\n', encoding='utf-8')
public = source / 'public/shared-working-rules.md'
public.parent.mkdir()
public.write_text('PRESERVE PUBLIC\n', encoding='utf-8')
private = [source / name for name in ('core.md', 'working-rules.md',
    'curated-supermemory-saving.md', 'cursor-user-rules.txt')]
before_private = [p.read_bytes() for p in private]
installed = [(p, p.read_bytes()) for p in home.rglob('*') if p.is_file()]
r = run('--local', '--check')
assert r.returncode == 1 and 'DIFFERS' in r.stdout, r.stdout + r.stderr
assert [p.read_bytes() for p in private] == before_private, 'local check wrote private outputs'
assert all(p.read_bytes() == b for p, b in installed), 'local check changed installed files'
r = run('--local')
assert r.returncode == 0, r.stdout + r.stderr
assert [p.read_text(encoding='utf-8') for p in private] == [
    'NEW CORE\n', 'NEW DETAIL\n', 'NEW MEMORY\n',
    'NEW CORE\n\nNever use Cursor cloud agents.\n']
assert public.read_text(encoding='utf-8') == 'PRESERVE PUBLIC\n', 'local scope changed public output'
assert all(p.read_bytes() == b for p, b in installed), 'local generation changed installed files'
assert run('--check', '--local').returncode == 0
print('PASS: local generation and read-only check preserve installed clients and public output')
for args in [('--local', '--public'), ('--repos', '--local'),
             ('--local', '--codex-subagents'), ('--local', '--unknown')]:
    assert run(*args).returncode == 2, f'incompatible local scope accepted: {args}'
assert all(p.read_bytes() == b for p, b in installed), 'invalid scope changed installed files'
print('PASS: local scope rejects conflicting scopes before installation')

for bad in ['NO MARKERS\n', begin + begin + end, end + begin]:
    target.write_text(bad, encoding='utf-8')
    before = target.read_bytes()
    assert run('--codex-subagents').returncode != 0, 'invalid markers accepted'
    assert target.read_bytes() == before, 'invalid target mutated'
print('PASS: missing, duplicate and reversed markers fail without mutation')
target.write_text(original, encoding='utf-8')
(source / 'codex-subagent-rule.md').rename(source / 'saved-rule.md')
publish_fixture()
assert run('--codex-subagents').returncode != 0, 'missing source accepted'
assert target.read_text(encoding='utf-8') == original, 'missing source erased target policy'
for blank in ['', '\n', ' \t\r\n']:
    (source / 'codex-subagent-rule.md').write_text(blank, encoding='utf-8')
    publish_fixture()
    assert run('--codex-subagents').returncode != 0, 'empty/whitespace source accepted'
    assert target.read_text(encoding='utf-8') == original, 'blank source erased target policy'
print('PASS: missing, empty and whitespace-only source fail without mutation')
assert run('--unknown').returncode == 2
assert all(p.read_bytes() == b for p, b in others)
print('PASS: unknown options rejected; other tool files preserved')
temporary.cleanup()
