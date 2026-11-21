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
HISTORY = re.compile(r'\b(was|were|formerly|previously|old|retired|history|archived?|legacy|no longer|deleted|removed|until)\b', re.I)
ONEDRIVE_SAVE = re.compile(r'onedrive', re.I)
SAVE_WORD = re.compile(r'\b(save|saves|write|writes|store|stores|put|output|outputs|place|drop|working files?|scratch|log|logs)\b', re.I)
NEGATION = re.compile(r"\b(not|never|don't|do not|out of|avoid|stop|instead of|rather than|keep[^.]* out|no )\b", re.I)

TRAIL = '.,;:!?)]}\'"`'


def clean(p):
    p = p.rstrip(TRAIL)
    return p


def is_placeholder(p):
    return bool(PLACEHOLDER.search(p))


def exists(p, base):
    p = os.path.expandvars(os.path.expanduser(p.replace('/', os.sep)))
    q = Path(p)
    if not q.is_absolute():
        q = Path(base) / p
    return q.exists()


def scan(doc, base, onedrive, repo_root):
    findings = []
    try:
        text = Path(doc).read_text(encoding='utf-8', errors='replace')
    except OSError as e:
        return [(0, 'unreadable', str(doc), str(e))]
    docdir = Path(doc).parent
    in_fence = False
    for n, line in enumerate(text.splitlines(), 1):
        if line.strip().startswith('```'):
            in_fence = not in_fence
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
                ok = exists(ref, docdir) or exists(ref, repo_root) or exists(ref, base) or exists(ref, Path.home())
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
            docs += sorted(x for x in q.rglob('*') if x.suffix.lower() in ('.md', '.txt') and '.git' not in x.parts and 'node_modules' not in x.parts)
        elif q.exists():
            docs.append(q)
        else:
            docs.append(q)  # reported as unreadable
    return docs


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('paths', nargs='*')
    ap.add_argument('--list', help='file with one document or folder per line')
    ap.add_argument('--base', default='.', help='folder for relative references that match nowhere else')
    ap.add_argument('--onedrive', action='store_true', help='also flag instructions that save working files under OneDrive')
    ap.add_argument('--json', action='store_true')
    ap.add_argument('--allow', help='file of references (one per line) that are known and accepted')
    a = ap.parse_args(argv)
    paths = list(a.paths)
    if a.list:
        paths += [l.strip() for l in Path(a.list).read_text(encoding='utf-8').splitlines() if l.strip() and not l.startswith('#')]
    if not paths:
        ap.print_usage(sys.stderr)
        return 2
    allow = set()
    if a.allow:
        allow = {l.strip() for l in Path(a.allow).read_text(encoding='utf-8').splitlines() if l.strip()}
    results = []
    for d in collect(paths):
        repo_root = d.parent
        while repo_root != repo_root.parent and not (repo_root / '.git').exists():
            repo_root = repo_root.parent
        for n, kind, ref, ctx in scan(d, a.base, a.onedrive, repo_root):
            if ref in allow:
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
