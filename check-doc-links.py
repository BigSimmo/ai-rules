#!/usr/bin/env python3
"""Check that documented paths and commands still exist (plan v8 stage 6.3).

Offline and read-only. For each document it finds:
  * absolute paths (C:\\..., D:/..., ~/...)
  * relative markdown links and backticked repo paths
  * script operands of documented commands (`python x.py`, `node x.mjs`, `bash x.sh`, `pwsh x.ps1`)
  * lines that tell an agent to save working files under OneDrive (--onedrive)
and reports the ones that do not exist. Placeholders (<task>, *, %VAR%, $VAR, {x}, ...) are skipped.

Also:
  --status          warn (does not fail) on hand-written lines that claim live state without a pointer to a live command
  --checkout-links check only Markdown links resolved relative to the document inside this checkout
  --stale FILE      warn (does not fail) on phrases a decision has replaced; FILE lines are `phrase => what replaced it`; lines with history words (was, formerly, retired, removed...) are skipped, so this is a guard, not a full audit
  --map FROM=TO     override path prefixes in scan targets and references, e.g. C:/Users/joshs=/home/hermes/josh
  --skills ROOT...  check skill folders: SKILL.md present, front matter, name equals folder, same name with different bytes across roots; warns (does not fail) on a skill folder that ships its own install, deploy or setup script (the delivery step in the rules repository is the one route)

Usage:
  python check-doc-links.py [--list FILE] [--base DIR] [--onedrive] [--status] [--map FROM=TO] [--json] [--allow FILE] PATH...
  python check-doc-links.py --skills ROOT [ROOT...]
Exit 0 = nothing dead, 1 = at least one dead reference, 2 = usage error.
"""
import argparse, hashlib, json, os, re, sys
from pathlib import Path
from urllib.parse import unquote

ABS_PATH = re.compile(
    r"""(?P<delimiter>[`'"])(?P<literal>(?:[A-Za-z]:|~)[\\/](?:(?!(?P=delimiter))[^\r\n])*)(?P=delimiter)|"""
    r'(?<![A-Za-z0-9])(?P<bare>(?:[A-Za-z]:|~)[\\/][^\s`\'"<>|*?()\[\]{},;]+)'
)
WIN_SCRIPT_END = re.compile(r'\.(?:exe|com|cmd|bat|ps1|py|mjs|js|sh)(?=\s|[;&|]|$)', re.I)
WIN_PATH_CONTINUATION = re.compile(r'''(?!\s*-)\s+[^:;&|'"\r\n]*[\\/][^:;&|'"\r\n]*''')
MD_LINK = re.compile(r'\]\(([^)\s#]+)(?:#[^)]*)?\)')
CMD = re.compile(r'`\s*(?:&\s*)?(?:python3?|py|node|bash|sh|pwsh|powershell(?:\.exe)?)(?:\s+-\w+)*\s+(?:-File\s+)?[\'"]?([^\s`\'"]+\.(?:py|mjs|js|ps1|sh|cmd))')
REPO_PATH = re.compile(r'`([A-Za-z0-9_.\-]+(?:/[A-Za-z0-9_.\-]+)+\.[A-Za-z0-9]{1,5})`')
PLACEHOLDER = re.compile(r'[<>*%$]|\{|\}|\.\.\.|YYYY|\bNNN\b|<task>', re.I)
HISTORY = re.compile(r'\b(was|were|formerly|previously|retired|no longer|deleted|removed)\b', re.I)
ONEDRIVE_SAVE = re.compile(r'onedrive', re.I)
SAVE_WORD = re.compile(r'\b(save|saves|write|writes|store|stores|put|output|outputs|place|drop|working files?|scratch|log|logs)\b', re.I)
NEGATION = re.compile(r"\b(not|never|don't|do not|out of|avoid|stop|instead of|rather than|keep[^.]* out|no )\b", re.I)
READ_ONLY_ONEDRIVE = re.compile(r'\b(?:read[- ]?only|read from|reading from|reads from|check|inspect|search|audit|backup|mirror)\b', re.I)
WRITE_VERB = re.compile(r'\b(save|saves|write|writes|store|stores|put|output|outputs|place|drop)\b', re.I)

STATUS_CLAIM = re.compile(r'\b(currently|as at|is running|is live|is enabled|is down|now (?:runs|uses))\b', re.I)
CONDITIONAL_IS_DOWN = re.compile(r'(?:^|[\s,.;:!?(\["\'])(?:if|when|whenever|unless)\s+[^.,;:!?()\[\]]{1,60}$', re.I)
LIVE_POINTER = re.compile(r'status\.ps1|--status|status command|live status', re.I)


def has_status_claim(line):
    for m in STATUS_CLAIM.finditer(line):
        if m.group(1).lower() == 'is down' and CONDITIONAL_IS_DOWN.search(line[:m.start()]):
            continue
        return True
    return False

TRAIL = '.,;:!?)]}\'"`'


def clean(p):
    p = p.rstrip(TRAIL)
    return p


def is_placeholder(p):
    return bool(PLACEHOLDER.search(p))


MAPS = []  # (normalised prefix, replacement) pairs from --map
RULES_CHECKOUT = str(Path(__file__).absolute().parent)
PSYCHSIFT_ROOT = 'D:/Repos/Database'  # Physical repo; the PsychSift junction fails under Windows SSH.

HOME_DOTDIRS = ('.claude/', '.codex/', '.gemini/', '.grok/', '.copilot/', '.config/', '.agents/', 'AppData/', 'appdata/')


def apply_maps(p):
    norm = p.replace('\\', '/')
    for frm, to in (
        *MAPS,
        ('C:/Users/joshs/ai-rules', RULES_CHECKOUT),
        ('D:/Repos/PsychSift', PSYCHSIFT_ROOT),
    ):
        f = frm.rstrip('/')
        if norm.lower().startswith(f.lower()) and (len(norm) == len(f) or norm[len(f)] == '/'):
            return to + norm[len(f):]
    return p


def _check_path_state(q, *, file_only=False):
    check = Path.is_file if file_only else Path.exists
    try:
        return 'exists' if check(q) else 'missing'
    except PermissionError:
        return 'unreadable'
    except OSError:
        return 'missing'


def path_state(p, base, *, file_only=False):
    p = apply_maps(p)
    norm = p.replace('\\', '/')
    if os.sep == '/':
        p = norm
    if any(norm.lower().startswith(d.lower()) for d in HOME_DOTDIRS):
        home_state = _check_path_state(Path.home() / norm, file_only=file_only)
        if home_state != 'missing':
            return home_state
    p = os.path.expandvars(os.path.expanduser(p.replace('/', os.sep)))
    q = Path(p)
    if not q.is_absolute():
        if base is None:
            return 'missing'
        q = Path(base) / p
    return _check_path_state(q, file_only=file_only)


def exists(p, base, *, file_only=False):
    return path_state(p, base, file_only=file_only) == 'exists'


def load_stale(path):
    out = []
    for line in Path(path).read_text(encoding='utf-8').splitlines():
        if not line.strip() or line.lstrip().startswith('#') or '=>' not in line:
            continue
        phrase, _, why = line.partition('=>')
        if not phrase.strip():
            continue  # an empty phrase would match every line
        out.append((phrase.strip().lower(), why.strip()))
    return out


def windows_command_end(path, base):
    end = None
    for candidate in WIN_SCRIPT_END.finditer(path):
        if end is not None:
            if exists(path[:end], base, file_only=True):
                break
            # An extension followed by another path component can belong to a
            # directory. A flag, quote, drive prefix or shell separator ends it.
            if not WIN_PATH_CONTINUATION.fullmatch(path[end:candidate.start()]):
                break
        end = candidate.end()
    if end is not None and WIN_PATH_CONTINUATION.fullmatch(path[end:]) and not exists(path[:end], base, file_only=True):
        return None  # The remaining component is part of a path literal.
    return end


def absolute_paths(line, base):
    for m in ABS_PATH.finditer(line):
        path = m.group('literal')
        if path is not None:
            # A backticked command can begin with an absolute script path.
            end = windows_command_end(path, base) if m.group('delimiter') == '`' else None
            if end is not None and end < len(path) and path_state(path, base) == 'missing':
                yield path[:end]
                yield from absolute_paths(path[end:], base)
            else:
                yield path
            continue
        if line[m.end():m.end() + 1] in ('<', '*', '%', '$', '{', '['):
            continue  # path continues with a placeholder
        p = clean(m.group('bare'))
        if path_state(p, base) == 'missing':
            # For an unquoted path, try extending over the next few words.
            tail = line[m.end():]
            for k in range(1, 4):
                w = tail.split(' ')[1:k + 1] if tail.startswith(' ') else []
                if len(w) == k and path_state(p + ' ' + ' '.join(clean(x) for x in w), base) != 'missing':
                    p = p + ' ' + ' '.join(clean(x) for x in w)
                    break
        yield p


def scan(doc, base, onedrive, repo_root, status=False, stale=(), checkout_links=False):
    findings = []
    p = Path(doc)
    try:
        p.is_file()
        text = p.read_text(encoding='utf-8', errors='replace')
    except PermissionError as e:
        return [(0, 'warn-unreadable-path', str(doc), str(e))]
    except OSError as e:
        return [(0, 'unreadable', str(doc), str(e))]
    docdir = Path(doc).parent
    has_pointer = bool(LIVE_POINTER.search(text))
    for n, line in enumerate(text.splitlines(), 1):
        hist = bool(HISTORY.search(line))
        refs = [] if checkout_links else [('path', path) for path in absolute_paths(line, base)]
        for m in MD_LINK.finditer(line):
            t = m.group(1)
            if not re.match(r'^[a-z][a-z0-9+.\-]*:', t, re.I) and not t.startswith('#'):
                refs.append(('link', t))
        if not checkout_links:
            for m in CMD.finditer(line):
                refs.append(('command', clean(m.group(1))))
            for m in REPO_PATH.finditer(line):
                refs.append(('repo-path', m.group(1)))
        for kind, ref in refs:
            if checkout_links:
                path = unquote(ref)
                if is_placeholder(path):
                    continue
                if path.startswith('/') or re.match(r'^~[\\/]', path):
                    findings.append((n, 'warn-outside-checkout', ref, ''))
                    continue
                try:
                    target = (docdir / path).resolve()
                except PermissionError:
                    findings.append((n, 'warn-unreadable-path', ref, ''))
                    continue
                if not target.is_relative_to(repo_root):
                    findings.append((n, 'warn-outside-checkout', ref, ''))
                else:
                    state = _check_path_state(target)
                    if state == 'unreadable':
                        findings.append((n, 'warn-unreadable-path', ref, ''))
                    elif state == 'missing':
                        findings.append((n, 'dead-link', ref, ''))
                continue
            if is_placeholder(ref) or hist:
                continue
            if kind == 'link':
                # A relative link resolves from the referring file; a home link (~/...) from the home folder.
                state = path_state(unquote(ref), base) if re.match(r'^~[\\/]', ref) else _check_path_state(docdir / unquote(ref))
            elif kind in ('command', 'repo-path') and not re.match(r'^([A-Za-z]:|~)', ref):
                states = (path_state(ref, docdir), path_state(ref, repo_root), path_state(ref, base))
                state = 'exists' if 'exists' in states else ('unreadable' if 'unreadable' in states else 'missing')
            else:
                state = path_state(ref, base)
            if state == 'unreadable':
                findings.append((n, 'warn-unreadable-path', ref, line.strip()[:140]))
            elif state == 'missing':
                findings.append((n, 'dead-' + kind, ref, line.strip()[:140]))
        # The save word must share a sentence with OneDrive; one long rule line can cover several stores.
        saves_to_onedrive = onedrive and any(ONEDRIVE_SAVE.search(s) and SAVE_WORD.search(s) for s in re.split(r'(?<=[.;!?])\s+', line))
        if saves_to_onedrive and not NEGATION.search(line) and not (READ_ONLY_ONEDRIVE.search(line) and not WRITE_VERB.search(line)):
            findings.append((n, 'onedrive-save', '', line.strip()[:140]))
        low = line.lower()
        for phrase, why in stale:
            if phrase in low and not HISTORY.search(line):
                findings.append((n, 'warn-stale-wording', phrase, why))
        if status and not has_pointer and has_status_claim(line):
            findings.append((n, 'warn-status-claim', '', line.strip()[:140]))
    return findings


FM = re.compile(r'\A\ufeff?---\r?\n(.*?)\r?\n---', re.S)


def skill_front(text):
    m = FM.match(text)
    if not m:
        return None
    out = {}
    for line in m.group(1).splitlines():
        k, sep, v = line.partition(':')
        if sep and not line.startswith((' ', '\t')):
            out[k.strip()] = v.strip().strip('"\'')
    return out


INSTALLER = re.compile(r'^(install|deploy|setup)[\w.\-]*\.(ps1|sh|bat|cmd|py|mjs|js)$', re.I)


def scan_skills(roots):
    """Returns (where, kind, detail). Skips Claude's session-synced copies and non-skill sub-folders."""
    problems, seen, real_seen = [], {}, set()
    for root in roots:
        r = Path(root)
        try:
            r_is_dir = r.is_dir()
        except PermissionError as e:
            problems.append((str(r), 'warn-unreadable-path', str(e)))
            continue
        if not r_is_dir:
            problems.append((str(r), 'missing-root', ''))
            continue
        files = []
        for sdp, _sdn, sfn in os.walk(r, onerror=lambda err, _r=r: problems.append((str(getattr(err, 'filename', None) or _r), 'warn-unreadable-path', str(err))) if isinstance(err, PermissionError) else None):
            if 'SKILL.md' in sfn:
                f = Path(sdp) / 'SKILL.md'
                if 'synced' not in f.relative_to(r).parts:
                    files.append(f)
        files.sort()
        dirs = {f.parent for f in files}
        try:
            root_entries = list(r.iterdir())
        except PermissionError as e:
            problems.append((str(r), 'warn-unreadable-path', str(e)))
            continue
        for d in sorted(x for x in root_entries if _check_path_state(x) == 'exists' and not x.name.startswith(('.', '_')) and x.name != 'synced'):
            try:
                if not d.is_dir():
                    continue
            except PermissionError as e:
                problems.append((str(d), 'warn-unreadable-path', str(e)))
                continue
            skill_state = _check_path_state(d / 'SKILL.md')
            if skill_state == 'unreadable':
                problems.append((str(d / 'SKILL.md'), 'warn-unreadable-path', 'access denied'))
            elif skill_state == 'missing' and not any(s.is_relative_to(d) for s in dirs):
                problems.append((str(d), 'no-skill-md', 'folder has no SKILL.md'))
        for f in files:
            if any(part.startswith('.') or part in ('references', 'merged') for part in f.relative_to(r).parts[:-1]):
                continue
            try:
                rp = os.path.realpath(f)
            except OSError:
                rp = str(f)
            if rp in real_seen:
                continue  # same file reached through a junction or symlink: one skill, two names
            real_seen.add(rp)
            try:
                raw = f.read_bytes()
            except PermissionError as e:
                problems.append((str(f), 'warn-unreadable-path', str(e)))
                continue
            except OSError as e:
                problems.append((str(f), 'unreadable', str(e)))
                continue
            fm = skill_front(raw.decode('utf-8', errors='replace'))
            name = f.parent.name
            if fm is None:
                problems.append((str(f), 'no-front-matter', name))
            else:
                if not fm.get('name'):
                    problems.append((str(f), 'no-name', name))
                elif fm['name'] != name:
                    problems.append((str(f), 'name-differs-from-folder', name))
                if not fm.get('description'):
                    problems.append((str(f), 'no-description', name))
            for extra in sorted(f.parent.rglob('*')):
                if _check_path_state(extra, file_only=True) == 'exists' and INSTALLER.match(extra.name) and 'merged' not in extra.relative_to(f.parent).parts and 'references' not in extra.relative_to(f.parent).parts:
                    problems.append((str(f), 'warn-skill-ships-installer', extra.relative_to(f.parent).as_posix()))
            seen.setdefault(name, []).append((str(f), hashlib.sha1(raw).hexdigest()[:8]))
    for name, items in sorted(seen.items()):
        if len({h for _, h in items}) > 1:
            problems.append((name, 'collision-different-bytes', '; '.join(f'{p} [{h}]' for p, h in items)))
    return problems


def collect(paths, unreadable=None):
    docs, real = [], set()
    for p in paths:
        q = Path(p)
        try:
            is_dir = q.is_dir()
        except OSError:
            is_dir = False
        if is_dir:
            found = []

            def _on_walk_error(err, _q=q):
                if unreadable is not None and isinstance(err, PermissionError):
                    bad = str(getattr(err, 'filename', None) or _q)
                    unreadable.append((bad, str(err)))

            for dp, dn, fn in os.walk(q, onerror=_on_walk_error):
                dn[:] = [d for d in dn if d not in ('.git', 'node_modules')]
                dpath = Path(dp)
                for name in fn:
                    x = dpath / name
                    if (
                        x.suffix.lower() in ('.md', '.txt')
                        and '.git' not in x.parts
                        and 'node_modules' not in x.parts
                        and _check_path_state(x, file_only=True) in ('exists', 'unreadable')
                    ):
                        found.append(x)
            docs += sorted(found)
        else:
            docs.append(q)  # missing/unreadable targets are reported by scan()
    out = []
    for d in docs:
        try:
            rp = os.path.realpath(d)
        except OSError:
            rp = str(d)
        if rp in real:
            continue  # junction or symlink alias of a document already listed
        real.add(rp)
        out.append(d)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            'For commands and code paths in nested skill documentation, scan one skill\n'
            'at a time and pass its directory as --base.\n\n'
            '  python check-doc-links.py --base path/to/skill path/to/skill\n\n'
            'Check delivered Markdown links from the installed layout.'
        ),
    )
    ap.add_argument('paths', nargs='*')
    ap.add_argument('--list', help='file with one document or folder per line')
    ap.add_argument('--base', default=None, help='optional extra folder for relative references (default: none, so results do not depend on the current folder)')
    ap.add_argument('--onedrive', action='store_true', help='also flag instructions that save working files under OneDrive')
    ap.add_argument('--json', action='store_true')
    ap.add_argument('--status', action='store_true', help='warn on live-state claims with no pointer to a live command (warnings do not fail the run)')
    ap.add_argument('--checkout-links', action='store_true', help='check relative Markdown links within this checkout only')
    ap.add_argument('--map', action='append', default=[], metavar='FROM=TO', help='map a path prefix to another location (repeatable)')
    ap.add_argument('--stale', metavar='FILE', help='warn on wording a later decision has replaced (lines: phrase => replacement)')
    ap.add_argument('--skills', action='store_true', help='treat PATHs as skills roots and check the skill folders')
    ap.add_argument('--allow', help='file of accepted references, one per line: `ref` (any document) or `document-name::ref` (that document only); # starts a comment')
    a = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(errors='replace')
    except Exception:
        pass
    MAPS.clear()
    for m in a.map:
        frm, sep, to = m.partition('=')
        if not sep or not frm:
            print(f'bad --map value: {m}', file=sys.stderr)
            return 2
        MAPS.append((frm.replace('\\', '/'), to))
    paths = list(a.paths)
    if a.list:
        try:
            paths += [l.strip() for l in Path(a.list).read_text(encoding='utf-8').splitlines() if l.strip() and not l.startswith('#')]
        except OSError as e:
            print(f'cannot read --list file: {e}', file=sys.stderr)
            return 2
    if not paths:
        ap.print_usage(sys.stderr)
        return 2
    paths = [apply_maps(p) for p in paths]
    unreadable_targets = []
    if a.checkout_links:
        checkout = Path(RULES_CHECKOUT).resolve()
        checkout_paths = []
        for p in paths:
            target = Path(p)
            if os.name != 'nt' and re.match(r'^[A-Za-z]:[\\/]', p):
                print(f'warn-outside-checkout: skipped scan target {p}', file=sys.stderr)
                continue
            try:
                resolved = target.expanduser().resolve()
            except PermissionError as e:
                unreadable_targets.append((str(target), str(e)))
                continue
            if not resolved.is_relative_to(checkout):
                print(f'warn-outside-checkout: skipped scan target {p}', file=sys.stderr)
            else:
                checkout_paths.append(str(resolved))
        if not checkout_paths and not unreadable_targets:
            print('no checkout scan targets', file=sys.stderr)
            return 2
        paths = checkout_paths
    allow = set()
    if a.allow:
        try:
            allow = {l.strip() for l in Path(a.allow).read_text(encoding='utf-8').splitlines() if l.strip() and not l.lstrip().startswith('#')}
        except OSError as e:
            print(f'cannot read --allow file: {e}', file=sys.stderr)
            return 2
    if a.skills:
        res = [{'doc': w, 'line': 0, 'kind': k, 'ref': d, 'context': ''} for w, k, d in scan_skills(paths)
               if f'skill::{Path(w).parent.name if Path(w).name == "SKILL.md" else Path(w).name}::{k}' not in allow]
        if a.json:
            print(json.dumps(res, indent=2))
        else:
            for r in res:
                print(f"{r['kind']}: {r['doc']} {r['ref']}".rstrip())
            fails = [r for r in res if not r['kind'].startswith('warn-')]
            print(f"{len(fails)} problem(s)" + (f", {len(res) - len(fails)} warning(s)" if len(fails) != len(res) else ''))
        return 1 if any(not r['kind'].startswith('warn-') for r in res) else 0
    stale = []
    if a.stale:
        try:
            stale = load_stale(a.stale)
        except OSError as e:
            print(f'cannot read --stale file: {e}', file=sys.stderr)
            return 2
    results = []
    walk_unreadable = []
    for bad, ctx in unreadable_targets:
        if bad in allow or f'{Path(bad).name}::{bad}' in allow:
            continue
        results.append({'doc': bad, 'line': 0, 'kind': 'warn-unreadable-path', 'ref': bad, 'context': ctx})
    for d in collect(paths, unreadable=walk_unreadable):
        if a.checkout_links:
            try:
                resolved_d = d.resolve()
            except PermissionError as e:
                if str(d) not in allow and f'{d.name}::{d}' not in allow:
                    results.append({'doc': str(d), 'line': 0, 'kind': 'warn-unreadable-path', 'ref': str(d), 'context': str(e)})
                continue
            if not resolved_d.is_relative_to(checkout):
                print(f'warn-outside-checkout: skipped scan target {d}', file=sys.stderr)
                continue
        repo_root = checkout if a.checkout_links else d.parent
        while not a.checkout_links and repo_root != repo_root.parent and _check_path_state(repo_root / '.git') != 'exists':
            repo_root = repo_root.parent
        for n, kind, ref, ctx in scan(d, a.base, a.onedrive, repo_root, a.status, stale, a.checkout_links):
            if ref in allow or f'{d.name}::{ref}' in allow:
                continue
            results.append({'doc': str(d), 'line': n, 'kind': kind, 'ref': ref, 'context': ctx})
    for bad, ctx in walk_unreadable:
        if bad in allow or f'{Path(bad).name}::{bad}' in allow:
            continue
        results.append({'doc': bad, 'line': 0, 'kind': 'warn-unreadable-path', 'ref': bad, 'context': ctx})
    if a.json:
        print(json.dumps(results, indent=2))
    else:
        for r in results:
            print(f"{r['doc']}:{r['line']}: {r['kind']}: {r['ref'] or r['context']}")
        fails = [r for r in results if not r['kind'].startswith('warn-')]
        print(f"{len(fails)} problem(s)" + (f", {len(results) - len(fails)} warning(s)" if len(fails) != len(results) else ''))
    return 1 if any(not r['kind'].startswith('warn-') for r in results) else 0


if __name__ == '__main__':
    sys.exit(main())
