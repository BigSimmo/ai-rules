"""Weekly rules batch: Josh approves every rules change (plan Amendment 12, Josh 23 Nov 2026).

Agents never open rules pull requests. Changes to the shared rules arrive as proposals in proposals/ (rules-watch.py
captures agent edits; an agent may also write one by hand in the same format). At most once a week:

  build    collect waiting proposals: drop ones older than 4 weeks (with a note), move wording-only ones to the
           monthly tidy, merge duplicates, number the rest and send Josh ONE Telegram message
           ("approve all", "approve 1,3" or "reject 2"). An unanswered batch rolls into the next week; nothing
           merges without his reply. Only one rules batch pull request may be open at a time.
  collect  read Josh's own reply from his Telegram chat with Hermes local (his user id, his exact words, after
           the batch was sent). Agents never type an approval.
  apply    put the approved items on branch rules-batch/<id>, regenerate, and open ONE pull request whose body
           quotes Josh's words. A second agent reviews; the CI check (rules-approval.yml) refuses rule changes
           without that line. Rejected items are filed under proposals/rejected/.
  status   one line for the alignment check and the digest.

Machine upkeep that changes no rule meaning (regenerated copies, syncs, version stamps, restoring a copy to its
source) never comes here: it runs daily and directly. A same-day safety fix to a hard line or a broken guard still
needs Josh's own yes and goes on a safety-fix/ branch with his words in the PR body.
"""
import argparse, datetime, hashlib, json, os, re, runpy, shutil, sqlite3, subprocess, sys, tempfile
from pathlib import Path
import rules_release as verified

ROOT = Path(__file__).resolve().parent
PROPOSALS = Path(os.environ.get('RULES_BATCH_PROPOSALS', ROOT / 'proposals'))
BATCHES = PROPOSALS / 'batches'
STATE_DB = Path(os.environ.get('HERMES_STATE_DB', 'C:/Users/joshs/AppData/Local/hermes/state.db'))
SEND = Path('C:/Users/joshs/Backups/claude-work/agent-estate/alerts/send-digest.ps1')
NEEDS = Path(os.environ.get('RULES_BATCH_NEEDS', 'C:/Users/joshs/Backups/claude-work/agent-estate/lanes/needs-josh.md'))
EXPIRE_DAYS = 28
NL = chr(10)
AGENTS = [('.claude', 'Claude Code'), ('.codex', 'Codex'), ('.gemini', 'Antigravity'), ('.copilot', 'Copilot'),
          ('.grok', 'Grok'), ('opencode', 'OpenCode'), ('hermes', 'Hermes local'), ('global-rules', 'an agent')]
REPLY = re.compile(r'^\s*(approve|reject)\s+(all|\d+(?:\s*(?:,|and|&)\s*\d+)*)\s*[.!]?\s*$', re.I)
# The only files an approved item may change, by proposal source (everything generated from global-rules.md maps to it).
APPLY_TARGETS = {'core.md': 'global-rules.md', 'working-rules.md': 'global-rules.md', 'curated-supermemory-saving.md': 'global-rules.md',
                 'global-rules.md': 'global-rules.md', 'codex-subagent-rule.md': 'codex-subagent-rule.md',
                 'claude-core-import.md': 'claude-core-import.md'}
PROPOSAL_NAME = r'[A-Za-z0-9][A-Za-z0-9_.-]*\.md'
FINGERPRINT = re.compile(rf'^Proposal-Fingerprint: ([0-9a-f]{{64}}) ({PROPOSAL_NAME})$', re.M)
WEEKLY_PREVIEW = 'weekly-preview.json'


def now():
    return datetime.datetime.now()


def agent_of(target):
    return next((n for k, n in AGENTS if k in target), 'an agent')


def parse(path):
    """A proposal file -> dict(target, block, source, edit_id, detected, removed, added)."""
    text = path.read_text(encoding='utf-8', errors='replace')
    field = lambda name: (re.search(rf'^- {name}: (.+)$', text, re.M) or [None, ''])[1].strip()
    target = (re.search(r'^# Rules proposal from (.+)$', text, re.M) or [None, '?'])[1].strip()
    block = field('Block').split(' (')[0]
    source = (re.search(r'source `([^`]+)`', text) or [None, ''])[1]
    diff = text.split('```diff', 1)[1].split('```', 1)[0] if '```diff' in text else ''
    removed = [l[1:] for l in diff.split(NL) if l.startswith('-') and not l.startswith('---')]
    added = [l[1:] for l in diff.split(NL) if l.startswith('+') and not l.startswith('+++')]
    try:
        detected = datetime.datetime.strptime(field('Detected').split(' (')[0], '%d %b %Y %H:%M')
    except ValueError:
        detected = datetime.datetime.fromtimestamp(path.stat().st_mtime)
    return dict(path=str(path), name=path.name, target=target, block=block, source=source, edit_id=field('Edit id'),
                detected=detected.isoformat(timespec='minutes'), removed=removed, added=added, diff=diff.strip(NL),
                plain=field('Summary'), by=field('Proposed by').split(' (')[0])


def words(lines):
    return sorted(w for l in lines for w in re.findall(r'[a-z0-9]+', l.lower()))


def word_sequence(lines):
    return [w for l in lines for w in re.findall(r'[a-z0-9]+', l.lower())]


def wording_only(p):
    """The same words in the same order: only punctuation, case, spacing or line breaks changed. Reordered words
    can change meaning ("agents may merge; Josh must not"), so they always go to Josh."""
    return bool(p['removed'] or p['added']) and word_sequence(p['removed']) == word_sequence(p['added'])


def summary(p):
    where = f" [{APPLY_TARGETS.get(p['source'], p['source'] or '?')}]"
    if p.get('plain'):
        return f"{p.get('by') or p['agent']}: {p['plain']}{where}"
    verb = 'add' if p['added'] and not p['removed'] else 'remove' if p['removed'] and not p['added'] else 'change'
    line = next((l.strip() for l in (p['added'] or p['removed']) if l.strip()), '(blank lines)')
    line = (line[:87] + '...') if len(line) > 90 else line
    extra = len([l for l in p['added'] + p['removed'] if l.strip()]) - 1
    return f"{p['agent']} wants to {verb}: \"{line}\"" + (f" (+{extra} more lines)" if extra > 0 else '') + where


def waiting():
    return sorted(q for q in PROPOSALS.glob('*.md') if q.name != 'README.md')


def move(path, sub):
    d = PROPOSALS / sub
    d.mkdir(parents=True, exist_ok=True)
    dest = d / Path(path).name
    shutil.move(str(path), str(dest))
    return dest


def current(name='current.json'):
    f = BATCHES / name
    return json.loads(f.read_text(encoding='utf-8')) if f.exists() else None


def save(batch, name='current.json'):
    BATCHES.mkdir(parents=True, exist_ok=True)
    tmp = BATCHES / f'{name}.tmp'
    tmp.write_text(json.dumps(batch, indent=2), encoding='utf-8')
    os.replace(tmp, BATCHES / name)


def open_batch_prs(extra_paths=()):
    """Open pull requests a batch must wait for: another batch, a safety fix, or any change to the files a batch edits.
    None = GitHub could not be asked."""
    try:
        r = subprocess.run(['gh', 'pr', 'list', '--repo', 'BigSimmo/ai-rules', '--state', 'open', '--limit', '200', '--json', 'headRefName,url,files'],
                           capture_output=True, text=True, encoding='utf-8', timeout=60)
        prs = json.loads(r.stdout) if not r.returncode else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    if prs is None:
        return None
    edits = set(APPLY_TARGETS) | set(APPLY_TARGETS.values()) | set(extra_paths)
    return [p['url'] for p in prs if p['headRefName'].startswith(('rules-batch/', 'safety-fix/'))
            or len(p['files']) >= 100 or any(f['path'] in edits for f in p['files'])]


def send(text, dry, *, require_delivery=False):
    f = BATCHES / 'message.txt'
    BATCHES.mkdir(parents=True, exist_ok=True)
    f.write_text(text, encoding='utf-8')
    if dry:
        return text
    if not SEND.exists():
        if require_delivery:
            raise verified.Blocked('the Hermes local Telegram delivery script is unavailable')
        return text
    sent = subprocess.run(['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(SEND),
                           '-File', str(f), '-Raw'], capture_output=True, timeout=120)
    if require_delivery and sent.returncode:
        raise verified.Blocked('the Hermes local Telegram preview could not be sent')
    return text


def needs_line(batch):
    """Keep one line about the waiting batch in needs-josh.md, which the daily decisions message reads."""
    try:
        lines = NEEDS.read_text(encoding='utf-8').split(NL) if NEEDS.exists() else []
        lines = [l for l in lines if '[rules-batch]' not in l]
        if batch and batch.get('status') == 'sent':
            lines.append(f"- [rules-batch] Rules batch {batch['id']}: {len(batch['items'])} change(s) wait for your reply in Telegram "
                         f"(approve all / approve 1,3 / reject 2). Recommendation: approve item 1 (the rule for rules changes).")
        NEEDS.write_text(NL.join(lines).rstrip(NL) + NL, encoding='utf-8')
    except OSError:
        pass


def build(dry=False):
    t = now()
    notes = []
    if not dry and (current() or {}).get('status') == 'sent':
        collect()  # take in any reply first, so a rollover never drops what Josh already said
    if (current() or {}).get('status') == 'answered':
        return 'last batch is fully answered: run rules-batch.py apply (an agent, then a second-agent review) first'
    for q in waiting():
        p = parse(q)
        if (t - datetime.datetime.fromisoformat(p['detected'])).days > EXPIRE_DAYS:
            if not dry:
                move(q, 'expired')
            notes.append(f"dropped after 4 weeks unanswered: {q.name}")
        elif wording_only(p):
            if not dry:
                move(q, 'monthly')
            notes.append(f"wording-only, kept for the monthly tidy: {q.name}")
    prs = open_batch_prs()
    if prs:
        return f"rules batch PR still open ({prs[0]}); new proposals wait for next week" + ('; ' + '; '.join(notes) if notes else '')
    batch = current()
    if batch and batch.get('status') == 'applied':
        batch = None
    still_waiting = {q.name for q in waiting()}
    # Keep decided items; an undecided item whose proposal has expired or been set aside leaves the batch.
    items = [i for i in batch['items'] if i.get('decision') or any(f in still_waiting for f in i['files'])] if batch else []
    # Numbers never change within a batch (gaps are fine): a reply to an older message must mean the same item.
    next_n = max([batch.get('next_n', 1)] + [i['n'] + 1 for i in batch['items']]) if batch else 1  # high-water mark, never lowered
    known = {i['key'] for i in items}
    for q in waiting():
        p = parse(q)
        p['agent'] = agent_of(p['target'])
        key = json.dumps([words(p['removed']), words(p['added']), p['source']])
        if key in known:
            next(i for i in items if i['key'] == key)['files'].append(p['name']); continue
        known.add(key)
        items.append(dict(n=next_n, key=key, summary=summary(p), files=[p['name']], source=p['source'],
                          removed=p['removed'], added=p['added'], decision=None))
        next_n += 1
    open_items = [i for i in items if not i.get('decision')]
    if not open_items:
        return 'no rules changes this week' + ('; ' + '; '.join(notes) if notes else '')
    first = not batch
    batch = batch or dict(id=t.strftime('%Y%m%d'), created=t.isoformat(timespec='seconds'), weeks=0)
    batch['next_n'] = next_n
    batch.update(items=items, status='sent', sent_at=t.isoformat(timespec='seconds'), weeks=batch.get('weeks', 0) + (0 if first else 1))
    head = f"Rules batch {batch['id']} ({len(open_items)} change{'s' if len(open_items) != 1 else ''} to decide)"
    if batch['weeks']:
        head += f", waiting {batch['weeks']} week(s)"
    msg = [head + '. Reply: approve all / approve 1,3 / reject 2 / reject all'] + [f"{i['n']}. {i['summary']}" for i in open_items]
    if notes:
        msg.append(f"({len(notes)} older or wording-only proposal(s) set aside)")
    if not dry:
        save(batch); needs_line(batch)
    send(NL.join(msg), dry)
    return NL.join(msg)


def josh_user_id():
    con = sqlite3.connect(f'file:{STATE_DB.as_posix()}?mode=ro', uri=True)
    ids = [r[0] for r in con.execute("select distinct user_id from sessions where source='telegram' and user_id is not null")]
    if len(ids) != 1:
        raise SystemExit(f'refused: expected exactly one Telegram user in Hermes local, found {len(ids)}')
    return ids[0], con


STEER = re.compile(r'\A\[OUT-OF-BAND USER MESSAGE [^\]\n]*\]\n.*?\n\n(.*)\n\[/OUT-OF-BAND USER MESSAGE\]\s*\Z', re.S)


def busy_replies(con, uid, since):
    """A note, never a decision. A reply sent while Hermes is mid-turn is stored as a 'steer' row with no Telegram message id of its own;
    its origin line is ordinary text in the row. Any local tool can send the same text through Hermes's own steer command (session.steer
    passes it on unchanged), so such a row cannot be told from one an agent wrote and must not count. Saying it was seen stops it being
    reported as "no reply", and Josh can send the same words again once Hermes is idle."""
    rows = con.execute("select distinct m.content from messages m join sessions s on s.id = m.session_id where s.source = 'telegram' and s.user_id = ? "
                       "and m.role = 'user' and m.timestamp > ? and m.display_kind = 'steer'", (uid, since)).fetchall()
    n = sum(1 for (t,) in rows if t and (b := STEER.match(t)) and REPLY.match(b.group(1).strip()))
    return f"; {n} message(s) that look like a reply arrived while Hermes was busy and are NOT counted (they cannot be told from text an agent could send): Josh sends the reply again when Hermes is idle" if n else ''


def collect():
    batch = current()
    if not batch or batch.get('status') != 'sent':
        return 'no batch waiting for a reply'
    uid, con = josh_user_id()
    since = datetime.datetime.fromisoformat(batch['sent_at']).timestamp()
    # Only messages Josh typed in Telegram: they carry a Telegram message id; Hermes's own notifications, steering
    # text and compressed summaries are also stored as role 'user' and must never count as his reply.
    rows = con.execute("select m.content, m.timestamp from messages m join sessions s on s.id = m.session_id "
                       "where s.source = 'telegram' and s.user_id = ? and m.role = 'user' and m.timestamp > ? "
                       "and m.platform_message_id is not null and m.display_kind is null "
                       "and coalesce(m._compressed_summary, 0) = 0 order by m.timestamp", (uid, since)).fetchall()
    replies = [(c.strip(), ts) for c, ts in rows if c and REPLY.match(c.strip())]
    busy = busy_replies(con, uid, since)
    if not replies:
        return f"batch {batch['id']}: no reply from Josh yet" + busy
    every = [i['n'] for i in batch['items']]
    ignored = []
    for text, ts in replies:
        low = text.lower()
        listed = [int(x) for x in re.findall(r'\d+', low)]
        if any(n not in every for n in listed):
            ignored.append(text); continue  # a number this batch does not have: the whole reply is set aside
        open_now = [i['n'] for i in batch['items'] if not i.get('decision')]
        nums = open_now if 'all' in low else [n for n in listed if n in open_now]  # already decided: first answer stands
        for i in batch['items']:
            if i['n'] in nums and not i.get('decision'):
                i['decision'] = 'approved' if low.startswith('approve') else 'rejected'
                i['josh_words'] = text
                i['josh_at'] = datetime.datetime.fromtimestamp(ts).isoformat(timespec='seconds')
    batch['status'] = 'answered' if all(i['decision'] for i in batch['items']) else 'sent'
    save(batch)
    if batch['status'] == 'answered':
        needs_line(None)
    done = sum(1 for i in batch['items'] if i['decision'])
    note = f"; set aside (number not in this batch): {', '.join(repr(t) for t in ignored)}" if ignored else ''
    return f"batch {batch['id']}: {done}/{len(batch['items'])} decided by Josh{note}" + (busy if done < len(batch['items']) else '')


def apply_hunk(text, removed, added):
    """Replace the removed lines (in order, contiguous) with the added ones; a pure addition goes after the line
    that preceded it in the proposal, else it cannot be placed automatically."""
    if removed:
        old = NL.join(removed)
        if text.count(old) != 1:
            return None
        return text.replace(old, NL.join(added))
    return None


def place(base, item, *, write):
    name = APPLY_TARGETS.get(item['source'])
    target = (base / name).resolve() if name else None
    if target is None or target.parent != base.resolve() or not target.is_file():
        return False
    new = apply_hunk(target.read_text(encoding='utf-8'), item['removed'], item['added'])
    if new is None:
        return False
    if write:
        target.write_bytes(new.encode('utf-8'))
    return True


def file_verified_proposals(head, sub):
    message = verified.git(ROOT, 'show', '-s', '--format=%B', head)
    ready = set()
    for fingerprint, name in FINGERPRINT.findall(message):
        path = PROPOSALS / name
        destination = PROPOSALS / sub / name
        if name != 'README.md' and not path.is_symlink() and path.is_file():
            if hashlib.sha256(path.read_bytes()).hexdigest() == fingerprint:
                if destination.exists() or destination.is_symlink():
                    raise verified.Blocked(f'filing collision for {name}; weekly entry retained')
                ready.add(path)
    for path in sorted(ready):
        move(path, sub)


def prepare_projection(wt, original):
    """Propose the private-source hashes only after proving both public sections unchanged."""
    generator = runpy.run_path(str(wt / 'generate-public-rules.py'))
    section = generator['section']
    master = (wt / 'global-rules.md').read_bytes()
    if any(section(original, name) != section(master, name) for name in ('public', 'cloud')):
        raise verified.Blocked('public projection changes need a complete hand-prepared preview')
    manifest = wt / 'adapter-manifest.json'
    data = json.loads(manifest.read_text(encoding='utf-8'))
    hashes = data['public_projection']['reviewed_private_sections_sha256']
    updated = {name: generator['sha'](section(master, name)) for name in hashes}
    if updated != hashes:
        hashes.update(updated)
        manifest.write_text(json.dumps(data, indent=2) + NL, encoding='utf-8', newline=NL)
    verified.run(wt, sys.executable, 'generate-public-rules.py', '--check')


def prepare_verified(base, paths, dry):
    if not paths:
        raise verified.Blocked('no proposal selected')
    fingerprints = []
    changes = {}
    for path in sorted(set(paths)):
        if path.is_symlink() or not path.is_file() or not re.fullmatch(PROPOSAL_NAME, path.name) or path.name == 'README.md':
            raise verified.Blocked('select a waiting proposal by its filename')
        contents = path.read_bytes()
        item = parse(path)
        if contents != path.read_bytes():
            raise verified.Blocked(f'{path.name} changed during preparation')
        fingerprints.append(f'Proposal-Fingerprint: {hashlib.sha256(contents).hexdigest()} {path.name}')
        key = (APPLY_TARGETS.get(item['source']), tuple(item['removed']), tuple(item['added']))
        changes[key] = item
    wt = Path(tempfile.mkdtemp(prefix='ai-rules-proposal-'))
    verified.git(ROOT, 'worktree', 'add', '--detach', str(wt), base)
    try:
        verified.run(wt, sys.executable, 'generate-public-rules.py', '--check')
        original = (wt / 'global-rules.md').read_bytes()
        for item in changes.values():
            if not place(wt, item, write=True):
                raise verified.Blocked(f"{item['name']} needs manual placement in a separate preview")
        verified.run(wt, sys.executable, 'sync_delivery.py', '--scope', 'local', 'sync')
        prepare_projection(wt, original)
        verified.git(wt, 'add', '-u')
        # The same proposal on the same base produces the same commit and remote names on retries.
        stamp = verified.git(wt, 'show', '-s', '--format=%cI', base)
        verified.run(wt, 'git', '-c', 'user.name=rules batch', '-c', 'user.email=rules-batch@users.noreply.github.com',
                     '-c', 'commit.gpgSign=false', 'commit', '-m', 'Prepare rules proposal\n\n' + NL.join(fingerprints),
                     env={**os.environ, 'GIT_AUTHOR_DATE': stamp, 'GIT_COMMITTER_DATE': stamp})
        head = verified.revision(verified.git(wt, 'rev-parse', 'HEAD'))
        result = verified.show(wt, base, head, published=not dry)
        if not dry:
            verified.publish(wt, head, verified.PREVIEW + head)
    except (OSError, ValueError, KeyError, verified.Blocked) as error:
        raise verified.Blocked(f'{error}. Preview worktree preserved at {wt}') from error
    verified.git(ROOT, 'worktree', 'remove', str(wt))
    return head, result


def weekly_previews():
    return current(WEEKLY_PREVIEW) or []


def weekly_ready(base, batches):
    signers = verified.signers_at(ROOT, base)
    for batch in batches:
        head = verified.revision(batch['revision'])
        try:
            action, _ = verified.trusted_decision(ROOT, head, signers)
            if action == 'approve-pr-now' and not verified.current_pr(ROOT, head, verified.RELEASE + head):
                verified.compatible_base(ROOT, base, head)
        except (verified.NoDecision, verified.InvalidDecision, verified.StalePreview):
            continue
        return batch
    return None


def verified_command(args, base=None):
    if args.action == 'release':
        if args.dry_run:
            raise verified.Blocked('use decision or show to check the release without opening a PR')
        def file_and_clear(head, disposition):
            # The release lock covers both filing and queue reconciliation.
            file_verified_proposals(head, disposition)
            live = weekly_previews()
            remaining = [item for item in live if item['revision'] != head]
            if remaining != live:
                save(remaining, WEEKLY_PREVIEW)

        return verified.release(ROOT, args.revision, open_batch_prs, file_and_clear)
    with verified.release_lock(ROOT):
        base = base or verified.official_main(ROOT)
        signers = verified.signers_at(ROOT, base)
        if args.action in ('owner-review', 'owner-accept-guard'):
            return verified.owner_review(ROOT, base, args.revision, signers,
                                         guard=args.action == 'owner-accept-guard')
        if args.action == 'decision':
            return verified.trusted_decision(ROOT, args.revision, signers)[1]
        if args.action == 'show':
            head = args.revision
            verified.git(ROOT, 'fetch', '--no-tags', '--no-write-fetch-head', 'origin', head)
            return verified.show(ROOT, base, head)
        if not args.dry_run and not verified.enrolled(signers):
            raise verified.Blocked('owner signing is not enrolled on main')
        if args.action == 'preview':
            result = verified.show(ROOT, base, args.revision, published=not args.dry_run)
            if not args.dry_run:
                verified.publish(ROOT, args.revision, verified.PREVIEW + args.revision)
            return result
        if args.action == 'build':
            batches = weekly_previews()
            if weekly_ready(base, batches):
                return 'a weekly preview has an owner decision; run rules-batch.py apply first'
            prs = open_batch_prs()
            if prs is None:
                raise verified.Blocked('GitHub could not confirm whether a rules pull request is already open')
            if prs:
                raise verified.Blocked(f'a rules pull request is already open ({prs[0]})')
            pending, summaries = [], []
            for path in waiting():
                item = parse(path)
                if (now() - datetime.datetime.fromisoformat(item['detected'])).days > EXPIRE_DAYS:
                    if not args.dry_run:
                        move(path, 'expired')
                elif wording_only(item):
                    if not args.dry_run:
                        move(path, 'monthly')
                else:
                    pending.append(path)
                    item['agent'] = agent_of(item['target'])
                    summaries.append(summary(item))
            if not pending:
                return 'no rules changes this week'
            head, result = prepare_verified(base, pending, args.dry_run)
            if not args.dry_run:
                if any(batch['revision'] == head for batch in batches):
                    return f'weekly preview {head} is already recorded; check it with collect'
                listing = NL.join(f'{number}. {line}' for number, line in enumerate(summaries, start=1))
                message = send(f'Weekly rules batch ({len(pending)} proposal files).\n'
                               f'{verified.card(head)}\n{listing}', False, require_delivery=True)
                batches.append(dict(revision=head, sent_at=now().isoformat(timespec='seconds'), count=len(pending)))
                save(batches, WEEKLY_PREVIEW)
                return message
            return result
        if any(not re.fullmatch(PROPOSAL_NAME, name) for name in args.proposal):
            raise verified.Blocked('select waiting proposals by filename only')
        return prepare_verified(base, [PROPOSALS / name for name in args.proposal], args.dry_run)[1]


def apply(dry=False):
    batch = current()
    if not batch or batch.get('status') == 'applied':
        return 'nothing to apply'
    if not any(i.get('decision') == 'approved' for i in batch['items']):
        # Nothing approved: file the rejected proposals and, if every item is decided, close the batch. No PR.
        if dry:
            return 'nothing approved to apply'
        for i in batch['items']:
            if i.get('decision') == 'rejected':
                for f in i['files']:
                    if (PROPOSALS / f).exists():
                        move(PROPOSALS / f, 'rejected')
        if all(i.get('decision') for i in batch['items']):
            batch['status'] = 'applied'; save(batch); needs_line(None)
        return 'nothing approved to apply; rejected proposals filed'
    prs = open_batch_prs()
    if prs is None:
        return 'GitHub could not be asked about open rules pull requests; nothing applied, approvals kept'
    if prs:
        return 'a rules pull request is already open (' + ', '.join(prs) + '); nothing applied, approvals kept'
    approved = [i for i in batch['items'] if i.get('decision') == 'approved']
    wt = Path(f"D:/Worktrees/ai-rules-rules-batch-{batch['id']}")
    branch = f"rules-batch/{batch['id']}"
    if not dry:
        subprocess.run(['git', '-C', str(ROOT), 'fetch', '-q', 'origin'], timeout=120)
        r = subprocess.run(['git', '-C', str(ROOT), 'worktree', 'add', '-q', '-b', branch, str(wt), 'origin/main'], capture_output=True, text=True)
        if r.returncode:
            return 'could not create the batch worktree: ' + r.stderr.strip()[:200]
    base = wt if not dry else ROOT
    placed, manual = [], []
    for i in approved:
        (placed if place(base, i, write=not dry) else manual).append(i)
    words_line = '; '.join(sorted({f"'{i['josh_words']}' ({i['josh_at']})" for i in approved}))
    body = [f"Weekly rules batch {batch['id']}.", '', f"Josh approved: {words_line}",
            '(his own reply in his Telegram chat with Hermes local, read from Hermes local by rules-batch.py collect)', '']
    body += [f"- {i['n']}. {i['summary']} (applied)" for i in placed]
    body += [f"- {i['n']}. {i['summary']} (approved; could not be placed automatically: an agent edits it in on this branch)" for i in manual]
    body += ['', 'Needs a second-agent review of the exact commit before merge.', '', '🤖 Generated with [Claude Code](https://claude.com/claude-code)']
    if dry:
        return NL.join(body)
    steps = [
        (['C:/Program Files/Git/bin/bash.exe', str(wt / 'sync.sh'), '--local'], 'regenerate'),
        (['git', '-C', str(wt), 'add', '-A'], 'stage'),
        (['git', '-C', str(wt), '-c', 'user.name=rules batch', '-c', 'user.email=noreply@anthropic.com', 'commit', '-q', '--allow-empty',
          '-m', f"Rules batch {batch['id']}: {len(placed)} approved change(s) applied" + NL + NL + f"Josh approved: {words_line}"], 'commit'),
        (['git', '-C', str(wt), 'push', '-q', '-u', 'origin', branch], 'push'),
        (['gh', 'pr', 'create', '--title', f"Rules batch {batch['id']} (Josh approved {len(approved)})", '--body', NL.join(body)], 'open the PR')]
    url = ''
    for cmd, what in steps:
        r = subprocess.run(cmd, cwd=str(wt), capture_output=True, text=True, timeout=300)
        if r.returncode:
            # Nothing is moved and the batch stays answered: the approvals are kept for the next attempt.
            return f"rules batch {batch['id']}: could not {what} ({(r.stderr or r.stdout).strip()[:160]}); approvals kept, branch {branch}"
        url = (r.stdout or '').strip() or url
    for i in batch['items']:
        if not i.get('decision'):
            continue  # undecided: stays waiting and rolls into next week's batch
        for f in i['files']:
            src = PROPOSALS / f
            if src.exists():
                move(src, f"submitted/{batch['id']}" if i['decision'] == 'approved' else 'rejected')
    batch['status'] = 'applied'; batch['pr'] = url
    save(batch)
    return f"rules batch {batch['id']}: PR {url or 'NOT opened'} with {len(placed)} applied, {len(manual)} to place by hand"


def status():
    batch = current()
    w = len(waiting())
    if batch and batch.get('status') == 'sent':
        age = (now() - datetime.datetime.fromisoformat(batch['sent_at'])).days
        return f"batch {batch['id']} waiting for Josh ({len(batch['items'])} item(s), {age} day(s)); {w} proposal(s) queued"
    if batch and batch.get('status') == 'answered':
        return f"batch {batch['id']} answered; ready to apply"
    return f"{w} proposal(s) waiting for the next weekly batch"


def verified_weekly_status(batches):
    base = verified.official_main(ROOT)
    batch = weekly_ready(base, batches) or batches[-1]
    head = verified.revision(batch['revision'])
    age = (now() - datetime.datetime.fromisoformat(batch['sent_at'])).days
    try:
        action, _ = verified.trusted_decision(ROOT, head, verified.signers_at(ROOT, base))
    except verified.NoDecision as error:
        return f"batch {head[:12]} waiting for Josh ({batch['count']} item(s), {age} day(s)); {error}"
    except verified.InvalidDecision as error:
        raise verified.Blocked(f'batch {head[:12]} has an invalid decision ({error})') from error
    if action == 'reject':
        return f'batch {head[:12]} rejected by owner'
    pr = verified.current_pr(ROOT, head, verified.RELEASE + head)
    if pr:
        return f"batch {head[:12]}: {pr['state']} {pr['url']}"
    try:
        verified.compatible_base(ROOT, base, head)
    except verified.StalePreview as error:
        raise verified.Blocked(f'batch {head[:12]} needs a new preview ({error})') from error
    return f'batch {head[:12]} approved; ready to apply'


def main():
    ap = argparse.ArgumentParser(description='Weekly rules batch and verified single-proposal release.')
    ap.add_argument('action', choices=['build', 'collect', 'apply', 'status', 'prepare', 'preview', 'show',
                                       'decision', 'release', 'owner-review', 'owner-accept-guard'])
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--proposal', action='append', default=[])
    ap.add_argument('--revision')
    a = ap.parse_args()
    try:
        if a.action in ('preview', 'show', 'decision', 'release', 'owner-review', 'owner-accept-guard'):
            a.revision = verified.revision(a.revision or '')
        if a.action in ('owner-review', 'owner-accept-guard') and a.dry_run:
            raise verified.Blocked('use show to review without recording a decision')
        if a.action not in ('build', 'collect', 'apply', 'status'):
            print(verified_command(a))
            return 0
        if a.action == 'status':
            batches = weekly_previews()
            print(verified_weekly_status(batches) if batches else status())
            return 0
        if a.action == 'collect' and not weekly_previews() and current():
            # Recording an existing legacy receipt locally grants no release authority.
            print(collect())
            return 0
        base = verified.official_main(ROOT)
        if verified.enrolled(verified.signers_at(ROOT, base)):
            if a.action in ('collect', 'apply'):
                batches = weekly_previews()
                if not batches:
                    raise verified.Blocked('no signed weekly preview is recorded')
                batch = weekly_ready(base, batches)
                if not batch:
                    print(verified_weekly_status(batches))
                    return 0
                a.revision = verified.revision(batch['revision'])
                a.action = 'decision' if a.action == 'collect' or a.dry_run else 'release'
            result = verified_command(a, base)

            print(result)
        else:
            print({'build': lambda: build(a.dry_run), 'collect': collect, 'apply': lambda: apply(a.dry_run)}[a.action]())
    except (verified.Blocked, OSError, ValueError, EOFError, subprocess.TimeoutExpired) as error:
        print(f'BLOCKED: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
