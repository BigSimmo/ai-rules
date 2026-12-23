"""Offline save-only and budget boundary. No network, credentials or model calls."""
import datetime as dt
import hashlib
import json
import os
import pathlib
import re
import sqlite3
import unicodedata
import uuid

SCOPES = frozenset({'josh_preferences', 'codex_continuity', 'psychsift_engineering',
                    'wardflow_design', 'caring_contacts_engineering', 'communication_engineering'})
RESERVATION_MICRO_USD = 50_000  # USD0.05; deliberately conservative, not invoiced cost
DAY_CAP_MICRO_USD = 2_000_000
MONTH_CAP_MICRO_USD = 20_000_000  # Maximum approved ceiling, never a per-client budget.

UNICODE_PUNCT_MAP = str.maketrans({
    '\u2014': '--',
    '\u2013': '-',
    '\u2212': '-',
    '\u2018': "'",
    '\u2019': "'",
    '\u201c': '"',
    '\u201d': '"',
    '\u2026': '...',
    '\u2192': '->',
    '\u2190': '<-',
    '\u2194': '<->',
    '\u00d7': 'x',
    '\u2022': '*',
    '\u00a0': ' ',
})


def normalize_ascii(text):
    if not isinstance(text, str):
        return text
    mapped = text.translate(UNICODE_PUNCT_MAP)
    if mapped.isascii():
        return mapped
    return unicodedata.normalize('NFKD', mapped).encode('ascii', 'ignore').decode('ascii')


def normalize_topic(topic):
    if not isinstance(topic, str) or not topic.strip():
        return topic
    cleaned = re.sub(r'[^a-z0-9_-]+', '-', normalize_ascii(topic).strip().lower()).strip('-_')
    if cleaned and not cleaned[0].isalnum():
        cleaned = 'n-' + cleaned
    return cleaned[:80]


def checked_text(text, *, max_chars=None):
    """Shared lexical tripwire, not semantic privacy certification."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError('Use a concise nonempty Unicode summary')
    if max_chars is not None and len(text) > max_chars:
        raise ValueError(f'Text exceeds {max_chars} character operation bound')
    text = unicodedata.normalize('NFC', text)
    if any(unicodedata.category(c) in {'Cc', 'Cf', 'Cs'} and c not in '\n\t' for c in text):
        raise ValueError('Control or hidden formatting characters rejected')
    privacy_check(text)
    return text


_PATIENT_FILTER_MOD = None
_FILTER_SWITCHES_MOD = None
_FILTER_SWITCHES_LOADED = False


def _is_filter_enabled(name, default=True):
    global _FILTER_SWITCHES_MOD, _FILTER_SWITCHES_LOADED
    if not _FILTER_SWITCHES_LOADED:
        _FILTER_SWITCHES_LOADED = True
        import importlib.util
        here = pathlib.Path(__file__).resolve()
        candidates = [
            here.parent / 'filter_switches.py',
            here.parents[2] / 'shared-safety' / 'filter_switches.py',
            pathlib.Path.home() / 'ai-rules' / 'shared-safety' / 'filter_switches.py',
        ]
        path = next((c for c in candidates if c.is_file()), None)
        if path is not None:
            try:
                spec = importlib.util.spec_from_file_location('ai_rules_filter_switches_curated', str(path))
                if spec and spec.loader:
                    mod = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(mod)
                    _FILTER_SWITCHES_MOD = mod
            except Exception:
                pass
    if _FILTER_SWITCHES_MOD is None:
        return default
    try:
        return bool(_FILTER_SWITCHES_MOD.is_filter_enabled(name, fallback=default))
    except Exception:
        return default


def _patient_filter():
    # The installed runtime lives in LocalNotes/BasicMemory, not in the checkout, so look for the canonical ai-rules
    # filter beside this file, two folders up (source checkout), then in the fixed ai-rules locations.
    # Fails closed: no filter found refuses every save.
    global _PATIENT_FILTER_MOD
    if _PATIENT_FILTER_MOD is None:
        import importlib.util
        here = pathlib.Path(__file__).resolve()
        candidates = [here.parent / 'patient_filter.py', here.parents[2] / 'patient_filter.py',
                      pathlib.Path(r'C:\Users\joshs\ai-rules\patient_filter.py'), pathlib.Path.home() / 'ai-rules' / 'patient_filter.py']
        path = next((c for c in candidates if c.is_file()), None)
        spec = importlib.util.spec_from_file_location('ai_rules_patient_filter_curated', str(path)) if path else None
        if not spec or not spec.loader:
            raise PermissionError('patient_filter.py not found; curated memory saves are refused')
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _PATIENT_FILTER_MOD = mod
    return _PATIENT_FILTER_MOD


def candidate(arguments):
    required = {'namespace', 'topic_key', 'content', 'checked_nonclinical'}
    if not isinstance(arguments, dict) or set(arguments) != required:
        raise ValueError('Only the four declared save fields are accepted; action/forget is unavailable')
    if arguments['namespace'] not in SCOPES:
        raise ValueError('An approved explicit project namespace is required')
    checked_text(arguments['topic_key'], max_chars=240)
    topic = normalize_topic(arguments['topic_key'])
    content = checked_text(arguments['content'], max_chars=4096)
    if not isinstance(topic, str) or not re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,79}', topic):
        raise ValueError('Invalid stable topic key')
    if arguments['checked_nonclinical'] is not True:
        raise ValueError('A checked nonclinical curation assertion is required')
    if not isinstance(content, str) or not content.strip():
        raise ValueError('Use a concise nonempty Unicode summary')
    # Merged-PR audit item 5 (Josh, 11 Dec 2026): the one shared patient rule. A UMRN/MRN number next to a likely
    # patient name is masked before saving; if masking cannot clear it, nothing is saved.
    # Always called: memory_patient_filter only turns off the name and number part inside the shared filter. Secrets,
    # card, bank and ID numbers are still refused there (outbound_secret_filter is a hard line).
    pf = _patient_filter()
    try:
        masked = pf.redact_object_patient_data(content, switch_state=(_is_filter_enabled('memory_patient_filter', True), True))
    except TypeError:  # an older shared filter without switches: the full check runs
        masked = pf.redact_object_patient_data(content)
    if masked['blocked']:
        raise ValueError('Patient details (a UMRN/MRN with a name) could not be masked; do not save it')
    content = masked['value']
    body = f'Topic key: {topic}\n{content}'
    if len(body.encode('utf-8')) > 4096:
        raise ValueError('Summary exceeds the 4096 UTF-8 byte spending bound; shorten it without truncation')
    if any(unicodedata.category(c) in {'Cc', 'Cf'} and c not in '\n\t' for c in body):
        raise ValueError('Control or hidden formatting characters rejected')
    # These are additional tripwires, not a semantic privacy or clinical classifier.
    # The secret check is a hard line (outbound_secret_filter): always on, never read from the switch file.
    if re.search(r'(?i)(?:\b(?:bearer\s+\S+|api[_ -]?key\s*[:=]|password\s*[:=])|-----BEGIN .*PRIVATE KEY)', body):
        raise ValueError('Potential sensitive content; do not save it')
    privacy_check(body)
    return arguments['namespace'], topic, body, hashlib.sha256(body.encode('utf-8')).hexdigest()


def privacy_check(text):
    # Always runs: the secret check is a hard line (outbound_secret_filter) and no switch turns it off.
    # Defence in depth after agent curation; deliberately not a semantic classifier.
    # Josh, 19 Dec 2026 (guard strip): fewer false positives. The "user:/assistant:/system:" role marker, "ignore instructions" and
    # "do not save" patterns are gone, and a password/secret/token keyword only counts with ":" or "=" after it or when followed by
    # something shaped like a real token. Patient details are checked above (assert_no_patient_data); real secrets stay blocked.
    keyword = r'(?i)\b(?:password|passwd|secret|api[_ -]?key|access[_ -]?token|authorization|bearer)'
    patterns = [keyword + r'\s*[:=]\s*\S+',
                keyword + r'\s+(?=[A-Za-z0-9._~+/=-]{20,}(?:\s|$))(?=\S*\d)(?=\S*[A-Za-z])\S+',
                r'(?i)(?:sm_|sk-|ghp_|github_pat_|xox[baprs]-)[A-Za-z0-9_-]{12,}',
                r'-----BEGIN .*PRIVATE KEY',
                # Owner's own contact details are allowed (Josh, 26 Oct 2026); secrets stay blocked; clinical content allowed (Josh, 17 Nov 2026).
                r'(?i)https?://[^\s]*[?&](?:token|key|secret|password)=']
    if any(re.search(p, text) for p in patterns):
        raise ValueError('Potential secret; no upload')


class Budget:
    """Atomic, conservative reservations across local processes; never refunds unknown usage."""
    def __init__(self, path, approval, clock=None):
        self.validate_approval(approval)
        if self.provider_credit_limit_only(approval):
            # Owner-approved: provider credits are the only spending limit; reservations still metered.
            self.month_cap_micro_usd = self.day_cap_micro_usd = None
        else:
            # Legacy/missing allocation retains the original USD5, never silently USD20.
            self.month_cap_micro_usd = approval.get('month_cap_usd', 5) * 1_000_000
            self.day_cap_micro_usd = round(approval.get('day_cap_usd', .5) * 1_000_000)
        self.clock = clock or (lambda: dt.datetime.now(dt.timezone.utc))
        path = pathlib.Path(path).resolve()
        if not path.is_file():
            raise PermissionError('Provisioned budget ledger missing; automatic recreation is forbidden')
        self.db = sqlite3.connect(path.as_uri() + '?mode=rw', uri=True, timeout=5, isolation_level=None)
        try:
            identity = self.db.execute('SELECT ledger_id FROM budget_identity WHERE singleton=1').fetchone()
            if (self.db.execute('PRAGMA user_version').fetchone()[0] != 1
                    or not identity or identity[0] != approval['ledger_id']):
                raise PermissionError('Budget ledger identity/schema differs from the approved provisioning')
            # Same canonical ledger, new operation type. Existing reservations are never repriced/refunded.
            self.db.execute('CREATE TABLE IF NOT EXISTS read_reservations('
                            'id TEXT PRIMARY KEY,utc_day TEXT NOT NULL,utc_month TEXT NOT NULL,'
                            'namespace TEXT NOT NULL,query_hash TEXT NOT NULL,'
                            'reserved_micro_usd INTEGER NOT NULL CHECK(reserved_micro_usd=10),state TEXT NOT NULL)')
        except BaseException:
            self.db.close()
            raise

    @staticmethod
    def validate_approval(approval):
        if (not isinstance(approval, dict) or approval.get('enabled') is not True
                or approval.get('authority') != 'explicit-human-standing-exception'
                or not isinstance(approval.get('approval_reference'), str)
                or not approval['approval_reference'].strip()
                or not isinstance(approval.get('ledger_id'), str) or not approval['ledger_id'].strip()):
            raise PermissionError('No approved standing memory spending exception is installed')
        if approval.get('provider_credit_limit_only') is True:
            reference = approval.get('provider_credit_limit_approval_reference')
            if (not isinstance(reference, str) or not reference.strip()
                    or approval.get('day_cap_usd') is not None or approval.get('month_cap_usd') is not None):
                raise PermissionError('Provider-credit-only spending needs an approval reference and no local caps')
            return
        daily = approval.get('day_cap_usd', .5)
        if type(daily) not in (int,float) or not .05 <= daily <= 2:
            raise PermissionError('Daily allocation exceeds the explicitly approved USD2 ceiling')
        monthly = approval.get('month_cap_usd', 5)
        if type(monthly) is not int or not 1 <= monthly <= MONTH_CAP_MICRO_USD // 1_000_000:
            raise PermissionError('Monthly allocation must be whole USD1-20 within the approved ceiling')

    @staticmethod
    def provider_credit_limit_only(approval):
        return isinstance(approval, dict) and approval.get('provider_credit_limit_only') is True

    def over_cap(self, cap, used, extra):
        return cap is not None and used + extra > cap

    @classmethod
    def provision(cls, path, approval):
        """Explicit setup only; refuses both replacement and automatic ledger recovery."""
        cls.validate_approval(approval)
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.close(descriptor)
        db = sqlite3.connect(path, timeout=5, isolation_level=None)
        try:
            cls.create_schema(db)
            db.execute('INSERT INTO budget_identity VALUES(1,?)', (approval['ledger_id'],))
            db.execute('PRAGMA user_version=1')
        finally:
            db.close()

    @staticmethod
    def create_schema(db):
        db.execute('CREATE TABLE budget_identity(singleton INTEGER PRIMARY KEY CHECK(singleton=1),ledger_id TEXT NOT NULL)')
        db.execute('CREATE TABLE reservations('
                        'id TEXT PRIMARY KEY, utc_day TEXT NOT NULL, utc_month TEXT NOT NULL,'
                        'namespace TEXT NOT NULL, topic TEXT NOT NULL, body_hash TEXT NOT NULL,'
                        'reserved_micro_usd INTEGER NOT NULL CHECK(reserved_micro_usd=50000),'
                        'state TEXT NOT NULL, source_id TEXT, result_state TEXT)')
        db.execute('CREATE INDEX reservations_day ON reservations(utc_day)')
        db.execute('CREATE INDEX reservations_month ON reservations(utc_month)')
        db.execute('CREATE INDEX reservations_note '
                        'ON reservations(namespace,topic,body_hash)')

    def reserve(self, namespace, topic, body_hash):
        now = self.clock().astimezone(dt.timezone.utc)
        day, month = now.strftime('%Y-%m-%d'), now.strftime('%Y-%m')
        self.db.execute('BEGIN IMMEDIATE')
        try:
            prior = self.db.execute('SELECT id,state,source_id,result_state FROM reservations '
                                    'WHERE namespace=? AND topic=? AND body_hash=? '
                                    'ORDER BY rowid DESC LIMIT 1', (namespace, topic, body_hash)).fetchone()
            if prior:
                # Ambiguous delivery stays ambiguous. Never automatically repeat a mutation.
                self.db.execute('COMMIT')
                return {'duplicate': True, 'reservation_id': prior[0], 'state': prior[1],
                        'source_id': prior[2], 'result_state': prior[3]}
            daily = self.db.execute('SELECT COALESCE(SUM(reserved_micro_usd),0) FROM reservations '
                                    'WHERE utc_day=?', (day,)).fetchone()[0]
            monthly = self.db.execute('SELECT COALESCE(SUM(reserved_micro_usd),0) FROM reservations '
                                      'WHERE utc_month=?', (month,)).fetchone()[0]
            daily += self.db.execute('SELECT COALESCE(SUM(reserved_micro_usd),0) FROM read_reservations WHERE utc_day=?',(day,)).fetchone()[0]
            monthly += self.db.execute('SELECT COALESCE(SUM(reserved_micro_usd),0) FROM read_reservations WHERE utc_month=?',(month,)).fetchone()[0]
            if self.over_cap(self.day_cap_micro_usd, daily, RESERVATION_MICRO_USD):
                raise PermissionError('Daily reserved budget exhausted; do not retry through another route')
            if self.over_cap(self.month_cap_micro_usd, monthly, RESERVATION_MICRO_USD):
                raise PermissionError('Monthly reserved budget exhausted; do not retry through another route')
            ident = str(uuid.uuid4())
            self.db.execute('INSERT INTO reservations VALUES(?,?,?,?,?,?,?,\'reserved\',NULL,NULL)',
                            (ident, day, month, namespace, topic, body_hash, RESERVATION_MICRO_USD))
            self.db.execute('COMMIT')
            return {'duplicate': False, 'reservation_id': ident, 'state': 'reserved'}
        except BaseException:
            self.db.execute('ROLLBACK')
            raise

    def finish(self, ident, state, source_id=None, result_state=None):
        assert state in {'verified_source', 'acknowledged_queued', 'accepted_unverified', 'delivery_unknown', 'ingestion_failed'}
        self.db.execute('UPDATE reservations SET state=?,source_id=?,result_state=? '
                        'WHERE id=? AND state IN (\'reserved\',\'acknowledged_queued\')', (state, source_id, result_state, ident))

    def reserve_read(self, namespace, query_hash):
        # One plain query is USD0.000005 at the verified rate; reserve twice that.
        # No rewriting, reranking, model, or ingestion is permitted in this operation.
        now=self.clock().astimezone(dt.timezone.utc)
        day,month=now.strftime('%Y-%m-%d'),now.strftime('%Y-%m')
        self.db.execute('BEGIN IMMEDIATE')
        try:
            daily=monthly=0
            for table in ('reservations','read_reservations'):
                daily+=self.db.execute(f'SELECT COALESCE(SUM(reserved_micro_usd),0) FROM {table} WHERE utc_day=?',(day,)).fetchone()[0]
                monthly+=self.db.execute(f'SELECT COALESCE(SUM(reserved_micro_usd),0) FROM {table} WHERE utc_month=?',(month,)).fetchone()[0]
            if self.over_cap(self.day_cap_micro_usd,daily,10):raise PermissionError('Daily reserved budget exhausted; no query sent')
            if self.over_cap(self.month_cap_micro_usd,monthly,10):raise PermissionError('Monthly reserved budget exhausted; no query sent')
            ident=str(uuid.uuid4())
            self.db.execute('INSERT INTO read_reservations VALUES(?,?,?,?,?,10,\'reserved\')',(ident,day,month,namespace,query_hash))
            self.db.execute('COMMIT')
            return {'reservation_id':ident,'reserved_usd':0.00001}
        except BaseException:
            self.db.execute('ROLLBACK');raise

    def finish_read(self, ident, state):
        self.db.execute('UPDATE read_reservations SET state=? WHERE id=? AND state=\'reserved\'',(state,ident))


def save(arguments, budget, backend):
    namespace, topic, body, digest = candidate(arguments)
    if hasattr(backend, 'remaining'):backend.remaining()
    reservation = budget.reserve(namespace, topic, digest)
    if reservation['duplicate']:
        return {**reservation, 'namespace': namespace, 'body_sha256': digest,
                'new_remote_calls': 0, 'note': 'Existing receipt; ambiguous results are not retried'}
    ident = reservation['reservation_id']
    try:
        result = backend(namespace, body)
        # Backend may expose only the supported exact save and same-source readback sequence.
        if (result.get('namespace') != namespace or not isinstance(result.get('source_id'), str)
                or not result['source_id']):
            raise ValueError('Unverified destination or save receipt')
        returned = result.get('content')
        source_status = result.get('source_status')
        if source_status == 'failed':
            state = 'ingestion_failed'
        elif returned is None:
            state = 'acknowledged_queued'
        elif returned == body and result.get('content_truncated') is False:
            state = 'verified_source'
        else:
            # The POST is acknowledged even when readback is inconsistent.
            # Preserve its ID and reservation; never reinterpret as unsent.
            state = 'accepted_unverified'
            source_status = 'accepted_readback_mismatch'
            result = {**result, 'dreaming_status': None, 'extracted_entry_count': 0}
        budget.finish(ident, state, result['source_id'], source_status)
        return {'namespace': namespace, 'source_id': result['source_id'], 'state': state,
                'body_sha256': digest, 'reservation_id': ident,
                'reserved_usd': RESERVATION_MICRO_USD / 1_000_000,
                'source_status': source_status,
                'stored_content_verified': returned == body and result.get('content_truncated') is False,
                'dreaming_status': result.get('dreaming_status'),
                'extracted_entry_count': result.get('extracted_entry_count', 0),
                'extracted_memory_verified': bool(result.get('extracted_entry_count', 0) > 0),
                'semantic_recall_verified': False}
    except Exception:
        budget.finish(ident, 'delivery_unknown')
        # Never expose raw provider errors, payloads, credentials or transport stderr.
        raise RuntimeError('Delivery unknown or readback failed; no automatic retry; reservation retained') from None
