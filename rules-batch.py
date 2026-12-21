"""Weekly rules batch for proposals that wait for Josh (plan Amendment 12, Josh 23 Nov 2026; relaxed by Josh, 9 Dec 2026).

Since 9 Dec 2026 an agent may open and merge its own rule-text pull request (checks, a second-agent review and resolved
threads), so this batch is no longer the only route and Josh no longer has to approve every rules change. It remains the
route for proposals that an agent leaves waiting in proposals/ (rules-watch.py captures agent edits; an agent may also
write one by hand in the same format) and for anything touching hooks, hardstops or the hard-line list, which still
needs Josh. At most once a week:

  build    collect waiting proposals: drop ones older than 4 weeks (with a note), move wording-only ones to the
           monthly tidy, merge duplicates, number the rest and send Josh ONE Telegram message
           ("approve all", "approve 1,3" or "reject 2"). An unanswered batch rolls into the next week; nothing
           merges without his reply. Only one rules batch pull request may be open at a time.
  collect  read Josh's own reply. Since 12 Dec 2026 Telegram is never required: Josh answers in the Claude app and
           the thread relays his exact words, time and chat with `collect --relay <file.json>`; a relayed batch PR
           is merged by Josh, never by an agent. A reply he types in his Telegram chat with Hermes local still counts.
           Agents never type an approval.
  apply    put the approved items on branch rules-batch/<id>, regenerate, and open ONE pull request whose body
           quotes Josh's words as a record. A second agent reviews, and the PR merges once its checks pass. No signed
           rules-decision tag is needed (Josh retired it on 9 Dec 2026). Rejected items are filed under proposals/rejected/.
  status   one line for the alignment check and the digest.

Machine upkeep that changes no rule meaning (regenerated copies, syncs, version stamps, restoring a copy to its
source) never comes here: it runs daily and directly. A same-day safety fix to a hard line or a broken guard still
needs Josh's own yes and goes on a safety-fix/ branch; his approval is his own words, with no signed tag
(retired 9 Dec 2026).
"""
import argparse, datetime, hashlib, json, os, re, shutil, sqlite3, subprocess, sys, tempfile
from pathlib import Path

from tools.pr_body import validate_body

ROOT = Path(__file__).resolve().parent
PROPOSALS = Path(os.environ.get('RULES_BATCH_PROPOSALS', ROOT / 'proposals'))
BATCHES = PROPOSALS / 'batches'
STATE_DB = Path(os.environ.get('HERMES_STATE_DB', 'C:/Users/joshs/AppData/Local/hermes/state.db'))
WORKTREE_ROOT = Path(os.environ.get('RULES_BATCH_WORKTREES', 'D:/Worktrees'))
SEND = Path('C:/Users/joshs/Backups/claude-work/agent-estate/alerts/send-digest.ps1')
NEEDS = Path(os.environ.get('RULES_BATCH_NEEDS', 'C:/Users/joshs/Backups/claude-work/agent-estate/lanes/needs-josh.md'))
EXPIRE_DAYS = 28
NL = chr(10)
AGENTS = [('.claude', 'Claude Code'), ('.codex', 'Codex'), ('.gemini', 'Antigravity'), ('.copilot', 'Copilot'),
          ('.grok', 'Grok'), ('opencode', 'OpenCode'), ('hermes', 'Hermes local'), ('global-rules', 'an agent')]
REPLY = re.compile(r'^\s*(approve|reject)\s+(all|\d+(?:\s*(?:,|and|&)\s*\d+)*)\s*[.!]?\s*$', re.I)
# The only files an approved item may change, by proposal source (everything generated from global-rules.md maps to it).
APPLY_TARGETS = {'core.md': 'global-rules.md', 'working-rules.md': 'global-rules.md', 'curated-supermemory-saving.md': 'global-rules.md',
                 'global-rules.md': 'global-rules.md', 'codex-subagent-rule.md': 'global-rules.md',
                 'claude-core-import.md': 'claude-core-import.md'}
# Single-section derived sources mapped to global-rules.md must match only inside their own section markers.
APPLY_SECTIONS = {
    'working-rules.md': 'global-rules-detail',
    'curated-supermemory-saving.md': 'global-rules-curated',
    'codex-subagent-rule.md': 'global-rules-codex-subagent',
}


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
    diff_lines = diff.split(NL)
    removed = [l[1:] for l in diff_lines if l.startswith('-') and not l.startswith('---')]
    added = [l[1:] for l in diff_lines if l.startswith('+') and not l.startswith('+++')]
    before = []
    if added and not removed:
        hunk_count = sum(1 for l in diff_lines if l.startswith('@@'))
        if hunk_count <= 1:
            ctx, seen_add, ended_add = [], False, False
            for l in diff_lines:
                if l.startswith('+') and not l.startswith('+++'):
                    if ended_add:
                        before = []
                        break
                    if not seen_add:
                        before = ctx[:]
                        seen_add = True
                elif l.startswith(' '):
                    if seen_add:
                        ended_add = True
                    else:
                        ctx.append(l[1:])
                elif l.startswith('@@'):
                    ctx = []
    try:
        detected = datetime.datetime.strptime(field('Detected').split(' (')[0], '%d %b %Y %H:%M')
    except ValueError:
        detected = datetime.datetime.fromtimestamp(path.stat().st_mtime)
    return dict(path=str(path), name=path.name, target=target, block=block, source=source, edit_id=field('Edit id'),
                detected=detected.isoformat(timespec='minutes'), removed=removed, added=added, before=before, diff=diff.strip(NL),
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


def current():
    f = BATCHES / 'current.json'
    return json.loads(f.read_text(encoding='utf-8')) if f.exists() else None


def save(batch):
    BATCHES.mkdir(parents=True, exist_ok=True)
    tmp = BATCHES / 'current.json.tmp'
    tmp.write_text(json.dumps(batch, indent=2), encoding='utf-8')
    os.replace(tmp, BATCHES / 'current.json')


def open_batch_prs():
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
    edits = set(APPLY_TARGETS) | set(APPLY_TARGETS.values())
    return [p['url'] for p in prs if p['headRefName'].startswith(('rules-batch/', 'safety-fix/'))
            or len(p['files']) >= 100 or any(f['path'] in edits for f in p['files'])]


def send(text, dry):
    f = BATCHES / 'message.txt'
    BATCHES.mkdir(parents=True, exist_ok=True)
    f.write_text(text, encoding='utf-8')
    if dry or not SEND.exists():
        return text
    subprocess.run(['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(SEND), '-File', str(f), '-Raw'],
                   capture_output=True, timeout=120)
    return text


def needs_line(batch):
    """Keep one line about the waiting batch in needs-josh.md, which the daily decisions message reads."""
    try:
        lines = NEEDS.read_text(encoding='utf-8').split(NL) if NEEDS.exists() else []
        lines = [l for l in lines if '[rules-batch]' not in l]
        if batch and batch.get('status') == 'sent':
            pending = [i for i in batch.get('items', []) if not i.get('decision')] or batch.get('items', [])
            if len(pending) == 1:
                rec = f"Recommendation: review item {pending[0]['n']} ({pending[0]['summary'][:80]})."
            elif pending:
                nums = ', '.join(str(i['n']) for i in pending)
                rec = f"Recommendation: review {len(pending)} pending item(s) ({nums}) and reply in the Claude app."
            else:
                rec = "Recommendation: review waiting items in the Claude app."
            lines.append(f"- [rules-batch] Rules batch {batch['id']}: {len(pending)} change(s) wait for your reply in the Claude app "
                         f"(approve all / approve 1,3 / reject 2). {rec}")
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
        key = json.dumps([words(p['removed']), words(p['added']), p['source'], [] if p['removed'] else words(p.get('before', []))])
        if key in known:
            existing = next(i for i in items if i['key'] == key)
            if p['name'] not in existing['files']:
                existing['files'].append(p['name'])
            if not existing.get('before') and p.get('before'):
                existing['before'] = p['before']
            continue
        known.add(key)
        items.append(dict(n=next_n, key=key, summary=summary(p), files=[p['name']], source=p['source'],
                          removed=p['removed'], added=p['added'], before=p.get('before', []), decision=None))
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
    msg = [head + '. Answer in any Claude chat (no Telegram needed): approve all / approve 1,3 / reject 2 / reject all'] + [f"{i['n']}. {i['summary']}" for i in open_items]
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


def relay_replies(batch, relay):
    """Josh's answer given in the Claude app, relayed by the thread he answered in (Josh, 12 Dec 2026: no Telegram).
    The file holds his exact words, the time he wrote them, the chat, and the batch id. A batch PR built from a relayed
    answer is merged by Josh himself, so a forged file can never change a rule on its own."""
    try:
        r = json.loads(Path(relay).read_text(encoding='utf-8'))
    except (OSError, ValueError) as e:
        raise SystemExit(f'refused: relay file unreadable ({e})')
    if not isinstance(r, dict) or str(r.get('batch_id', '')) != str(batch['id']):
        raise SystemExit('refused: relay file names a different batch')
    words_, chat = str(r.get('words', '')).strip(), str(r.get('chat', '')).strip()
    if not words_ or not chat:
        raise SystemExit('refused: relay file needs words and chat')
    try:
        at = datetime.datetime.fromisoformat(str(r.get('at', '')))
    except ValueError:
        raise SystemExit('refused: relay time is not an ISO time')
    if at.tzinfo is not None:
        at = at.astimezone().replace(tzinfo=None)
    if at <= datetime.datetime.fromisoformat(batch['sent_at']):
        return [], chat
    return ([(words_, at.timestamp())] if REPLY.match(words_) else []), chat


def collect(relay=None):
    batch = current()
    if not batch or batch.get('status') != 'sent':
        return 'no batch waiting for a reply'
    if relay:
        replies, chat = relay_replies(batch, relay)
        busy, via = '', f'Claude app ({chat})'
        if not replies:
            return f"batch {batch['id']}: no reply from Josh yet"
        return _decide(batch, replies, busy, via)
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
    return _decide(batch, replies, busy, 'Telegram (Hermes local)')


def _decide(batch, replies, busy, via):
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
                i['josh_via'] = via
    batch['status'] = 'answered' if all(i['decision'] for i in batch['items']) else 'sent'
    save(batch)
    if batch['status'] == 'answered':
        needs_line(None)
    done = sum(1 for i in batch['items'] if i['decision'])
    note = f"; set aside (number not in this batch): {', '.join(repr(t) for t in ignored)}" if ignored else ''
    return f"batch {batch['id']}: {done}/{len(batch['items'])} decided by Josh{note}" + (busy if done < len(batch['items']) else '')


def _unique_line_match(raw_lines, target):
    """Return the sole starting line index where raw_lines matches target line-by-line, else None."""
    n = len(target)
    if not n:
        return None
    matches = [idx for idx in range(len(raw_lines) - n + 1)
               if [ln.rstrip('\r\n') for ln in raw_lines[idx:idx + n]] == target]
    return matches[0] if len(matches) == 1 else None


def apply_hunk(text, removed, added, before=None):
    """Replace the removed lines (in order, contiguous) with the added ones; a pure addition goes after the line(s)
    that preceded it in the proposal when that anchor appears uniquely, else it cannot be placed automatically."""
    sep = '\r\n' if '\r\n' in text else '\n'
    raw_lines = text.splitlines(keepends=True)
    if removed:
        idx = _unique_line_match(raw_lines, removed)
        if idx is None:
            return None
        n = len(removed)
        last = raw_lines[idx + n - 1]
        tail_end = last[len(last.rstrip('\r\n')):]
        middle = sep.join(added) + tail_end if added else ''
        return ''.join(raw_lines[:idx]) + middle + ''.join(raw_lines[idx + n:])
    if added and before:
        idx = _unique_line_match(raw_lines, before)
        if idx is None:
            return None
        end_idx = idx + len(before)
        if raw_lines[end_idx - 1].endswith(('\n', '\r')):
            insert = ''.join(ln + sep for ln in added)
        else:
            insert = ''.join(sep + ln for ln in added)
        return ''.join(raw_lines[:end_idx]) + insert + ''.join(raw_lines[end_idx:])
    return None


def apply_section_hunk(text, section, removed, added, before=None):
    """Apply a hunk strictly inside <!-- BEGIN:<section> --> / <!-- END:<section> --> markers."""
    begin = f'<!-- BEGIN:{section} -->'
    end = f'<!-- END:{section} -->'
    raw_lines = text.splitlines(keepends=True)
    starts = [idx for idx, ln in enumerate(raw_lines) if ln.rstrip('\r\n') == begin]
    ends = [idx for idx, ln in enumerate(raw_lines) if ln.rstrip('\r\n') == end]
    if len(starts) != 1 or len(ends) != 1 or starts[0] >= ends[0]:
        return None
    a, b = starts[0], ends[0]
    body = ''.join(raw_lines[a + 1:b])
    updated = apply_hunk(body, removed, added, before)
    if updated is None or not updated.strip():
        return None
    return ''.join(raw_lines[:a + 1]) + updated + ''.join(raw_lines[b:])


def known_manifest_rel_paths(manifest_path):
    """Repo-relative POSIX paths declared in adapter-manifest.json (plus source_files)."""
    known = {'global-rules.md', 'core.md', 'working-rules.md'}
    if not manifest_path.exists():
        return known
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    live = Path('C:/Users/joshs/ai-rules')
    for item in manifest.get('tracked_files', []):
        p = Path(item['path'])
        if not p.is_absolute():
            known.add(p.as_posix())
            continue
        try:
            known.add(p.relative_to(live).as_posix())
        except ValueError:
            continue
    return known


def batch_git(*args):
    return subprocess.run(['git', '-C', str(ROOT), *args], capture_output=True, text=True, timeout=120)


def publish_batch(batch, wt, branch, prs):
    """Retry only the recorded commit. Never regenerate files or stage a retained worktree."""
    try:
        return _publish_batch(batch, wt, branch, prs)
    except (OSError, subprocess.SubprocessError, ValueError):
        if batch.get('status') == 'applied' and current().get('status') == 'applied':
            return f"PR {batch['pr']} opened; inspect the retained worktree"
        return 'could not confirm publication; approvals kept, retry apply'


def _publish_batch(batch, wt, branch, prs):
    pending = batch['publication']
    head = pending['head']
    keep = f"rules batch {batch['id']}: approvals kept, branch {branch}"
    if not re.fullmatch(r'[0-9a-f]{40}', head):
        return keep + '; invalid publication receipt'
    ref = 'refs/heads/' + branch
    local = batch_git('rev-parse', '--verify', ref)
    if local.returncode or local.stdout.strip() != head:
        return keep + '; batch branch changed, review before retrying'
    # A lost response after PR creation must not produce another PR or archive the wrong proposals.
    if prs:
        view = subprocess.run(['gh', 'pr', 'view', branch, '--json', 'url,headRefOid,isCrossRepository'],
                              cwd=ROOT, capture_output=True, text=True, timeout=60)
        pr = json.loads(view.stdout) if not view.returncode else {}
        url = pr.get('url')
        if pr.get('isCrossRepository') is not False or pr.get('headRefOid') != head or url not in prs:
            return keep + '; another rules pull request is open'
    else:
        try:
            body = pending['body'].encode('utf-8')
            validate_body(body)
        except ValueError as exc:
            return keep + f'; invalid PR body ({exc})'
        with tempfile.TemporaryDirectory(prefix='rules-batch-body-') as tmp:
            body_path = Path(tmp) / 'body.md'
            body_path.write_bytes(body)
            pushed = batch_git('push', '-q', 'origin', f'{head}:{ref}')
            if pushed.returncode:
                return keep + '; could not push'
            created = subprocess.run(['gh', 'pr', 'create', '--head', branch, '--title', pending['title'],
                                      '--body-file', str(body_path)], cwd=ROOT, capture_output=True, text=True, timeout=120)
        url = created.stdout.strip()
        if created.returncode or not url.startswith('https://'):
            return keep + '; could not confirm PR creation'
    for i in batch['items']:
        if not i.get('decision'):
            continue
        for f in i['files']:
            src = PROPOSALS / f
            if src.exists():
                move(src, f"submitted/{batch['id']}" if i['decision'] == 'approved' else 'rejected')
    batch.update(status='applied', pr=url)
    del batch['publication']
    save(batch)
    report = f"rules batch {batch['id']}: PR {url} with {pending['placed']} applied, {pending['manual']} to place by hand"
    if wt.exists():
        # Never remove a switched checkout, new commits or local changes (including ignored files).
        state = batch_git('-C', str(wt), 'status', '--porcelain', '--ignored')
        active = batch_git('-C', str(wt), 'symbolic-ref', '-q', 'HEAD')
        tip = batch_git('-C', str(wt), 'rev-parse', '--verify', 'HEAD')
        if (state.returncode or state.stdout or active.returncode or active.stdout.strip() != ref
                or tip.returncode or tip.stdout.strip() != head
                or batch_git('worktree', 'remove', str(wt)).returncode):
            report += '; retained worktree for inspection'
    return report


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
    approved = [i for i in batch['items'] if i.get('decision') == 'approved']
    wt = WORKTREE_ROOT / f"ai-rules-rules-batch-{batch['id']}"
    branch = f"rules-batch/{batch['id']}"
    digest = hashlib.sha256(json.dumps(approved, sort_keys=True).encode()).hexdigest()
    if not dry and 'publication' in batch:
        if batch['publication']['digest'] != digest:
            return 'approved items changed since commit; review the batch before retrying'
        return publish_batch(batch, wt, branch, prs)
    if prs:
        return 'a rules pull request is already open (' + ', '.join(prs) + '); nothing applied, approvals kept'
    if not dry:
        if batch_git('fetch', '-q', 'origin').returncode:
            return 'could not fetch the batch base; approvals kept'
        r = subprocess.run(['git', '-C', str(ROOT), 'worktree', 'add', '-q', '-b', branch, str(wt), 'origin/main'], capture_output=True, text=True)
        if r.returncode:
            return 'could not create the batch worktree: ' + r.stderr.strip()[:200]
    base = wt if not dry else ROOT
    placed, manual = [], []
    for i in approved:
        name = APPLY_TARGETS.get(i['source'])
        target = (base / name).resolve() if name else None
        if target is None or target.parent != base.resolve() or not target.exists():
            manual.append(i); continue  # unknown source: never written automatically
        text = target.read_text(encoding='utf-8')
        section = APPLY_SECTIONS.get(i['source'])
        if section:
            new = apply_section_hunk(text, section, i['removed'], i['added'], i.get('before'))
        else:
            new = apply_hunk(text, i['removed'], i['added'], i.get('before'))
        if new is None:
            manual.append(i); continue
        if not dry:
            target.write_bytes(new.encode('utf-8'))
        placed.append(i)
    words_line = '; '.join(sorted({f"'{i['josh_words']}' ({i['josh_at']})" for i in approved}))
    vias = sorted({i.get('josh_via', 'Telegram (Hermes local)') for i in approved})
    relayed = any(v.startswith('Claude app') for v in vias)
    body = [f"Weekly rules batch {batch['id']}.", '', f"Josh approved: {words_line}",
            f"(his own reply via {', '.join(vias)}, recorded by rules-batch.py collect)", '']
    body += [f"- {i['n']}. {i['summary']} (applied)" for i in placed]
    body += [f"- {i['n']}. {i['summary']} (approved; could not be placed automatically: an agent edits it in on this branch)" for i in manual]
    body += ['', 'Needs a second-agent review of the exact commit before merge.'
             + (' The approval was relayed from the Claude app, so Josh merges this PR himself; agents never merge it.' if relayed else ''), '', '🤖 Generated with [Claude Code](https://claude.com/claude-code)']
    if dry:
        return NL.join(body)
    def run_steps(steps):
        out = ''
        for cmd, what in steps:
            r = subprocess.run(cmd, cwd=str(wt), capture_output=True, text=True, timeout=300)
            if r.returncode:
                # Nothing is moved and the batch stays answered: the approvals are kept for the next attempt.
                return None, f"rules batch {batch['id']}: could not {what} ({(r.stderr or r.stdout).strip()[:160]}); approvals kept, branch {branch}"
            out = (r.stdout or '').strip() or out
        return out, None

    pre_steps = [
        (['C:/Program Files/Git/bin/bash.exe', str(wt / 'sync.sh'), '--local'], 'regenerate'),
    ]
    if (wt / 'check-root-budget.py').exists():
        pre_steps.append(([sys.executable, str(wt / 'check-root-budget.py')], 'check root budget'))
    _, err = run_steps(pre_steps)
    if err:
        return err
    post_steps = []
    if (wt / 'refresh-manifest.py').exists() and placed:
        r = subprocess.run(['git', '-C', str(wt), 'diff', '--name-only'], cwd=str(wt), capture_output=True, text=True, timeout=300)
        if r.returncode:
            return f"rules batch {batch['id']}: could not list changed files ({(r.stderr or r.stdout).strip()[:160]}); approvals kept, branch {branch}"
        known_cf = {k.casefold(): k for k in known_manifest_rel_paths(wt / 'adapter-manifest.json')}
        changed = sorted({known_cf[line.strip().casefold()] for line in (r.stdout or '').splitlines()
                          if line.strip() and line.strip().casefold() in known_cf})
        if changed:
            path_args = [arg for p in changed for arg in ('--path', p)]
            post_steps.append(([sys.executable, str(wt / 'refresh-manifest.py'), '--write', '--reviewed',
                                f"Weekly rules batch {batch['id']}: Josh approved {words_line}", *path_args], 'refresh manifest'))
    post_steps += [
        (['git', '-C', str(wt), 'add', '-A'], 'stage'),
        (['git', '-C', str(wt), '-c', 'user.name=rules batch', '-c', 'user.email=noreply@anthropic.com', 'commit', '-q', '--allow-empty',
          '-m', f"Rules batch {batch['id']}: {len(placed)} approved change(s) applied" + NL + NL + f"Josh approved: {words_line}"], 'commit'),
    ]
    _, err = run_steps(post_steps)
    if err:
        return err
    commit = batch_git('-C', str(wt), 'rev-parse', '--verify', 'HEAD')
    if commit.returncode or not commit.stdout.strip():
        return 'could not identify batch commit; approvals kept'
    batch['publication'] = dict(head=commit.stdout.strip(), digest=digest, placed=len(placed), manual=len(manual),
                                title=f"Rules batch {batch['id']} (Josh approved {len(approved)})", body=NL.join(body))
    save(batch)
    return publish_batch(batch, wt, branch, prs)


def status():
    batch = current()
    w = len(waiting())
    if batch and batch.get('status') == 'sent':
        age = (now() - datetime.datetime.fromisoformat(batch['sent_at'])).days
        return f"batch {batch['id']} waiting for Josh ({len(batch['items'])} item(s), {age} day(s)); {w} proposal(s) queued"
    if batch and batch.get('status') == 'answered':
        return f"batch {batch['id']} answered; ready to apply"
    return f"{w} proposal(s) waiting for the next weekly batch"


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description='Weekly rules batch for waiting proposals (plan Amendment 12, relaxed 9 Dec 2026).')
    ap.add_argument('action', choices=['build', 'collect', 'apply', 'status'])
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--relay', help="collect: JSON file with Josh's Claude-app answer {batch_id, words, at, chat}")
    a = ap.parse_args()
    out = {'build': lambda: build(a.dry_run), 'collect': lambda: collect(a.relay), 'apply': lambda: apply(a.dry_run), 'status': status}[a.action]()
    print(out)
