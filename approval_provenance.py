"""Inert cooperative provenance check; NOT an authorization or signed-host API.

Independently resolves a specific native user turn. It does not interpret permission
from words, grant operations, or trust model-supplied booleans. Same-account files
and SQLite remain mutable. Callers must separately review scope and latest turns.
"""
from contextlib import closing
from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
import re
import sqlite3

UUID = re.compile(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}')
HEX = re.compile(r'[0-9a-f]{64}')
MAX_LINE = 2 * 1024 * 1024
MAX_FILE = 256 * 1024 * 1024


def decode(raw):
    def pairs(items):
        result = {}
        for k, v in items:
            if k in result:
                raise ValueError('duplicate JSON key')
            result[k] = v
        return result
    return json.loads(raw, object_pairs_hook=pairs)


def identity(value):
    if not isinstance(value, str) or not UUID.fullmatch(value):
        raise ValueError('invalid native identifier')
    return value


def primary_source(source):
    # Unknown future source shapes fail closed; no subagent/delegation objects.
    if source not in {'cli', 'vscode', 'exec', 'appServer', 'desktop'}:
        raise ValueError('unsupported primary source')


@dataclass(frozen=True)
class Evidence:
    session_id: str
    turn_id: str
    item_id: str | None
    timestamp: str
    sha256: str
    line: int
    text: str = field(repr=False)  # Private review only; excluded from repr.


def digest(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def comparable(path):
    # Native DB can use Win32 extended drive paths; compare the same namespace.
    value = str(path)
    if value.startswith('\\\\?\\') and len(value) > 6 and value[5:7] == ':\\':
        value = value[4:]
    return Path(value)


def verify(reference, *, database=None, session_root=None, allow_steered_turn=False,
           allow_openclaw_environment=False):
    """Return privately reviewable evidence, never a permission decision.

    reference is {sessionId, turnId, textSha256}. Path always comes from native
    DB, never from the reference. Caller selects an exact turn and pins its text.
    Old event_msg-only formats intentionally unsupported: they lack the observed
    per-content user provenance and are not equivalent to a human approval.
    An active turn can receive another direct user message. An opted-in caller
    accepts that turn only if its final user message uniquely matches the digest.
    """
    if not isinstance(reference, dict) or set(reference) != {'sessionId', 'turnId', 'textSha256'}:
        raise ValueError('reference schema')
    session = identity(reference['sessionId'])
    turn = identity(reference['turnId'])
    expected = reference['textSha256']
    if not isinstance(expected, str) or not HEX.fullmatch(expected):
        raise ValueError('invalid digest')
    database = Path(database or Path.home() / '.codex/state_5.sqlite')
    root = Path(session_root or Path.home() / '.codex/sessions').resolve(strict=True)
    with closing(sqlite3.connect(database.resolve(strict=True).as_uri() + '?mode=ro', uri=True, timeout=2)) as db:
        db.execute('PRAGMA query_only=ON')
        rows = db.execute('SELECT rollout_path,source,thread_source,attached_thread_parent_id FROM threads WHERE id=? LIMIT 2', (session,)).fetchall()
        parents = db.execute('SELECT parent_thread_id FROM thread_spawn_edges WHERE child_thread_id=? LIMIT 1', (session,)).fetchall()
    if len(rows) != 1 or parents:
        raise ValueError('not a primary native thread')
    path_string, source, thread_source, attached_parent = rows[0]
    primary_source(source)
    if thread_source != 'user' or attached_parent:
        raise ValueError('not a direct user thread')
    path = Path(path_string)
    resolved = path.resolve(strict=True)
    if not path.is_absolute() or path.is_symlink() or comparable(resolved) != comparable(path.absolute()) or not comparable(resolved).is_relative_to(comparable(root)) or not resolved.is_file() or resolved.stat().st_size > MAX_FILE:
        raise ValueError('invalid native rollout path')
    meta = None
    found = []
    saw_environment = False
    with resolved.open('rb') as stream:
        for number, raw in enumerate(iter(lambda: stream.readline(MAX_LINE + 1), b''), 1):
            if len(raw) > MAX_LINE:
                raise ValueError('oversize rollout line')
            # Active rollouts can end with an incomplete append. Fail closed.
            if not raw.endswith(b'\n'):
                raise ValueError('incomplete native rollout')
            value = decode(raw)
            payload = value.get('payload', {})
            if value.get('type') == 'session_meta':
                if meta is not None:
                    raise ValueError('ambiguous session metadata')
                meta = payload
                if payload.get('id') != session or payload.get('session_id', session) != session or payload.get('thread_source') != 'user' or payload.get('parent_thread_id') is not None:
                    raise ValueError('rollout session mismatch')
                primary_source(payload.get('source'))
            if value.get('type') != 'response_item' or payload.get('type') != 'message' or payload.get('role') != 'user':
                continue
            metadata = payload.get('internal_chat_message_metadata_passthrough', {})
            if metadata.get('turn_id') != turn:
                continue
            content = payload.get('content')
            kinds = metadata.get('content_item_kinds')
            provenance = metadata.get('content_item_metadata')
            # A separate harness notice can precede the human message. It never supplies evidence.
            if (allow_openclaw_environment and not found and not saw_environment
                    and kinds == ['environments.environment_context']
                    and provenance == [{'provenance': {'type': 'harness', 'hook': False}}]
                    and provenance[0]['provenance']['hook'] is False
                    and isinstance(content, list) and len(content) == 1
                    and isinstance(content[0], dict) and content[0].keys() == {'type', 'text'}
                    and content[0]['type'] == 'input_text' and isinstance(content[0]['text'], str)
                    and content[0]['text'].startswith('<environment_context>')
                    and content[0]['text'].endswith('</environment_context>')):
                saw_environment = True
                continue
            if not isinstance(content, list) or not content or kinds != ['user.text'] * len(content) or not isinstance(provenance, list) or len(provenance) != len(content):
                raise ValueError('selected turn is not exclusively direct user text')
            if any(c.get('type') != 'input_text' or not isinstance(c.get('text'), str) for c in content):
                raise ValueError('unsupported user content')
            if any(p != {'provenance': {'type': 'user'}} for p in provenance):
                raise ValueError('unsupported or delegated provenance')
            text = '\n'.join(c['text'] for c in content)
            # Defense against older delegation wrappers mislabeled as user text.
            if any(marker in text for marker in ('<codex_delegation', 'Message Type: NEW_TASK', 'Message Type: MESSAGE', 'Message Type: FINAL_ANSWER')):
                raise ValueError('delegation envelope')
            found.append(Evidence(session, turn, payload.get('id'), value.get('timestamp', ''), digest(text), number, text))
    matching = [item for item in found if item.sha256 == expected]
    if (meta is None or len(matching) != 1 or not matching[0].text.strip()
            or (len(found) != 1 and not allow_steered_turn)
            or matching[0] != found[-1]):
        raise ValueError('missing, ambiguous, or changed user evidence')
    return matching[0]
