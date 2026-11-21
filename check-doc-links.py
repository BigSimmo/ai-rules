#!/usr/bin/env python3
"""Check that documented paths and commands still exist (plan v8 stage 6.3).

Offline and read-only. For each document it finds:
  * absolute paths (C:\\..., D:/..., ~/...)
  * relative markdown links and backticked repo paths
  * script operands of documented commands (`python x.py`, `node x.mjs`, `bash x.sh`, `pwsh x.ps1`)
  * lines that tell an agent to save working files under OneDrive (--onedrive)
and reports the ones that do not exist. Placeholders (<task>, *, %VAR%, $VAR, {x}, ...) are skipped.

Usage:
  python check-doc-links.py [--list FILE] [--base DIR] [--onedrive] [--json] [--allow FILE] PATH...
Exit 0 = nothing dead, 1 = at least one dead reference, 2 = usage error.
"""
import argparse, json, os, re, sys
from pathlib import Path

ABS_WIN = re.compile(r'(?<![A-Za-z0-9])([A-Za-z]:[\\/][^\s`\'"<>|*?()\[\]{},;]+)')
TILDE = re.compile(r'(?<![A-Za-z0-9])(~[\\/][^\s`\'"<>|*?()\[\]{},;]+)')
MD_LINK = re.compile(r'\]\(([^)\s#]+)(?:#[^)]*)?\)')
CMD = re.compile(r'`\s*(?:&\s*)?(?:python3?|py|node|bash|sh|pwsh|powershell(?:\.exe)?)(?:\s+-\w+)*\s+(?:-File\s+)?[\'"]?([^\s`\'"]+\.(?:py|mjs|js|ps1|sh|cmd))')
REPO_PATH = re.compile(r'`([A-Za-z0-9_.\-]+(?:/[A-Za-z0-9_.\-]+)+\.[A-Za-z0-9]{1,5})`')
PLACEHOLDER = re.compile(r'[<>*%$]|\{|\}|\.\.\.|YYYY|\bNNN\b|<task>', re.I)
HISTORY = re.compile(r'\b(was|were|formerly|previously|retired|no longer|deleted|removed)\b', re.I)
ONEDRIVE_SAVE = re.compile(r'onedrive', re.I)
SAVE_WORD = re.compile(r'\b(save|saves|write|writes|store|stores|put|output|outputs|place|drop|working files?|scratch|log|logs)\b', re.I)
NEGATION = re.compile(r"\b(not|never|don't|do not|out of|avoid|stop|instead of|rather than|keep[^.]* out|no )\b", re.I)

TRAIL = '.,;:!?)]}\'"`'


def clean(p):
    p = p.rstrip(TRAIL)
    return p


def is_placeholder(p):
    return bool(PLACEHOLDER.search(p))


HOME_DOTDIRS = ('.claude/', '.codex/', '.gemini/', '.grok/', '.copilot/', '.config/', '.agents/')


def exists(p, base):
    if p.replace('\\', '/').startswith(HOME_DOTDIRS) and (Path.home() / p).exists():
        return True
    p = os.path.expandvars(os.path.expanduser(p.replace('/', os.sep)))
    q = Path(p)
    if not q.is_absolute():
        if base is None:
            return False
        q = Path(base) / p
    return q.exists()


def scan(doc, base, onedrive, repo_root):
    findings = []
    try:
        text = Path(doc).read_text(encoding='utf-8', errors='replace')
    except OSError as e:
        return [(0, 'unreadable', str(doc), str(e))]
    docdir = Path(doc).parent
    for n, line in enumerate(text.splitlines(), 1):
        hist = bool(HISTORY.search(line))
        refs = []
        for rx in (ABS_WIN, TILDE):
            for m in rx.finditer(line):
                if line[m.end():m.end() + 1] in ('<', '*', '%', '$', '{', '['):
                    continue  # path continues with a placeholder
                p = clean(m.group(1))
                if not exists(p, base):
                    # a path containing spaces (C:/Program Files/Git): try extending over the next words
                    tail = line[m.end():]
                    for k in range(1, 4):
                        w = tail.split(' ')[1:k + 1] if tail.startswith(' ') else []
                        if len(w) == k and exists(p + ' ' + ' '.join(clean(x) for x in w), base):
                            p = p + ' ' + ' '.join(clean(x) for x in w)
                            break
                refs.append(('path', p))
        for m in MD_LINK.finditer(line):
            t = m.group(1)
            if not re.match(r'^[a-z][a-z0-9+.\-]*:', t, re.I) and not t.startswith('#'):
                refs.append(('link', t))
        for m in CMD.finditer(line):
            refs.append(('command', clean(m.group(1))))
        for m in REPO_PATH.finditer(line):
            refs.append(('repo-path', m.group(1)))
        for kind, ref in refs:
            if is_placeholder(ref) or hist:
                continue
            if kind in ('link', 'command', 'repo-path') and not re.match(r'^([A-Za-z]:|~)', ref):
                ok = exists(ref, docdir) or exists(ref, repo_root) or exists(ref, base)
            else:
                ok = exists(ref, base)
            if not ok:
                findings.append((n, 'dead-' + kind, ref, line.strip()[:140]))
        if onedrive and ONEDRIVE_SAVE.search(line) and SAVE_WORD.search(line) and not NEGATION.search(line):
            findings.append((n, 'onedrive-save', '', line.strip()[:140]))
    return findings


def collect(paths):
    docs = []
    for p in paths:
        q = Path(p)
        if q.is_dir():
            docs += sorted(x for x in q.rglob('*') if x.is_file() and x.suffix.lower() in ('.md', '.txt') and '.git' not in x.parts and 'node_modules' not in x.parts)
        elif q.exists():
            docs.append(q)
        else:
            docs.append(q)  # reported as unreadable
    return docs


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('paths', nargs='*')
    ap.add_argument('--list', help='file with one document or folder per line')
    ap.add_argument('--base', default=None, help='optional extra folder for relative references (default: none, so results do not depend on the current folder)')
    ap.add_argument('--onedrive', action='store_true', help='also flag instructions that save working files under OneDrive')
    ap.add_argument('--json', action='store_true')
    ap.add_argument('--allow', help='file of accepted references, one per line: `ref` (any document) or `document-name::ref` (that document only); # starts a comment')
    a = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(errors='replace')
    except Exception:
        pass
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
    allow = set()
    if a.allow:
        try:
            allow = {l.strip() for l in Path(a.allow).read_text(encoding='utf-8').splitlines() if l.strip() and not l.lstrip().startswith('#')}
        except OSError as e:
            print(f'cannot read --allow file: {e}', file=sys.stderr)
            return 2
    results = []
    for d in collect(paths):
        repo_root = d.parent
        while repo_root != repo_root.parent and not (repo_root / '.git').exists():
            repo_root = repo_root.parent
        for n, kind, ref, ctx in scan(d, a.base, a.onedrive, repo_root):
            if ref in allow or f'{d.name}::{ref}' in allow:
                continue
            results.append({'doc': str(d), 'line': n, 'kind': kind, 'ref': ref, 'context': ctx})
    if a.json:
        print(json.dumps(results, indent=2))
    else:
        for r in results:
            print(f"{r['doc']}:{r['line']}: {r['kind']}: {r['ref'] or r['context']}")
        print(f"{len(results)} problem(s)")
    return 1 if results else 0


if __name__ == '__main__':
    sys.exit(main())
