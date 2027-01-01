"""Read-only selected-rule hashes, generation, native adapters and import checks.

No shell execution, network, model/provider calls, configuration reads or writes.
Exit 0: equal with explicit loading gaps; 1: drift; 2: blocked/invalid structure.
"""
from pathlib import Path, PureWindowsPath
import datetime
import hashlib
import json
import os
import sys
import subprocess
from repository_rule_targets import REPOSITORIES, collect_targets, declared_repositories
from sync_delivery import DERIVED_COPIES, DERIVED_RULES, compose_core_section, compose_cursor_user_rules, contract, marker as expected_marker

root = Path(__file__).resolve().parent
home = Path('C:/Users/joshs')
LIVE_RULES = Path('C:/Users/joshs/ai-rules')
MIXED_OWNERSHIP_TARGETS = {
    '.claude/CLAUDE.md',
    '.codex/AGENTS.md',
    '.gemini/GEMINI.md',
    '.copilot/copilot-instructions.md',
    '.grok/rules/josh-shared-core.md',
    'AppData/Local/hermes/SOUL.md',
    '.gemini/config/skills/collaboration-policy/SKILL.md',
}

def selected_checkout_path(path, checkout):
    """Read a rules worktree's reviewed bytes, retaining exact external targets."""
    try:
        relative = PureWindowsPath(path).relative_to(PureWindowsPath(LIVE_RULES))
    except ValueError:
        return Path(path)
    if '..' in relative.parts:
        raise ValueError('Rules path escapes the selected checkout')
    return Path(checkout).joinpath(*relative.parts)

sha = lambda data: hashlib.sha256(data).hexdigest()
result = {'checked_utc': datetime.datetime.now(datetime.timezone.utc).isoformat(),
          'source_root': str(root), 'manifest_rules_paths_resolve_to': str(root),
          'read_only': True, 'provider_called': False, 'network_called': False,
          'writes_performed': False, 'shell_executed': False, 'files': [],
          'generation_checks': [], 'managed_blocks': [], 'native_imports': [],
          'pending': []}


def published_read(read, ref='origin/main', fallbacks=None):
    """Read project-repository files at the local `ref` (no network). If the ref lacks the file, read the
    working file but record the path in `fallbacks` so the caller reports it as not published."""
    def inner(path):
        text = str(path).replace(chr(92), '/')
        for repo in REPOSITORIES:
            if text.lower().startswith(repo.lower() + '/'):
                rel = text[len(repo) + 1:]
                out = subprocess.run(['git', '-C', repo, 'show', f'{ref}:{rel}'], capture_output=True, timeout=30)
                if out.returncode == 0:
                    return out.stdout
                if fallbacks is not None:
                    fallbacks.add(str(path))
                break
        return read(path)
    return inner


def normal(data):
    return data.replace(b'\r\n', b'\n').rstrip(b'\n')


def between(data, begin, end, prefix=False):
    lines = data.replace(b'\r\n', b'\n').splitlines(keepends=True)
    starts = [i for i, line in enumerate(lines)
              if (line.startswith(begin) if prefix else line.rstrip(b'\n') == begin)]
    finishes = [i for i, line in enumerate(lines) if line.rstrip(b'\n') == end]
    if len(starts) != 1 or len(finishes) != 1 or starts[0] >= finishes[0]:
        raise ValueError('Missing, repeated or reversed managed markers')
    body = b''.join(lines[starts[0] + 1:finishes[0]])
    if not body.strip():
        raise ValueError('Empty managed section')
    return body, lines[starts[0]].rstrip(b'\n')


def generation_checks(root, master, read):
    checks = []
    generated = {}
    for section, filename in DERIVED_RULES.items():
        wanted, _ = between(master, ('<!-- BEGIN:global-rules-' + section + ' -->').encode(),
                             ('<!-- END:global-rules-' + section + ' -->').encode())
        if section == 'core':
            wanted = compose_core_section(wanted, lambda: generated['hard-lines.md'])
        generated[filename] = wanted
        matches_sec = normal(read(root / filename)) == normal(wanted)
        checks.append({'path': str(root / filename),
            'matches_source_section': matches_sec})
    for dest, src in DERIVED_COPIES.items():
        wanted = generated[src]
        if dest == 'cursor-user-rules.txt':
            wanted = compose_cursor_user_rules(wanted, master)
        matches_copy = normal(read(root / dest)) == normal(wanted)
        checks.append({'path': str(root / dest),
            'matches_source_section': matches_copy})
    for section, filename in [('public', 'public/shared-working-rules.md'),
                              ('cloud', 'public/shared-context-and-memory.md')]:
        wanted, _ = between(master, ('<!-- BEGIN:global-rules-' + section + ' -->').encode(),
                             ('<!-- END:global-rules-' + section + ' -->').encode())
        matches_sec = normal(read(root / filename)) == normal(wanted)
        checks.append({'path': str(root / filename),
            'matches_source_section': matches_sec})
    generator = root / 'generate-public-rules.py'
    if generator.is_file():
        import contextlib
        import importlib.util
        import io

        spec = importlib.util.spec_from_file_location('public_rules', generator)
        pub_mod = importlib.util.module_from_spec(spec)
        with contextlib.redirect_stdout(io.StringIO()):
            spec.loader.exec_module(pub_mod)
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                projection_ok = pub_mod.run(root, check=True) == 0
        except Exception:
            projection_ok = False
        # The generator validates both outputs and shared approvals. Report its
        # outcome separately from each output's source comparison.
        checks.append({'path': str(generator), 'matches_source_section': projection_ok})
    return checks


def repo_only():
    """Checkout-only subset for hosts without the PC (CI, cloud): generated mirrors and recorded source hashes.

    Exit 0 equal; 1 a generated mirror differs from its source section (hard failure); 2 blocked.
    Recorded-hash lag is reported but is a warning, as on the PC (housekeeping, not critical).
    """
    out = {'mode': 'repo-only', 'source_root': str(root), 'read_only': True, 'generation_checks': [], 'warnings': []}
    read = lambda p: Path(p).read_bytes()
    try:
        manifest = json.loads((root / 'adapter-manifest.json').read_text(encoding='utf-8'))
        master = read(root / 'global-rules.md')
        out['generation_checks'] = generation_checks(root, master, read)
        recorded = manifest['source_master']
        for key, name in (('sha256', 'global-rules.md'), ('core_sha256', 'core.md'), ('detail_sha256', 'working-rules.md')):
            if recorded.get(key) != sha(read(root / name)):
                out['warnings'].append(f'recorded {name} hash lags the file: run refresh-manifest.py after review')
        bad = [c['path'] for c in out['generation_checks'] if not c['matches_source_section']]
        out['mirrors_failing'] = [Path(p).name for p in bad]
        out['status'] = 'drift-regenerate-mirrors' if bad else 'mirrors-equal'
        code = 1 if bad else 0
    except (OSError, ValueError, KeyError, UnicodeError) as exc:
        out.update(status='blocked', blocker=type(exc).__name__)
        code = 2
    print(json.dumps(out, indent=2))
    sys.exit(code)


if '--repo-only' in sys.argv[1:]:
    repo_only()


try:
    manifest = json.loads((root / 'adapter-manifest.json').read_text(encoding='utf-8'))
    optional_absent_roots = [Path(entry['path']) for entry in declared_repositories(manifest)
                             if not entry['required'] and not Path(entry['path']).exists()]
    known = [root / n for n in ['global-rules.md', 'hard-lines.md', 'core.md', 'working-rules.md', 'rules-index.md',
        'README.md', 'sync.sh', 'sync_source.py', 'sync_delivery.py', 'sync-contract.json', 'test-sync-delivery.py', 'inspect-rule-context.py', 'archive/rule-crosswalk-2026-10-01.csv',
        'check-root-budget.py', 'codex-archive-trigger.mjs', 'test-codex-archive-trigger.mjs',
        'diagnose-agent-config.py', 'test-diagnose-agent-config.py', 'test-global-setup-boundaries.mjs',
        'test-freshness-paths.py', 'clinical-rag-agent-keys.md', 'core-facts.md',
        'cursor-user-rules.txt', 'check-rules-freshness.py', 'curated-supermemory-saving.md', 'claude-core-import.md',
        'MAINTENANCE.md', 'HOOKS.md', 'codex-subagent-rule.md', 'refresh-manifest.py', 'PUBLIC-PROJECTION.md',
        'codex-subagent-allocation.md', 'protect-ward-flow.mjs',
        'ward-host-hooks.mjs', 'run-ward-shell-hook.mjs', 'ward-provider-read-adapter.mjs',
        'ward_provider_reads.py', 'test_ward_provider_reads.py', 'test-ward-native-shell.mjs',
        'daily-rules-check.ps1', 'test-daily-rules-check.ps1',
        'generate-public-rules.py', 'test-public-rules.py', 'copy-manual-rules.ps1',
        'repository_rule_targets.py', 'test-repository-rule-targets.py', 'test-shared-safeguards.mjs',
        'test-audit-repairs.mjs', 'test-unknown-context.mjs', 'test-explicit-publication.mjs',
        'test-guard-envelopes.mjs', 'test-refresh-manifest.py', 'archive/rules-history-2026-10.md',
        'chat-preferences.md', 'hermes-profile.md', 'AGENT-CONTRACT.md', 'inspect-hooks.mjs', 'inspect-hooks.test.mjs',
        'test-agent-setup-e2e.mjs', 'test-subagent-sync.py', 'test-target-contract.mjs',
        'review-2026-10-01.md', 'token-habits-cheat-sheet.md', 'claude-operating-reference.md',
        'DOCUMENT-DRAFTS.md', 'document-drafts.py', 'test-document-drafts.py',
        'public/shared-working-rules.md', 'public/shared-context-and-memory.md']]
    known += [root / n for n in ['.github/workflows/root-budget.yml', 'ward_provider_reads.py', 'test_ward_provider_reads.py', 'ward-provider-read-adapter.mjs', 'approval_provenance.py', 'test_approval_binding.py', 'test_approval_provenance.py', 'native-memory-hook.py', 'test-native-provider-route.mjs', 'curated-memory/README.md', 'curated-memory/runtime/admission.py', 'curated-memory/runtime/api_backend.py', 'curated-memory/runtime/credential_store.py', 'curated-memory/runtime/guard.py', 'curated-memory/runtime/lifecycle.py', 'curated-memory/runtime/memory_ops.py', 'curated-memory/runtime/secure_setup.py', 'curated-memory/runtime/server.py', 'curated-memory/tests/test_bridge.py', 'curated-memory/tests/test_deadline.py', 'curated-memory/tests/test_recall_scope.py']]
    known += [home / n for n in ['.openclaw/workspace/AGENTS.md', '.claude/CLAUDE.md', '.claude/development-system.md', '.claude/MEMORY.md',
        '.codex/AGENTS.md', '.codex/MEMORY.md',
        '.codex/skills/collaboration-policy/SKILL.md',
        '.codex/skills/finishing-a-development-branch/SKILL.md',
        '.codex/skills/gates/SKILL.md',
        '.codex/skills/gh-fix-ci/SKILL.md',
        '.codex/skills/gh-fix-resolve-comments/SKILL.md',
        '.agents/skills/collaboration-policy/SKILL.md',
        '.agents/skills/finishing-a-development-branch/SKILL.md',
        '.agents/skills/gates/SKILL.md',
        '.agents/skills/gh-fix-ci/SKILL.md',
        '.agents/skills/gh-fix-resolve-comments/SKILL.md',
        '.gemini/GEMINI.md',
        '.copilot/copilot-instructions.md', '.gemini/config/GEMINI.md',
        '.grok/rules/josh-shared-core.md',
        'AppData/Local/hermes/SOUL.md', 'AppData/Local/hermes/AGENTS.md', 'hermes-cloud-mirror/AGENTS.md', 'hermes-cloud-mirror/SOUL.md',
        'AppData/Local/hermes/profiles/questions/SOUL.md',
        'AppData/Local/hermes/profiles/joshmail/SOUL.md',
        '.gemini/config/rules/josh-protection-notes.md',
        '.gemini/config/rules/antigravity-engineering-memory.md',
        '.gemini/config/skills/collaboration-policy/SKILL.md',
        '.codex/project-handoffs/operating-preferences/README.md']]
    known += [Path('D:/Repos/Caring-contacts') / n for n in ['AGENTS.md', 'CLAUDE.md', 'GEMINI.md', 'docs/agents/shared-context-and-memory.md']]
    known += [Path('D:/Repos/Communication') / n for n in ['AGENTS.md', 'CLAUDE.md', 'GEMINI.md', 'docs/agents/shared-context-and-memory.md']]
    # D:/Repos/Database is a legacy PsychSift clone; its entries stay allow-listed only until adapter-manifest.json drops them. Ward Flow's repo is D:/Repos/Ward-Flow below.
    known += [Path('D:/Repos/Database') / n for n in ['AGENTS.md', 'docs/agents/shared-context-and-memory.md']]
    known += [Path('D:/Repos/Ward-Flow') / n for n in ['AGENTS.md', 'docs/agents/shared-context-and-memory.md']]
    known += [Path('D:/Repos/Shared-AI') / n for n in ['README.md', 'AGENTS.md',
        'docs/shared-rules.md', 'docs/repositories.md', 'workflows/rule-maintenance.md',
        'templates/task-brief.md', 'templates/project-config.example.md']]
    allowed = {str(p).replace('\\', '/').lower() for p in known}

    def read(path):
        path = selected_checkout_path(path,root)
        if str(path).replace('\\', '/').lower() not in allowed:
            raise ValueError('Outside selected ordinary instruction/document allowlist')
        if path.stat().st_size > 2_000_000:
            raise ValueError('Selected file exceeds bounded read size')
        return path.read_bytes()

    delivery = contract(root, read(root / 'sync-contract.json'))
    result.update(checked_contract_version=delivery['version'], expected_block_count=delivery['expected_block_count'], checked_block_count=len(delivery['blocks']), exclusions=['native loading and manual GUI adoption'])
    blocks = [(r['target'], r['name'], r['source'], bool(r.get('optional'))) for r in delivery['blocks']]
    for target, name, source, optional in blocks:
        path = home / target
        if optional and not os.path.lexists(path):
            result.setdefault('optional_targets_skipped', []).append({'path': str(path), 'name': name})
            continue
        body, marker = between(read(path), ('<!-- BEGIN:' + name + ' ').encode(),
                                ('<!-- END:' + name + ' -->').encode(), prefix=True)
        expected = expected_marker(name, source)
        result['managed_blocks'].append({'path': str(path), 'name': name,
            'matches_managed_source': normal(body) == normal(read(root / source)),
            'marker_matches': marker == expected})

    mixed_paths = {str(home / t).replace('\\', '/').lower() for t in MIXED_OWNERSHIP_TARGETS}
    for item in manifest['tracked_files']:
        if any(Path(item['path']).is_relative_to(repo) for repo in optional_absent_roots):
            result['files'].append({'path': item['path'], 'skipped': 'declared optional repository absent'})
            continue
        try:
            norm_item = str(Path(item['path'])).replace('\\', '/').lower()
            whole_ok = sha(read(item['path'])) == item['sha256']
            if norm_item in mixed_paths:
                blocks_for_item = [b for b in result['managed_blocks']
                                   if str(Path(b['path'])).replace('\\', '/').lower() == norm_item]
                blocks_ok = bool(blocks_for_item) and all(
                    b['matches_managed_source'] and b['marker_matches'] for b in blocks_for_item
                )
                result['files'].append({
                    'path': item['path'],
                    'matches_recorded_hash': blocks_ok,
                    'whole_file_hash_matches': whole_ok,
                    'verification_mode': 'managed_blocks',
                })
            else:
                result['files'].append({
                    'path': item['path'],
                    'matches_recorded_hash': whole_ok,
                })
        except (OSError, ValueError) as exc:
            result['files'].append({'path': item['path'], 'blocked': type(exc).__name__})

    master = read(root / 'global-rules.md')
    result['generation_checks'].extend(generation_checks(root, master, read))
    pub_core = normal(read(root / 'public/shared-working-rules.md'))
    pub_mem = normal(read(root / 'public/shared-context-and-memory.md'))
    # Compare each project's published copy (its local origin/main ref; no fetch), not the working checkout,
    # which may sit on a feature branch or carry someone's uncommitted edits.
    unpublished = set()
    repository_plans, optional_absent = collect_targets(manifest, pub_core, pub_mem, read=published_read(read, fallbacks=unpublished))
    result['optional_repositories_absent'] = optional_absent
    for item in repository_plans:
        if str(item['path']) in unpublished:
            result['generation_checks'].append({'path': str(item['path']), 'matches_source_section': False,
                'read_from': 'working copy: not found at origin/main (not published)'})
            continue
        result['generation_checks'].append({'path': str(item['path']),
            'matches_source_section': item['matches'], 'read_from': 'origin/main'})
    # These exact native imports are ordinary instruction files, not settings or grants.
    result['native_imports'].append({'client': 'Claude Code',
        'path': str(root / 'claude-core-import.md'), 'target': str(root / 'core.md'),
        'syntax_valid': normal(read(root / 'claude-core-import.md')) == b'@C:/Users/joshs/ai-rules/core.md',
        'target_exists': (root / 'core.md').is_file(), 'native_session_verified': False})
    protection = read(home / '.gemini/config/rules/josh-protection-notes.md').decode('utf-8')
    result['native_imports'].append({'client': 'Antigravity Hub / IDE',
        'path': str(home / '.gemini/config/rules/josh-protection-notes.md'),
        'target': str(home / '.gemini/config/GEMINI.md'),
        'syntax_valid': protection.startswith('---\ntrigger: always_on\n') and
            'C:/Users/joshs/.gemini/config/GEMINI.md' in protection and
            '@[Existing Antigravity protection notes](../GEMINI.md)' not in protection,
        'target_exists': (home / '.gemini/config/GEMINI.md').is_file() and (home / '.gemini/GEMINI.md').is_file(),
        'expanded_bytes': len(protection.encode()),
        'native_session_verified': False,
        'historical_observation': 'MAINTENANCE.md records 2026-10-14 loading; original hash-bound receipt unavailable to this repair; current amendment loading unverified'})
    retired = manifest.get('retired_rule_paths', [])
    retired_allowed = {str(home / '.codex/project-handoffs/operating-preferences' / n).replace('\\', '/').lower()
        for n in ['automatic-execution-policy-20260913.md', 'contextual-judgment-playbook-20260913.md']}
    if not isinstance(retired, list) or any(not isinstance(p, str) or
        p.replace('\\', '/').lower() not in retired_allowed for p in retired):
        raise ValueError('Retirement metadata outside the exact approved local-file allowlist')
    result['retired_paths'] = [{'path': p, 'absent_from_old_path': not Path(p).exists()} for p in retired]
    # Review old-path references only in known active native/global instructions.
    scan_paths = [root / 'global-rules.md', root / 'hard-lines.md', root / 'core.md', root / 'working-rules.md']
    scan_paths += [home / t for t, _, _, opt in blocks if not (opt and not os.path.lexists(home / t))] + [home / '.gemini/config/GEMINI.md', home / '.gemini/config/rules/josh-protection-notes.md']
    bad = []
    for path in set(scan_paths):
        text = read(path).decode('utf-8').replace('\\', '/').lower()
        for old in retired:
            if old.replace('\\', '/').lower() in text:
                bad.append({'file': str(path), 'retired_reference': old})
    result['active_references_to_retired_paths'] = bad
    mirror = manifest['remote_mirror']
    if mirror.get('retired') is True:
        result['recorded_mirror'] = {'library_file_id': mirror['library_file_id'], 'retired': True,
            'retired_utc': mirror.get('retired_utc'), 'recorded_source_hash_matches_local_master': None, 'remote_queried': False}
    else:
        result['recorded_mirror'] = {'library_file_id': mirror['library_file_id'], 'version': mirror['version'],
            'recorded_source_hash_matches_local_master': mirror['source_master_sha256'] == sha(master), 'remote_queried': False}
    result['pending'] = manifest['loading_gaps']
    result['adoption_policy'] = 'Standing authorization covers explicit requested non-security rules and checked stable scoped facts; proposals/material conflicts/access changes still require owner decisions. Checker never adopts or writes.'
    blocked = any('blocked' in r for r in result['files'])
    drift = any(r.get('matches_recorded_hash') is False for r in result['files']) or any(
        not r['matches_source_section'] for r in result['generation_checks']) or any(
        not r['matches_managed_source'] or not r['marker_matches'] for r in result['managed_blocks']) or any(
        not r['syntax_valid'] or not r['target_exists'] for r in result['native_imports']) or any(
        not r['absent_from_old_path'] for r in result['retired_paths']) or bool(bad) or result['recorded_mirror']['recorded_source_hash_matches_local_master'] is False
    code = 2 if blocked else 1 if drift else 0
    result['status'] = ['equal-with-explicit-loading-gaps', 'drift-owner-action-required', 'blocked'][code]
except (OSError, ValueError, KeyError, UnicodeError, subprocess.TimeoutExpired) as exc:
    code = 2
    result.update(status='blocked', blocker=type(exc).__name__)
print(json.dumps(result, indent=2))
sys.exit(code)
