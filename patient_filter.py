"""Shared zero-dependency two-tier patient data filter (Phase A4, S1a-calibrated).

Canonical spec: ./sensitive-patterns.json (v2.0.0). Fails closed to embedded v2 spec
if the JSON file is missing or corrupt. Semantics match ./patient-filter.mjs.
"""
from __future__ import annotations

import copy
import json
import pathlib
import re
from typing import Any

DEFAULT_SPEC_PATH = pathlib.Path(__file__).resolve().with_name('sensitive-patterns.json')

_EMBEDDED_FALLBACK_WA_ROUTING: dict[str, Any] = {
    'wa_health_email_regex': r'@(?:[\w-]+\.)*health\.wa\.gov\.au\b',
    'wa_health_domain_regex': r'(?:^|[^\w.-])(?:[\w-]+\.)*health\.wa\.gov\.au\b',
    'wa_health_exchange_dn_regex': r'/o=(?:HealthWA|[A-Za-z0-9_-]+)\b',
    'blocked_send_domains': ['agentmail.to'],
    'wa_health_prohibited_recipients_regex': (
        r'(?:^|[\s<,;"\'])([a-z0-9._%+-]*(?:servicedesk|helpdesk|it\.support|ict|hss|privacy|'
        r'foi|infogov|governance|postmaster|mailadmin|exchange|cybersecurity|security|'
        r'records\.management)[a-z0-9._%+-]*@(?:[\w-]+\.)*(?:health\.wa|wa)\.gov\.au)\b'
    ),
}

_EMBEDDED_FALLBACK_SPEC: dict[str, Any] = {
    'schema_version': '2.0.0',
    's1a_umrn_slot': {
        's1a_calibrated': True,
        'umrn_regex': r'\b(?:UMRN\s*(?:no\.?|number|#)?\s*[:#-]?\s*)?[A-Z]\d{7}\b',
        'umrn_flags': 'i',
        'labelled_umrn_regex': r'\b(?:UMRN|MRN|URN)\s*(?:no\.?|number|#)?\s*[:#-]?\s*[A-Z]?\d{6,8}\b',
        'labelled_umrn_flags': 'i',
        'patient_name_regex': (
            r"(?:\b(?:[Pp]atient|PATIENT|[Pp]t|PT)\s+[A-Z][a-z'’-]{1,24}(?:\s+[A-Z][a-z'’-]{1,24}){1,2}\b|\b(?:[Pp]atient|PATIENT|[Pp]t|PT|[Nn]ame|NAME|[Cc]lient|CLIENT|[Ss]urname|SURNAME|"
            r"[Gg]iven\s+[Nn]ame|GIVEN\s+NAME|[Rr]e|RE)\s*[:#-]\s*[A-Z][a-z'’-]{1,24}"
            r"(?:\s+[A-Z][a-z'’-]{1,24}){1,2}\b|\b(?!(?:CRP|ECG|EEG|EMG|FBC|CBC|LFT|TSH|ANC|WBC|WCC|RBC|ESR|CK|BNP|INR|BMI|GFR|AST|ALT|GGT|LDH|PSA|CT|MRI|PET|MHA|ECT|TMS|NMS|DVT|PE|MI|AF|OSA|COPD|CKD|AKI|UTI|ICU|ED|GP|IV|IM|PO|SC|PRN|BD|TDS|QID|OD|BP|HR|RR|ULN|GCS|UEC|WA|AU|UK|US|USA|NSW|VIC|QLD|SA|NT|ACT|TAS|SOP|PBS|TGA|RANZCP|NMHS|EMHS|SMHS|WACHS|CAHS|RPH|FSH|SCGH|KEMH|PCH|AKG)\s*,\s*(?:Echo|Echocardiogram|Troponin|Baseline|Weekly|Monthly|Daily|Repeat|Monitor|Monitoring|Check|Review|Start|Stop|Table|Figure|Appendix|Section|Form|Clozapine|Lithium|Olanzapine|Risperidone|Quetiapine|Haloperidol|Sodium|Potassium|Glucose|Creatinine|Magnesium|Prolactin|Neutrophils|Platelets|Lipids|Thyroid|Renal|Liver|Blood|Pulse|Temp|Temperature|Weight|Height|Oral|Chest|Urine|Serum|Fasting|Metabolic|Physical|Vital)\b)[A-Z]{2,20},\s*[A-Z][a-z'’-]{1,20}\b)"
        ),
        'patient_name_flags': '',
        'proximity_chars': 240,
        'require_both_in_read_tier': True,
    },
    'read_tier': {
        'mode': 'umrn_and_name_only',
        'blanket_wa_health_block': False,
        'uses_s1a_slot': True,
    },
    'store_send_tier': {
        'inherits_read_tier': True,
        'blanket_wa_health_block': False,
        'patterns': [
            {
                'id': 'labelled_umrn_mrn',
                'regex': r'\b(?:UMRN|MRN|URN)\s*(?:no\.?|number|#)?\s*[:#-]?\s*(?:[A-Z][\s-]?)?(?:\d[\s-]?){4,9}\d\b',
                'flags': 'i',
            },
            {
                'id': 'medicare_number',
                'regex': (
                    r'\b(?:medicare(?:\s*(?:no\.?|num|number|#|id|card))?\s*[:#-]?\s*)?'
                    r'[2-6]\d{3}[\s-]?\d{5}[\s-]?\d(?:[\s/-]?\d)?\b'
                ),
                'flags': 'i',
                'require_keyword_context': r'\bmedicare\b',
            },
            {
                'id': 'ihi_number',
                'regex': r'\b(?:IHI\s*(?:no\.?|number|#)?\s*[:#-]?\s*)?800360(?:[\s-]?\d{4}){2}[\s-]?\d{2}\b',
                'flags': 'i',
            },
            {
                'id': 'ndis_id',
                'regex': r'\bNDIS\s*(?:participant\s*)?(?:no\.?|number|id|#)?\s*[:#-]?\s*\d{9}\b',
                'flags': 'i',
            },
            {
                'id': 'dva_id',
                'regex': r'\bDVA\s*(?:(?:file|card)\s*)?(?:no\.?|number|id|#)?\s*[:#-]?\s*[A-Z]{1,2}\d{5,8}[A-Z]?\b',
                'flags': 'i',
            },
            {
                'id': 'mha_patient_id',
                'regex': (
                    r'\b(?:MHA\s*(?:order\s+ref|order\s+no\.?|order\s+number|id|no\.?|number|order|ref)'
                    r'\s*[:#-]?\s*[A-Z0-9-]{4,14}|Form\s+(?:1[A-D]|2|3[A-D]|4[A-B]|5[A-B]|6[A-D]|'
                    r'7[A-D]|8[A-B]|9|10[A-B]|11[A-B])\b[^\n]{0,80}\b(?:UMRN|DOB|patient\s*name|surname)\b)'
                ),
                'flags': 'i',
            },
        ],
        'cooccurrence_rules': [
            {
                'id': 'name_plus_dob',
                'a_regex': (
                    r"(?:\b(?:[Pp]atient\s+[Nn]ame|PATIENT\s+NAME|[Pp]t\s+[Nn]ame|PT\s+NAME|"
                    r"[Cc]lient\s+[Nn]ame|CLIENT\s+NAME|[Ss]urname|SURNAME|[Gg]iven\s+[Nn]ame|GIVEN\s+NAME)"
                    r"\s*[:#-]\s*[A-Z][a-z'’-]{1,24}(?:\s+[A-Z][a-z'’-]{1,24}){0,2}\b|"
                    r"\b(?:[Pp]atient|PATIENT|[Pp]t|PT|[Nn]ame|NAME|[Cc]lient|CLIENT|[Rr]e|RE)"
                    r"\s*[:#-]\s*[A-Z][a-z'’-]{1,24}(?:\s+[A-Z][a-z'’-]{1,24}){1,2}\b|"
                    r"\b(?!(?:CRP|ECG|EEG|EMG|FBC|CBC|LFT|TSH|ANC|WBC|WCC|RBC|ESR|CK|BNP|INR|BMI|GFR|AST|ALT|GGT|LDH|PSA|CT|MRI|PET|MHA|ECT|TMS|NMS|DVT|PE|MI|AF|OSA|COPD|CKD|AKI|UTI|ICU|ED|GP|IV|IM|PO|SC|PRN|BD|TDS|QID|OD|BP|HR|RR|ULN|GCS|UEC|WA|AU|UK|US|USA|NSW|VIC|QLD|SA|NT|ACT|TAS|SOP|PBS|TGA|RANZCP|NMHS|EMHS|SMHS|WACHS|CAHS|RPH|FSH|SCGH|KEMH|PCH|AKG)\s*,\s*(?:Echo|Echocardiogram|Troponin|Baseline|Weekly|Monthly|Daily|Repeat|Monitor|Monitoring|Check|Review|Start|Stop|Table|Figure|Appendix|Section|Form|Clozapine|Lithium|Olanzapine|Risperidone|Quetiapine|Haloperidol|Sodium|Potassium|Glucose|Creatinine|Magnesium|Prolactin|Neutrophils|Platelets|Lipids|Thyroid|Renal|Liver|Blood|Pulse|Temp|Temperature|Weight|Height|Oral|Chest|Urine|Serum|Fasting|Metabolic|Physical|Vital)\b)[A-Z]{2,20},\s*[A-Z][a-z'’-]{1,20}\b)"
                ),
                'a_flags': '',
                'b_regex': (
                    r'\b(?:DOB|D\.O\.B\.?|date\s+of\s+birth)\s*[:#-]?\s*'
                    r'(?:\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}|\d{4}-\d{2}-\d{2}|'
                    r'\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{2,4})\b'
                ),
                'b_flags': 'i',
                'proximity_chars': 240,
            },
            {
                'id': 'name_plus_clinical_detail',
                'a_regex': (
                    r"(?:\b(?:[Pp]atient\s+[Nn]ame|PATIENT\s+NAME|[Pp]t\s+[Nn]ame|PT\s+NAME|"
                    r"[Cc]lient\s+[Nn]ame|CLIENT\s+NAME|[Ss]urname|SURNAME|[Gg]iven\s+[Nn]ame|GIVEN\s+NAME)"
                    r"\s*[:#-]\s*[A-Z][a-z'’-]{1,24}(?:\s+[A-Z][a-z'’-]{1,24}){0,2}\b|"
                    r"\b(?:[Pp]atient|PATIENT|[Pp]t|PT|[Nn]ame|NAME|[Cc]lient|CLIENT|[Rr]e|RE)"
                    r"\s*[:#-]\s*[A-Z][a-z'’-]{1,24}(?:\s+[A-Z][a-z'’-]{1,24}){1,2}\b|"
                    r"\b(?!(?:CRP|ECG|EEG|EMG|FBC|CBC|LFT|TSH|ANC|WBC|WCC|RBC|ESR|CK|BNP|INR|BMI|GFR|AST|ALT|GGT|LDH|PSA|CT|MRI|PET|MHA|ECT|TMS|NMS|DVT|PE|MI|AF|OSA|COPD|CKD|AKI|UTI|ICU|ED|GP|IV|IM|PO|SC|PRN|BD|TDS|QID|OD|BP|HR|RR|ULN|GCS|UEC|WA|AU|UK|US|USA|NSW|VIC|QLD|SA|NT|ACT|TAS|SOP|PBS|TGA|RANZCP|NMHS|EMHS|SMHS|WACHS|CAHS|RPH|FSH|SCGH|KEMH|PCH|AKG)\s*,\s*(?:Echo|Echocardiogram|Troponin|Baseline|Weekly|Monthly|Daily|Repeat|Monitor|Monitoring|Check|Review|Start|Stop|Table|Figure|Appendix|Section|Form|Clozapine|Lithium|Olanzapine|Risperidone|Quetiapine|Haloperidol|Sodium|Potassium|Glucose|Creatinine|Magnesium|Prolactin|Neutrophils|Platelets|Lipids|Thyroid|Renal|Liver|Blood|Pulse|Temp|Temperature|Weight|Height|Oral|Chest|Urine|Serum|Fasting|Metabolic|Physical|Vital)\b)[A-Z]{2,20},\s*[A-Z][a-z'’-]{1,20}\b)"
                ),
                'a_flags': '',
                'b_regex': (
                    r'\b(?:diagnos(?:is|ed)|schizophrenia|bipolar|psychosis|suicid(?:al|e)|involuntary|'
                    r'inpatient|admitted|discharged|prescribed|clozapine|lithium|olanzapine|risperidone|'
                    r'depot|MSE|mental\s+state\s+exam|risk\s+assessment|triage\s+note|'
                    r'discharge\s+summary|referral\s+letter|ward\b|chart\b)\b'
                ),
                'b_flags': 'i',
                'proximity_chars': 240,
            },
            {
                'id': 'dob_plus_clinical_detail',
                'a_regex': (
                    r'\b(?:DOB|D\.O\.B\.?|date\s+of\s+birth)\s*[:#-]?\s*'
                    r'(?:\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}|\d{4}-\d{2}-\d{2}|'
                    r'\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{2,4})\b'
                ),
                'a_flags': 'i',
                'b_regex': (
                    r'\b(?:diagnos(?:is|ed)|schizophrenia|bipolar|psychosis|suicid(?:al|e)|involuntary|'
                    r'inpatient|admitted|discharged|prescribed|clozapine|lithium|olanzapine|risperidone|'
                    r'depot|MSE|mental\s+state\s+exam|risk\s+assessment|triage\s+note|'
                    r'discharge\s+summary|referral\s+letter|ward\b|chart\b)\b'
                ),
                'b_flags': 'i',
                'proximity_chars': 240,
            },
            {
                'id': 'lowercase_name_plus_umrn',
                'a_regex': (
                    r"\b(?:[Pp]atient(?:\s*[Nn]ame)?|PATIENT(?:\s*NAME)?|[Pp]t|PT|name|[Ss]urname|SURNAME|[Gg]iven\s+[Nn]ame|GIVEN\s+NAME)\s*[:#]+\s*"
                    "[a-z\u00c0-\u024f][a-z\u00c0-\u024f'’-]{1,24}\\s+[A-Za-z\u00c0-\u024f][a-z\u00c0-\u024f'’-]{1,24}(?:\\s+[A-Za-z\u00c0-\u024f][a-z\u00c0-\u024f'’-]{1,24})?\\b"
                ),
                'a_flags': '',
                'b_regex': (
                    r'\b(?:UMRN|MRN|URN)?\s*(?:no\.?|number|#)?\s*[:#-]?\s*[A-Z]\d{7}\b'
                    r'|\b(?:UMRN|MRN|URN)\s*(?:no\.?|number|#)?\s*[:#-]?\s*[A-Z]?\d{6,8}\b'
                ),
                'b_flags': 'i',
                'proximity_chars': 240,
            },
        ],
    },
}

_EXPLICIT_CLINICAL_KEY_RE = re.compile(
    r'^(?:patient(?:_?name)?|name|surname|given_?name|client|pt|umrn|mrn|urn|dob|date_?of_?birth|'
    r'medicare(?:_?number)?|ihi|ndis|dva|mha(?:_?(?:ref|order|id|no|number))?)$',
    re.IGNORECASE,
)


def _format_clinical_leaf(key_path: list[str], key: str, value: str) -> str:
    if not key or not _EXPLICIT_CLINICAL_KEY_RE.match(key):
        return value
    label = '.'.join(str(part).replace('_', ' ') for part in key_path)
    return f'{label}: {value}'

_CHUNK_SIZE = 65536
_CHUNK_OVERLAP = 512

_default_spec_cache: dict[str, Any] | None = None
_compiled_cache: dict[int, tuple[dict[str, Any], dict[str, Any]]] = {}


def _clone_fallback_spec() -> dict[str, Any]:
    spec = copy.deepcopy(_EMBEDDED_FALLBACK_SPEC)
    spec['degraded'] = True
    return spec


def _is_valid_patient_spec(obj: Any) -> bool:
    return (
        isinstance(obj, dict)
        and isinstance(obj.get('s1a_umrn_slot'), dict)
        and isinstance(obj.get('read_tier'), dict)
        and isinstance(obj.get('store_send_tier'), dict)
    )


def load_patient_spec(spec_path: pathlib.Path | str | None = None) -> dict[str, Any]:
    global _default_spec_cache
    is_default = spec_path is None
    if is_default and _default_spec_cache is not None:
        return _default_spec_cache
    target = DEFAULT_SPEC_PATH if spec_path is None else pathlib.Path(spec_path)
    try:
        raw = target.read_text(encoding='utf-8-sig')
        parsed = json.loads(raw)
        pf = parsed.get('patient_filter') if isinstance(parsed, dict) else None
        if not _is_valid_patient_spec(pf):
            fb = _clone_fallback_spec()
            if is_default:
                _default_spec_cache = fb
            return fb
        spec = dict(pf)
        spec['degraded'] = False
        if is_default:
            _default_spec_cache = spec
        return spec
    except Exception:
        fb = _clone_fallback_spec()
        if is_default:
            _default_spec_cache = fb
        return fb


def load_wa_health_routing_spec(spec_path: pathlib.Path | str | None = None) -> dict[str, Any]:
    target = DEFAULT_SPEC_PATH if spec_path is None else pathlib.Path(spec_path)
    try:
        raw = target.read_text(encoding='utf-8-sig')
        parsed = json.loads(raw)
        routing = parsed.get('wa_health_routing_and_send') if isinstance(parsed, dict) else None
        if isinstance(routing, dict) and isinstance(routing.get('wa_health_prohibited_recipients_regex'), str):
            out = dict(routing)
            out['degraded'] = False
            return out
    except Exception:
        pass
    out = copy.deepcopy(_EMBEDDED_FALLBACK_WA_ROUTING)
    out['degraded'] = True
    return out


def _compile_regex(pattern: str, flags_str: str = '') -> re.Pattern[str]:
    flags = 0
    if 'i' in (flags_str or '').lower():
        flags |= re.IGNORECASE
    if 'm' in (flags_str or '').lower():
        flags |= re.MULTILINE
    if 's' in (flags_str or '').lower():
        flags |= re.DOTALL
    return re.compile(pattern, flags)


def _compile_spec(spec: dict[str, Any]) -> dict[str, Any]:
    key = id(spec)
    cached = _compiled_cache.get(key)
    if cached is not None and cached[0] is spec:
        return cached[1]
    slot = spec.get('s1a_umrn_slot') or _EMBEDDED_FALLBACK_SPEC['s1a_umrn_slot']
    store = spec.get('store_send_tier') or _EMBEDDED_FALLBACK_SPEC['store_send_tier']
    prox = slot.get('proximity_chars', 240)
    compiled = {
        's1a_calibrated': bool(slot.get('s1a_calibrated')),
        'proximity_chars': int(prox) if isinstance(prox, (int, float)) else 240,
        'require_both_in_read_tier': slot.get('require_both_in_read_tier', True) is not False,
        'umrn_re': _compile_regex(slot['umrn_regex'], slot.get('umrn_flags', 'i')),
        'labelled_umrn_re': (
            _compile_regex(slot['labelled_umrn_regex'], slot.get('labelled_umrn_flags', 'i'))
            if slot.get('labelled_umrn_regex')
            else None
        ),
        'patient_name_re': _compile_regex(slot['patient_name_regex'], slot.get('patient_name_flags', '')),
        'inherits_read_tier': store.get('inherits_read_tier', True) is not False,
        'patterns': [
            {
                'id': str(p.get('id') or 'pattern'),
                're': _compile_regex(p['regex'], p.get('flags', 'i')),
                'keyword_re': (
                    re.compile(p['require_keyword_context'], re.IGNORECASE)
                    if p.get('require_keyword_context')
                    else None
                ),
            }
            for p in (store.get('patterns') or [])
            if isinstance(p, dict) and p.get('regex')
        ],
        'cooccurrence_rules': [
            {
                'id': str(r.get('id') or 'cooccurrence'),
                'a_re': _compile_regex(r['a_regex'], r.get('a_flags', '')),
                'b_re': _compile_regex(r['b_regex'], r.get('b_flags', 'i')),
                'proximity_chars': (
                    int(r['proximity_chars'])
                    if isinstance(r.get('proximity_chars'), (int, float))
                    else 240
                ),
            }
            for r in (store.get('cooccurrence_rules') or [])
            if isinstance(r, dict) and r.get('a_regex') and r.get('b_regex')
        ],
    }
    if len(_compiled_cache) > 32:
        _compiled_cache.clear()
    _compiled_cache[key] = (spec, compiled)
    return compiled


def _find_spans(regex: re.Pattern[str] | None, text: str) -> list[tuple[int, int]]:
    if regex is None or not text:
        return []
    return [(m.start(), m.end()) for m in regex.finditer(text) if m.end() > m.start()]


def _span_distance(a: tuple[int, int], b: tuple[int, int]) -> int:
    return max(0, max(a[0] - b[1], b[0] - a[1]))


def _find_proximity_spans(
    spans_a: list[tuple[int, int]],
    spans_b: list[tuple[int, int]],
    max_dist: int,
) -> list[tuple[int, int]]:
    matched: list[tuple[int, int]] = []
    if not spans_a or not spans_b:
        return matched
    for a in spans_a:
        for b in spans_b:
            if _span_distance(a, b) <= max_dist:
                matched.append(a)
                matched.append(b)
    return matched


_PAPERCLIP_ZERO_WIDTH_RE = re.compile(r'[\u200b-\u200f\u202a-\u202e\ufeff]')
_PAPERCLIP_LABELLED_MRN_RE = re.compile(
    r'\b(?:UMRN|MRN|URN)\s*(?:no\.?|number|#)?\s*[:#-]?\s*(?:[A-Z][\s-]?)?(?:\d[\s-]?){4,9}\d\b',
    re.IGNORECASE,
)
_PAPERCLIP_HONORIFIC_NAME_RE = re.compile(
    r"\b(?:Mr|Mrs|Ms|Miss|Mx|Dr|Prof|Master)\.?\s+[A-Za-z][a-z'’-]{1,24}(?:\s+[A-Za-z][a-z'’-]{1,24}){0,2}\b",
    re.IGNORECASE,
)
_PAPERCLIP_LOWERCASE_LABEL_NAME_RE = re.compile(
    r"\b(?:patient(?:\s*name)?|pt|name|surname|given\s+name|client|re|fwd|from|dear|attn)\s*[:#-]+\s*"
    r"[a-z\u00c0-\u024f][a-z\u00c0-\u024f'’-]{1,24}"
    r"(?:\s+[a-z\u00c0-\u024f][a-z\u00c0-\u024f'’-]{1,24}){1,2}\b",
    re.IGNORECASE,
)
_PAPERCLIP_SURNAME_COMMA_RE = re.compile(
    r"\b(?:[A-Z]{2,20}|[A-Z][a-z'’-]{1,20}),\s*[A-Za-z][a-z'’-]{1,20}\b",
)
_PAPERCLIP_CAP_NAME_PAIR_RE = re.compile(
    r"\b(?!(?:Ward\s+Flow|Caring\s+Contacts|Agent\s+Ops|Cloud\s+Paperclip|Paperclip\s+Cloud|Health\s+WA|"
    r"Mental\s+Health|Royal\s+Perth|Fiona\s+Stanley|Sir\s+Charles|King\s+Edward|Perth\s+Children|"
    r"Western\s+Australia|Discharge\s+Summary|Referral\s+Letter|Follow\s+Up|Next\s+Action|"
    r"Claude\s+Code|Hermes\s+Cloud|Hermes\s+Local|Grok\s+Bot|Outlook\s+Drafts|Prompt\s+Vault)\b)"
    r"[A-Z][a-z'’-]{1,24}\s+[A-Z][a-z'’-]{1,24}\b",
)


def _normalize_tier(tier: str) -> str:
    if tier == 'read':
        return 'read'
    if tier == 'paperclip':
        return 'paperclip'
    return 'store_send'


def _normalize_paperclip_variants(text: str) -> list[str]:
    base = text.replace('_', ' ').replace('-', ' ')
    stripped = _PAPERCLIP_ZERO_WIDTH_RE.sub('', base)
    if stripped == base:
        return [base]
    return [stripped, _PAPERCLIP_ZERO_WIDTH_RE.sub(' ', base)]


def _find_paperclip_signals(text: str, c: dict[str, Any]) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
    umrn_spans: list[tuple[int, int]] = []
    name_spans: list[tuple[int, int]] = []
    for norm in _normalize_paperclip_variants(text):
        umrn_spans.extend(
            _find_spans(c['umrn_re'], norm)
            + _find_spans(c['labelled_umrn_re'], norm)
            + _find_spans(_PAPERCLIP_LABELLED_MRN_RE, norm)
        )
        name_spans.extend(
            _find_spans(c['patient_name_re'], norm)
            + _find_spans(_PAPERCLIP_HONORIFIC_NAME_RE, norm)
            + _find_spans(_PAPERCLIP_LOWERCASE_LABEL_NAME_RE, norm)
            + _find_spans(_PAPERCLIP_SURNAME_COMMA_RE, norm)
            + _find_spans(_PAPERCLIP_CAP_NAME_PAIR_RE, norm)
        )
    return umrn_spans, name_spans


def _evaluate_text(text: str, tier: str, spec: dict[str, Any] | None) -> dict[str, Any]:
    normalized_tier = _normalize_tier(tier)
    resolved_spec = spec if _is_valid_patient_spec(spec) else load_patient_spec()
    c = _compile_spec(resolved_spec)
    reasons: list[str] = []
    spans: list[tuple[int, int]] = []

    if not isinstance(text, str) or not text:
        return {
            'blocked': False,
            'tier': normalized_tier,
            'reasons': reasons,
            'spans': spans,
            's1a_calibrated': c['s1a_calibrated'],
            'degraded': bool(resolved_spec.get('degraded')),
        }

    if normalized_tier == 'paperclip':
        umrn_spans, name_spans = _find_paperclip_signals(text, c)
        if umrn_spans and name_spans:
            reasons.append('paperclip_umrn_and_name')
            spans.extend(umrn_spans)
            spans.extend(name_spans)

    run_read = normalized_tier == 'read' or (normalized_tier == 'store_send' and c['inherits_read_tier'])
    if run_read:
        umrn_spans = _find_spans(c['umrn_re'], text) + _find_spans(c['labelled_umrn_re'], text)
        if umrn_spans:
            if not c['require_both_in_read_tier']:
                reasons.append('read_umrn_and_name')
                spans.extend(umrn_spans)
            else:
                name_spans = _find_spans(c['patient_name_re'], text)
                prox = _find_proximity_spans(umrn_spans, name_spans, c['proximity_chars'])
                if prox:
                    reasons.append('read_umrn_and_name')
                    spans.extend(prox)

    if normalized_tier == 'store_send':
        for pat in c['patterns']:
            if pat['keyword_re'] is not None and not pat['keyword_re'].search(text):
                continue
            found = _find_spans(pat['re'], text)
            if found:
                reasons.append(pat['id'])
                spans.extend(found)
        for rule in c['cooccurrence_rules']:
            a_spans = _find_spans(rule['a_re'], text)
            if not a_spans:
                continue
            b_spans = _find_spans(rule['b_re'], text)
            prox = _find_proximity_spans(a_spans, b_spans, rule['proximity_chars'])
            if prox:
                reasons.append(rule['id'])
                spans.extend(prox)

    unique_reasons = list(dict.fromkeys(reasons))
    return {
        'blocked': bool(unique_reasons),
        'tier': normalized_tier,
        'reasons': unique_reasons,
        'spans': spans,
        's1a_calibrated': c['s1a_calibrated'],
        'degraded': bool(resolved_spec.get('degraded')),
    }


def check_patient_data(
    text: str,
    *,
    tier: str = 'store_send',
    spec: dict[str, Any] | None = None,
) -> dict[str, Any]:
    res = _evaluate_text(text, tier, spec)
    return {
        'blocked': res['blocked'],
        'tier': res['tier'],
        'reasons': res['reasons'],
        's1a_calibrated': res['s1a_calibrated'],
        'degraded': res['degraded'],
    }


def _merge_spans(spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    if not spans:
        return []
    ordered = sorted(spans, key=lambda s: (s[0], s[1]))
    merged: list[list[int]] = [[ordered[0][0], ordered[0][1]]]
    for start, end in ordered[1:]:
        if start <= merged[-1][1]:
            if end > merged[-1][1]:
                merged[-1][1] = end
        else:
            merged.append([start, end])
    return [(s, e) for s, e in merged]


def redact_patient_data(
    text: str,
    *,
    tier: str = 'store_send',
    spec: dict[str, Any] | None = None,
    replacement: str = '[PATIENT_REDACTED]',
) -> tuple[str, list[str]]:
    if not isinstance(text, str) or not text:
        return (text if isinstance(text, str) else '', [])
    res = _evaluate_text(text, tier, spec)
    if not res['blocked'] or not res['spans']:
        return (text, [])
    merged = _merge_spans(res['spans'])
    parts: list[str] = []
    cursor = 0
    for start, end in merged:
        parts.append(text[cursor:start])
        parts.append(replacement)
        cursor = end
    parts.append(text[cursor:])
    return (''.join(parts), res['reasons'])


def _collect_strings(
    value: Any,
    leaves: list[str],
    sibling_groups: list[list[str]],
    seen: set[int],
    depth: int = 0,
    key_path: list[str] | None = None,
) -> None:
    if depth > 64 or value is None:
        return
    path = key_path if key_path is not None else []
    if isinstance(value, str):
        if value:
            parent_key = path[-1] if path else ''
            leaves.append(_format_clinical_leaf(path, parent_key, value))
        return
    if not isinstance(value, (dict, list, tuple)):
        return
    obj_id = id(value)
    if obj_id in seen:
        return
    seen.add(obj_id)

    if isinstance(value, (list, tuple)):
        parent_key = path[-1] if path else ''
        direct: list[str] = []
        for item in value:
            if isinstance(item, str) and item:
                formatted = _format_clinical_leaf(path, parent_key, item)
                leaves.append(formatted)
                direct.append(formatted)
            else:
                _collect_strings(item, leaves, sibling_groups, seen, depth + 1, path)
        if len(direct) > 1:
            sibling_groups.append(direct)
        return

    direct = []
    for k, v in value.items():
        k_str = k if isinstance(k, str) else ''
        next_path = [*path, k_str] if k_str else path
        if isinstance(v, str) and v:
            formatted = _format_clinical_leaf(next_path, k_str, v)
            leaves.append(formatted)
            direct.append(formatted)
        else:
            _collect_strings(v, leaves, sibling_groups, seen, depth + 1, next_path)
    if len(direct) > 1:
        sibling_groups.append(direct)


def _chunk_projection(parts: list[str]):
    buf = ''
    for part in parts:
        seg = f' | {part}' if buf else part
        if len(buf) + len(seg) > _CHUNK_SIZE and buf:
            yield buf
            tail = buf[max(0, len(buf) - _CHUNK_OVERLAP):]
            buf = f'{tail} | {part}'
        else:
            buf += seg
        while len(buf) > _CHUNK_SIZE:
            yield buf[:_CHUNK_SIZE]
            buf = buf[_CHUNK_SIZE - _CHUNK_OVERLAP:]
    if buf:
        yield buf


def check_object_patient_data(
    value: Any,
    *,
    tier: str = 'store_send',
    spec: dict[str, Any] | None = None,
) -> dict[str, Any]:
    normalized_tier = _normalize_tier(tier)
    resolved_spec = spec if _is_valid_patient_spec(spec) else load_patient_spec()
    c = _compile_spec(resolved_spec)
    reasons: list[str] = []

    if isinstance(value, str):
        return check_patient_data(value, tier=normalized_tier, spec=resolved_spec)

    leaves: list[str] = []
    sibling_groups: list[list[str]] = []
    _collect_strings(value, leaves, sibling_groups, set(), 0)

    def _add(res: dict[str, Any]) -> None:
        for r in res['reasons']:
            if r not in reasons:
                reasons.append(r)

    saw_paperclip_umrn = False
    saw_paperclip_name = False
    for leaf in leaves:
        if normalized_tier == 'paperclip':
            umrn_s, name_s = _find_paperclip_signals(leaf, c)
            if umrn_s:
                saw_paperclip_umrn = True
            if name_s:
                saw_paperclip_name = True
        _add(_evaluate_text(leaf, normalized_tier, resolved_spec))
    if normalized_tier == 'paperclip' and saw_paperclip_umrn and saw_paperclip_name:
        if 'paperclip_umrn_and_name' not in reasons:
            reasons.append('paperclip_umrn_and_name')
    for group in sibling_groups:
        for chunk in _chunk_projection(group):
            _add(_evaluate_text(chunk, normalized_tier, resolved_spec))
    if len(leaves) > 1:
        for chunk in _chunk_projection(leaves):
            _add(_evaluate_text(chunk, normalized_tier, resolved_spec))

    return {
        'blocked': bool(reasons),
        'tier': normalized_tier,
        'reasons': reasons,
        's1a_calibrated': c['s1a_calibrated'],
        'degraded': bool(resolved_spec.get('degraded')),
    }
