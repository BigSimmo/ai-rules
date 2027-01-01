#!/usr/bin/env python3
"""Phase A4 Python canary & parity test suite for patient_filter.py and supermemory_hook.py."""
from __future__ import annotations

import importlib.util
import json
import pathlib
import re
import subprocess
import sys
import unittest
import unittest.mock

ROOT = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import patient_filter as pf  # noqa: E402

HOOK_PATH = ROOT / 'hooks-src' / 'supermemory_hook.py'
_hook_spec = importlib.util.spec_from_file_location('supermemory_hook', str(HOOK_PATH))
assert _hook_spec and _hook_spec.loader
sm_hook = importlib.util.module_from_spec(_hook_spec)
_hook_spec.loader.exec_module(sm_hook)

FIXTURES = json.loads((ROOT / 'fixtures' / 'patient-filter-canary.json').read_text(encoding='utf-8'))

passed = 0

# Josh, 19 Dec 2026 13:51 AWST ("Keep mask and mail rule"): 'store_send' is now the one core filter. The older store_send
# patterns come back only with HARDSTOPS_STRICT=1 (the one-step undo), so the legacy cases below run under it.
import contextlib  # noqa: E402
import os  # noqa: E402

os.environ.pop('HARDSTOPS_STRICT', None)


@contextlib.contextmanager
def strict():
    os.environ['HARDSTOPS_STRICT'] = '1'
    try:
        yield
    finally:
        os.environ.pop('HARDSTOPS_STRICT', None)


def check(name: str, cond: bool, detail: str = '') -> None:
    global passed
    if not cond:
        raise AssertionError(f'FAIL {name}: {detail}')
    passed += 1


def main() -> int:
    spec = pf.load_patient_spec()
    check('spec_v2_calibrated', spec.get('schema_version') == '2.0.0' and spec['s1a_umrn_slot']['s1a_calibrated'] is True and spec.get('degraded') is False)

    fb = pf.load_patient_spec(ROOT / 'nonexistent-sensitive-patterns.json')
    fb_res = pf.check_patient_data('Patient: Jane Citizen | UMRN: A1234567', tier='read', spec=fb)
    check('fail_closed_fallback', fb.get('degraded') is True and fb_res['blocked'] is True and fb_res['degraded'] is True)

    for label, txt, want in [
        ('unlabelled_patient_name_umrn', 'Patient Jane Citizen UMRN G1234567', True),
        ('unlabelled_pt_name_mrn', 'pt-note: Pt John Smith MRN 7654321 reviewed', True),
        ('clinical_text_no_identifier', 'Patient Jane Citizen reviewed today, mood improved', False),
        ('identifier_alone', 'Review UMRN G1234567 for the audit', False),
    ]:
        for sp in (spec, fb):
            r = pf.check_patient_data(txt, tier='read', spec=sp)
            check(f'{label}_{"fb" if sp is fb else "spec"}', r['blocked'] is want, str(r))
    for idx, sample in enumerate((
        'UMRN: E123 4567',
        'MRN: 12-34-5678',
        'Patient Name: Smith clozapine chart',
        'DOB: 14/05/1982 clozapine inpatient ward',
    )):
        with strict():
            s_res = pf.check_patient_data(sample, tier='store_send', spec=fb)
        check(f'fail_closed_fallback_hardened_{idx}', s_res['blocked'] is True, f'{sample!r}: {s_res}')

    py_verdicts: dict[str, dict] = {}
    for tier_key, tier_name in (('read_tier', 'read'), ('store_send_tier', 'store_send')):
        for case in FIXTURES[tier_key]['must_block']:
            if tier_name == 'store_send':
                os.environ['HARDSTOPS_STRICT'] = '1'
            res = (
                pf.check_object_patient_data(case['object'], tier=tier_name)
                if 'object' in case
                else pf.check_patient_data(case['text'], tier=tier_name)
            )
            os.environ.pop('HARDSTOPS_STRICT', None)
            py_verdicts[case['id']] = {'blocked': res['blocked'], 'reasons': sorted(res['reasons'])}
            ok = res['blocked'] is True and (not case.get('expect_reason') or case['expect_reason'] in res['reasons'])
            check(f"{tier_name}_block:{case['id']}", ok, str(res))

        for case in FIXTURES[tier_key]['must_pass']:
            res = (
                pf.check_object_patient_data(case['object'], tier=tier_name)
                if 'object' in case
                else pf.check_patient_data(case['text'], tier=tier_name)
            )
            py_verdicts[case['id']] = {'blocked': res['blocked'], 'reasons': sorted(res['reasons'])}
            check(f"{tier_name}_pass:{case['id']}", res['blocked'] is False, str(res))

    red_text, red_reasons = pf.redact_patient_data(
        'Review Jane Citizen UMRN: A1234567 and Medicare 2950 12345 1 today.',
        tier='store_send',
        replacement='[PHI_REDACTED]',
    )
    check(
        'redact_store_send',
        'A1234567' not in red_text and '2950 12345 1' not in red_text and '[PHI_REDACTED]' in red_text and bool(red_reasons),
        f'{red_text!r} {red_reasons}',
    )

    clean_text, clean_reasons = pf.redact_patient_data('WA Health Mental Health Act 2014 Form 1A guideline', tier='store_send')
    check('redact_clean_noop', clean_text == 'WA Health Mental Health Act 2014 Form 1A guideline' and clean_reasons == [])

    # Codex P1 #2: single-field and split nested clinical objects preserve key labels (HARDSTOPS_STRICT=1 only since 19 Dec)
    os.environ['HARDSTOPS_STRICT'] = '1'
    r_single_umrn = pf.check_object_patient_data({'umrn': 'A1234567'}, tier='store_send')
    check('codex_p1_2_single_umrn', r_single_umrn['blocked'] is True and 'labelled_umrn_mrn' in r_single_umrn['reasons'], str(r_single_umrn))

    r_nested_umrn = pf.check_object_patient_data({'content': {'umrn': 'A1234567'}}, tier='store_send')
    check('codex_p1_2_nested_single_umrn', r_nested_umrn['blocked'] is True, str(r_nested_umrn))

    r_split_name_dob = pf.check_object_patient_data({'patient': {'name': 'Jane Citizen'}, 'meta': {'dob': '01/02/1980'}}, tier='store_send')
    check('codex_p1_2_split_name_dob', r_split_name_dob['blocked'] is True and 'name_plus_dob' in r_split_name_dob['reasons'], str(r_split_name_dob))

    r_split_name_umrn_read = pf.check_object_patient_data({'patient': {'name': 'Jane Citizen'}, 'ref': {'umrn': 'A1234567'}}, tier='read')
    check('codex_p1_2_split_name_umrn_read', r_split_name_umrn_read['blocked'] is True and 'read_umrn_and_name' in r_split_name_umrn_read['reasons'], str(r_split_name_umrn_read))

    r_split_name_umrn_store = pf.check_object_patient_data({'patient': {'name': 'Jane Citizen'}, 'ref': {'umrn': 'A1234567'}}, tier='store_send')
    check('codex_p1_2_split_name_umrn_store', r_split_name_umrn_store['blocked'] is True, str(r_split_name_umrn_store))

    r_benign_single = pf.check_object_patient_data({'title': 'WA Health Handover SOP'}, tier='store_send')
    check('codex_p1_2_benign_single', r_benign_single['blocked'] is False, str(r_benign_single))
    os.environ.pop('HARDSTOPS_STRICT', None)
    # The core filter by default: a bare UMRN and a name with a DOB pass; a UMRN next to a name and a secret do not.
    check('core_single_umrn_passes', pf.check_object_patient_data({'umrn': 'A1234567'}, tier='store_send')['blocked'] is False)
    check('core_split_name_dob_passes', pf.check_object_patient_data({'patient': {'name': 'Jane Citizen'}, 'meta': {'dob': '01/02/1980'}}, tier='store_send')['blocked'] is False)
    check('core_split_name_umrn_blocks', pf.check_object_patient_data({'patient': {'name': 'Jane Citizen'}, 'ref': {'umrn': 'A1234567'}}, tier='store_send')['blocked'] is True)
    check('core_secret_key_blocks', pf.check_object_patient_data({'password': 'Hunter2-' + 'Example!'}, tier='store_send')['reasons'] == ['secret'])
    # Long key names (5+ prefix parts) stay covered: the key-name prefix is not capped.
    # A bracket placeholder followed by punctuation and then more characters is not a placeholder: the secret after it is checked.
    for _t in ('token=[REDACTED].' + 'Ab12Cd34Ef9x', '--password [REDACTED]:' + 'Hunter2-Example', 'password is [REDACTED].' + 'Hunter2-Example', 'password="Hunter2-Ex\rample!"'):
        check('core_bracket_or_cr_value_blocks', pf.check_patient_data(_t, tier='store_send')['blocked'] is True, repr(_t))
    for _t in ('token=[REDACTED] ok', 'token=[REDACTED].'):
        check('core_bracket_placeholder_passes', pf.check_patient_data(_t, tier='store_send')['blocked'] is False, repr(_t))
    # A value under a secret-named key is still scanned raw, so a token, card or ID after a newline is caught.
    for _o in ({'authorization': 'line1\nBearer ' + 'abcdefghijklmnopqr'}, {'pin': 'note\n' + 'ghp_' + 'abcdefghijklmnopqrstuvwxyz0123'}):
        check('core_secret_key_raw_value_scanned', pf.check_object_patient_data(_o, tier='store_send')['blocked'] is True, repr(_o))
    # A card number is held on its own (31 Dec 2026).
    _card = pf.check_object_patient_data({'user_pin': 'card\n4000 0566 5566 5556'}, tier='store_send')
    check('core_card_under_secret_key_is_held', _card['blocked'] is True and 'card_number' in _card['reasons'], repr(_card))
    # Python skips the same Unicode spaces as JS around ':' and '=' (parity).
    for _t in ('password: \u00a0' + 'hunter2xyz9', 'api_key=\u2009' + 'abcdefghij', '--token=\u00a0' + 'hunter2xyz9'):
        check('core_unicode_space_delim_blocks', pf.check_patient_data(_t, tier='store_send')['blocked'] is True, repr(_t))
    check('core_secret_long_key_blocks', pf.check_object_patient_data({'my_app_prod_db_admin_password': 'Hunter2-' + 'Example!'}, tier='store_send')['reasons'] == ['secret'])
    for _t, _r in (('Medicare 2950 12345 1', 'medicare_number'), ('TFN 123 456 782', 'tax_file_number'), ('Passport number PA1234567', 'passport_number'),
                   ('Card 4000 0566 5566 5556', 'card_number'), ('BSB 062-000 account no 12345678', 'bank_account')):
        # 31 Dec 2026: Josh's own numbers are held, and listed in notices.
        _res = pf.check_patient_data(_t, tier='store_send')
        check(f'core_flags_{_r}', _r in _res['notices'] and _r in _res['reasons'] and _res['blocked'] is True, _t)
    for _t in ('Clozapine titration: start 12.5 mg, check FBC weekly', 'IHI 8003 6012 3456 7890', 'Patient: Jane Citizen DOB: 14/05/1982 clozapine',
               'Commit d6628497 by Service Store Access App owner', 'patient: jane Garc\u00eda, see notes'):
        check(f'core_passes_{_t[:12]}', pf.check_patient_data(_t, tier='store_send')['blocked'] is False, _t)
    # A lower-case hex id next to an unlabelled name guess is not a UMRN; next to a labelled name it still counts.
    check('core_unicode_label_name_umrn_blocks', pf.check_patient_data('patient: jane Garc\u00eda, A9182736', tier='store_send')['blocked'] is True)
    check('core_labelled_hex_umrn_blocks', pf.check_patient_data('Patient: Jane Citizen d5872133', tier='store_send')['blocked'] is True)
    # A secret-store reference under a secret-named key is not a secret; the secret itself is.
    check('core_store_ref_passes', pf.check_object_patient_data({'secret': 'HermesSecrets/EDGE_HUB_KEY'}, tier='store_send')['blocked'] is False)
    check('core_op_ref_passes', pf.check_object_patient_data({'password': 'op://Agent API Keys/item/credential'}, tier='store_send')['blocked'] is False)

    # supermemory_hook.py integration checks
    check('sm_phi_allows_wa_health_sop', sm_hook._is_phi_or_optout('WA Health SOP at guidelines@health.wa.gov.au for MHA 2014') is False)
    check('sm_phi_allows_bare_umrn_word', sm_hook._is_phi_or_optout('Refactor the UMRN regex slot in patient_filter.py') is False)
    check('sm_phi_allows_labelled_umrn_alone', sm_hook._is_phi_or_optout('Follow up UMRN: A1234567 on Monday') is False)  # identifier alone allowed in memory (option A)
    # Josh, 24 Dec 2026 ("significantly less sensitive"): a traceback is ordinary coding work and is saved.
    check('sm_phi_allows_traceback', sm_hook._is_phi_or_optout('Traceback (most recent call last):\n  File "a.py"') is False)

    check('colab_allows_wa_health_sop', sm_hook._colab_privacy_deny({'script': 'print("WA Health clozapine SOP benchmark")'}) is None)
    # Josh, 19 Dec 2026 13:51 AWST: Colab uses the shared core filter plus the secrets refusal; its own name+DOB and
    # secret-path checks come back only with HARDSTOPS_STRICT=1.
    check('colab_allows_name_dob', sm_hook._colab_privacy_deny({'script': 'Patient: Jane Citizen, DOB: 14/03/1988'}) is None)
    check('colab_allows_secrets_path_name', sm_hook._colab_privacy_deny({'script': r'open("D:\secrets\key.txt")'}) is None)
    check('colab_blocks_umrn_and_name', sm_hook._colab_privacy_deny({'script': 'Patient: Jane Citizen, UMRN 1234567'}) is not None)
    # Josh, 1 Jan 2027: hide, don't block. Card numbers pass; a Medicare number and a password are still refused.
    check('colab_allows_card', sm_hook._colab_privacy_deny({'script': 'card = "4000 0566 5566 5556"'}) is None)
    check('colab_blocks_medicare', sm_hook._colab_privacy_deny({'script': 'Medicare 2950 12345 1'}) is not None)
    check('colab_blocks_password', sm_hook._colab_privacy_deny({'script': 'pass' + 'word="Hunter2-Example!"'}) is not None)
    # Josh, 23 Dec 2026 ("Hold patient-named docs"): Colab holds a call only when it names a patient. All records made up.
    _colab_held = (
        ('colab_holds_patient_line_umrn', {'script': 'print("Patient: Jane Testcase  UMRN 0000000")'}),
        ('colab_holds_name_beside_labelled_umrn', {'text': 'Jane Testcase UMRN 4455667'}),
        ('colab_holds_labelled_mrn_then_name', {'text': 'MRN 4455667 - TESTCASE, Jane'}),
        ('colab_holds_name_on_line_above_umrn', {'text': 'Jane Testcase\nUMRN: 4455667'}),
        ('colab_holds_name_and_umrn_fields', {'patient_name': 'Jane Testcase', 'umrn': '4455667'}),
        ('colab_holds_lower_case_patient_line', {'text': 'patient: jane testcase, umrn 4455667'}),
    )
    for _name, _args in _colab_held:
        _r = sm_hook._colab_privacy_deny(_args)
        check(_name, _r is not None and 'names a patient' in _r and 'Testcase' not in _r and '4455667' not in _r, repr(_r))
    _colab_passes = (
        ('colab_passes_unlabelled_number', {'text': 'Name: TESTCASE, Jane  A4455667'}),  # lighter since 2 Jan 2027
        ('colab_passes_staff_name_alone', {'text': 'Author: Dr Alex Testwriter, Consultant Psychiatrist. Reviewed 2026.'}),
        ('colab_passes_staff_name_beside_umrn', {'text': 'Reviewed by Dr Alex Testwriter. Audit UMRN 4455667'}),
        ('colab_passes_number_no_name', {'text': 'UMRN 4455667 checked against the list'}),
        ('colab_passes_unlabelled_number_off_patient_line', {'text': 'Jane Testcase A4455667'}),
        ('colab_passes_name_two_lines_from_number', {'text': 'Patient: Jane Testcase\n\nclozapine level 350\nUMRN 4455667'}),
        ('colab_passes_template_example', {'text': 'Form field, e.g. Patient: Jane Testcase  UMRN 1234567'}),
        ('colab_passes_template_placeholder', {'text': 'Patient: [Surname], [Given name]  UMRN 0000000 (example)'}),
        ('colab_passes_unknown_phi_flags', {'library_id': 'B3-TEST-0001', 'phi_flags': None, 'text': 'Clozapine titration guideline'}),
        ('colab_passes_umrn_column_code', {'code': 'import pandas as pd\ndf = pd.read_csv("x.csv")\nprint(df.umrn.nunique())\nSEED = 1234567'}),
        ('colab_passes_hospital_name', {'text': 'Fiona Stanley Hospital: UMRN format is 7 digits, e.g. 1234567'}),
    )
    for _name, _args in _colab_passes:
        _r = sm_hook._colab_privacy_deny(_args)
        check(_name, _r is None, repr(_r))
    _fake_tok = 'sk-' + 'proj-' + '1234567890abcdefghij'
    check('colab_still_refuses_secret', sm_hook._colab_privacy_deny({'code': f'key = "{_fake_tok}"'}) is not None)
    check('colab_still_refuses_pem', sm_hook._colab_privacy_deny({'code': '-----BEGIN RSA PRIVATE ' + 'KEY-----\nMIIE'}) is not None)
    with strict():
        # Josh, 1 Jan 2027: a name and date of birth pass; a labelled patient number is still refused.
        check('colab_strict_allows_name_dob', sm_hook._colab_privacy_deny({'script': 'Patient: Jane Citizen, DOB: 14/03/1988'}) is None)
        check('colab_strict_blocks_patient_data', sm_hook._colab_privacy_deny({'script': 'Patient: Jane Citizen, UMRN 1234567'}) is not None)
        check('colab_strict_blocks_secrets_path', sm_hook._colab_privacy_deny({'script': r'open("D:\secrets\key.txt")'}) is not None)

    check(
        'mcp_notion_write_blocks_phi',
        sm_hook._classify_non_sm_mcp('notion_notion', 'notion-create-pages', 'mcp__notion_notion__notion-create-pages', {'content': 'Review Jane Citizen UMRN 1234567'})['decision'] == 'deny',
    )
    # Josh, 11 Dec 2026: one shared rule; an identifier on its own (Medicare, NDIS, IHI, bare UMRN) is no longer refused.
    check(
        'mcp_notion_write_allows_identifier_alone',
        sm_hook._classify_non_sm_mcp('notion_notion', 'notion-create-pages', 'mcp__notion_notion__notion-create-pages', {'content': 'IHI number: 8003 6012 3456 7890'})['decision'] != 'deny',
    )
    # Josh, 19 Dec 2026 13:51 and 31 Dec 2026 AWST: a Medicare number is held on its own.
    check(
        'mcp_notion_write_denies_medicare_number',
        sm_hook._classify_non_sm_mcp('notion_notion', 'notion-create-pages', 'mcp__notion_notion__notion-create-pages', {'content': 'Medicare number: 2950 12345 1'})['decision'] == 'deny',
    )
    check(
        'mcp_github_write_blocks_phi',
        sm_hook._classify_non_sm_mcp('github-mcp-server', 'create_issue', 'mcp__github-mcp-server__create_issue', {'body': 'Mr Smith UMRN 1234567 needs review'})['decision'] == 'deny',
    )
    check(
        'mcp_paperclip_write_blocks_phi',
        sm_hook._classify_non_sm_mcp('paperclip', 'paperclipapirequest', 'mcp__paperclip__paperclipapirequest', {'method': 'POST', 'body': 'Patient: Jane Citizen, UMRN A1234567'})['decision'] == 'deny',
    )
    for label, payload in [
        ('paren_umrn', {'method': 'POST', 'body': 'Jane Citizen (UMRN A1234567)'}),
        ('re_mrs', {'method': 'POST', 'body': 'Re Mrs Jane Citizen MRN A1234567'}),
        ('filename', {'method': 'POST', 'body': 'Citizen_Jane_UMRN_A1234567.pdf'}),
        ('hyphen_filename', {'method': 'POST', 'body': 'Citizen-Jane-UMRN-A1234567.pdf'}),
        ('fwd_lowercase', {'method': 'POST', 'body': 'Fwd: jane citizen umrn a1234567'}),
        ('from_header_lowercase', {'method': 'POST', 'body': 'From: jane citizen <test@example.com>\nUMRN: a1234567'}),
        ('long_text', {'method': 'POST', 'body': ('x' * 260) + ' Jane Citizen UMRN A1234567'}),
        ('zero_width', {'method': 'POST', 'body': 'Jane\u200BCitizen UMRN A1234567'}),
        ('cross_field', {'method': 'POST', 'title': 'Jane Citizen', 'body': 'UMRN A1234567'}),
    ]:
        check(
            f'mcp_paperclip_write_blocks_{label}',
            sm_hook._classify_non_sm_mcp('paperclip', 'paperclipapirequest', 'mcp__paperclip__paperclipapirequest', payload)['decision'] == 'deny',
        )
    # Josh, 1 Jan 2027: hide, don't block. The same shapes with an unlabelled code are allowed.
    for label, payload in [
        ('re_mrs', {'method': 'POST', 'body': 'Re Mrs Jane Citizen A1234567'}),
        ('filename', {'method': 'POST', 'body': 'Citizen_Jane_A1234567.pdf'}),
        ('hyphen_filename', {'method': 'POST', 'body': 'Citizen-Jane-A1234567.pdf'}),
        ('long_text', {'method': 'POST', 'body': ('x' * 260) + ' Jane Citizen A1234567'}),
        ('zero_width', {'method': 'POST', 'body': 'Jane\u200BCitizen A1234567'}),
        ('cross_field', {'method': 'POST', 'title': 'Jane Citizen', 'body': 'A1234567'}),
    ]:
        check(
            f'mcp_paperclip_write_allows_unlabelled_{label}',
            sm_hook._classify_non_sm_mcp('paperclip', 'paperclipapirequest', 'mcp__paperclip__paperclipapirequest', payload)['decision'] == 'allow',
        )
    check(
        'mcp_paperclip_write_allows_standalone_umrn',
        sm_hook._classify_non_sm_mcp('paperclip', 'paperclipapirequest', 'mcp__paperclip__paperclipapirequest', {'method': 'POST', 'body': 'Review UMRN A1234567'})['decision'] == 'allow',
    )
    check(
        'mcp_paperclip_write_allows_approval_decision',
        sm_hook._classify_non_sm_mcp('paperclip', 'paperclipapprovaldecision', 'mcp__paperclip__paperclipapprovaldecision', {'id': '1', 'decision': 'approve'})['decision'] == 'allow',
    )
    check(
        'mcp_paperclip_write_asks_board_api_keys',
        sm_hook._classify_non_sm_mcp('paperclip', 'paperclipapirequest', 'mcp__paperclip__paperclipapirequest', {'method': 'POST', 'path': '/api/board-api-keys'})['decision'] == 'ask',
    )
    # PR 278 review: an empty path must not hide a sensitive url, and api_/api- prefixed key routes still ask.
    for _args in ({'method': 'POST', 'path': '', 'url': '/api/keys'}, {'method': 'POST', 'path': '/api/issues', 'url': '/api/keys'},
                  {'method': 'POST', 'path': '/api_keys'}, {'method': 'POST', 'path': '/apikeys'}, {'method': 'POST', 'path': '/api-tokens'}):
        check(
            f'paperclip_sensitive_route_asks_{_args}',
            sm_hook._classify_non_sm_mcp('paperclip', 'paperclipapirequest', 'mcp__paperclip__paperclipapirequest', _args)['decision'] == 'ask',
        )
    # Josh, 10 Dec 2026: Paperclip takes WA Health content; only UMRN/MRN with a name is refused, and writes never ask.
    check(
        'mcp_paperclip_write_allows_non_umrn_name_content',
        sm_hook._classify_non_sm_mcp('paperclip', 'paperclipapirequest', 'mcp__paperclip__paperclipapirequest', {'method': 'POST', 'body': 'Re: Jane Smith admitted on clozapine; DVA file number: WX123456A'})['decision'] == 'allow',
    )
    check(
        'mcp_paperclip_renamed_write_tool_allowed_without_ask',
        sm_hook._classify_non_sm_mcp('paperclip', 'paperclip_create_task', 'mcp__paperclip__paperclip_create_task', {'title': 'WA Health roster follow-up'})['decision'] == 'allow',
    )
    check(
        'mcp_crosswalk_write_blocks_phi',
        sm_hook._classify_non_sm_mcp('crosswalk', 'post_note', 'mcp__crosswalk__post_note', {'body': 'Patient: Jane Citizen | UMRN: A1234567'})['decision'] == 'deny',
    )
    check(
        'mcp_outlook_r52_missing_sha_denies',
        sm_hook._classify_non_sm_mcp('outlook_local', 'outlook_send_draft', 'mcp__outlook_local__outlook_send_draft', {'id': 'E1', 'store': 'josh@stoicable.com'})['decision'] == 'deny',
    )
    check(
        'mcp_outlook_r52_valid_sha_asks',
        sm_hook._classify_non_sm_mcp('outlook_local', 'outlook_send_draft', 'mcp__outlook_local__outlook_send_draft', {'id': 'E1', 'store': 'josh@stoicable.com', 'expected_sha256': 'a' * 64})['decision'] == 'ask',
    )
    check(
        'mcp_outlook_r52_direct_send_denies',
        sm_hook._classify_non_sm_mcp('outlook_local', 'outlook_send', 'mcp__outlook_local__outlook_send', {'to': 'friend@example.com', 'store': 'josh@stoicable.com', 'body': 'Hi'})['decision'] == 'deny',
    )
    check(
        'mcp_outlook_draft_any_department_allows',
        sm_hook._classify_non_sm_mcp('outlook_local', 'outlook_draft', 'mcp__outlook_local__outlook_draft', {'to': 'servicedesk@health.wa.gov.au', 'store': 'Joshua.Simpson@health.wa.gov.au'})['decision'] == 'allow',
    )
    check(
        'mcp_draft_told_to_send_wa_denies',
        sm_hook._classify_non_sm_mcp('gmail', 'create_draft', 'mcp__gmail__create_draft', {'to': 'servicedesk@health.wa.gov.au', 'send': True})['decision'] == 'deny',
    )

    # Merged-PR audit 10 Dec 2026: Paperclip is recognised anywhere in the tool name, and the #278 gate is not bypassable.
    for _server, _tool, _full in [('remote-devices', 'paperclip__paperclip_create_task', 'mcp__remote-devices__paperclip__paperclip_create_task'),
                                  ('claude_ai_paperclip', 'paperclip_create_task', 'mcp__claude_ai_Paperclip__paperclip_create_task'),
                                  ('ad85381f-1111-2222-3333-444455556666', 'paperclip_create_task', 'mcp__ad85381f-1111-2222-3333-444455556666__paperclip_create_task')]:
        check(f'paperclip_any_name_bare_umrn_allowed_{_server}', sm_hook._classify_non_sm_mcp(_server, _tool, _full, {'title': 'Check UMRN 1234567 import'})['decision'] == 'allow')
        check(f'paperclip_any_name_umrn_name_denied_{_server}', sm_hook._classify_non_sm_mcp(_server, _tool, _full, {'title': 'Review bloods for Josh Simpson, UMRN 1234567'})['decision'] == 'deny')
    # Josh, 19 Dec 2026 (guard strip): approval decisions and agent instruction edits no longer ask.
    check('paperclip_remote_approval_decision_allowed', sm_hook._classify_non_sm_mcp('remote-devices', 'paperclip__paperclip_approval_decision', 'mcp__remote-devices__paperclip__paperclip_approval_decision', {'id': '1'})['decision'] == 'allow')
    for _path in ('/api/api%2Dkeys', '/api/keys#x', '/api/keys ', '/api/%6Beys'):
        check(f'paperclip_sensitive_route_encoded_asks_{_path}', sm_hook._classify_non_sm_mcp('paperclip', 'paperclipapirequest', 'mcp__paperclip__paperclipapirequest', {'method': 'POST', 'path': _path})['decision'] == 'ask')
    check('paperclip_sensitive_endpoint_field_asks', sm_hook._classify_non_sm_mcp('paperclip', 'paperclipapirequest', 'mcp__paperclip__paperclipapirequest', {'method': 'POST', 'endpoint': '/api/keys'})['decision'] == 'ask')
    check('paperclip_agent_instructions_allowed', sm_hook._classify_non_sm_mcp('paperclip', 'paperclip_update_agent_instructions', 'mcp__paperclip__paperclip_update_agent_instructions', {'id': 'a'})['decision'] == 'allow')
    # Merged-PR audit item 3: Composio Gmail drafts are patient-checked before the draft allow.
    check('composio_gmail_draft_umrn_name_denied', sm_hook._classify_non_sm_mcp('composio', 'composio_multi_execute_tool', 'mcp__composio__COMPOSIO_MULTI_EXECUTE_TOOL', {'tools': [{'tool_slug': 'GMAIL_CREATE_EMAIL_DRAFT', 'arguments': {'recipient_email': 'x@example.com', 'body': 'Jane Citizen UMRN 1234567'}}]})['decision'] == 'deny')
    # Memory uses the same rule as Paperclip (merged-PR audit item 2).
    for _t in ('Review Mr Smith UMRN 1234567', 'Review bloods for Josh Simpson, UMRN 1234567', 'MRN: 123456\nJane Citizen'):
        # Josh, 1 Jan 2027: hide, don't block. The save goes ahead with the number hidden.
        check(f'sm_memory_same_rule_{_t[:12]}', sm_hook._is_phi_or_optout(_t) is False)
        _hid = sm_hook.redact_secrets(_t)
        check(f'sm_memory_hides_{_t[:12]}', '123456' not in _hid and '[patient number hidden]' in _hid, _hid)
    # The shared masking function.
    _m = pf.redact_object_patient_data({'title': 'Review bloods for Jane Citizen, UMRN 1234567', 'body': 'check lithium level'})
    check('redact_masks_name_and_number', _m['changed'] and not _m['blocked'] and _m['value']['title'] == f'Review bloods for {pf.PATIENT_MASK}, {pf.PATIENT_MASK}' and _m['value']['body'] == 'check lithium level', str(_m))
    _m2 = pf.redact_object_patient_data({'patient_name': 'Jane Citizen', 'umrn': '1234567'})
    check('redact_cross_field_masks_name_and_number', _m2['changed'] and _m2['value'] == {'patient_name': pf.PATIENT_MASK, 'umrn': pf.PATIENT_MASK}, str(_m2))
    _mn = pf.redact_object_patient_data({'name': 'Jane Citizen', 'mrn': 1234567})
    check('redact_numeric_umrn_field', _mn['value'] == {'name': pf.PATIENT_MASK, 'mrn': pf.PATIENT_MASK}, str(_mn))
    _m3 = pf.redact_object_patient_data({'title': 'UMRN 1234567 import'})
    # cubic review, PR 283: Paperclip is matched as a whole name part; a sensitive GET route asks.
    _cls = sm_hook._classify_non_sm_mcp
    check('paperclip_adapter_not_ledger', _cls('paperclip-adapter', 'delete_project', 'mcp__paperclip-adapter__delete_project', {'id': '1'})['decision'] != 'allow')
    check('paperclip_get_keys_asks', _cls('paperclip', 'paperclipapirequest', 'mcp__paperclip__paperclipApiRequest', {'method': 'GET', 'path': '/api/keys'})['decision'] == 'ask')
    check('paperclip_get_search_allowed', _cls('paperclip', 'paperclipapirequest', 'mcp__paperclip__paperclipApiRequest', {'method': 'GET', 'path': '/api/search?q=x'})['decision'] == 'allow')
    check('claude_ai_paperclip_is_ledger', _cls('claude_ai_paperclip', 'paperclip_create_task', 'mcp__claude_ai_Paperclip__paperclip_create_task', {'title': 'x'})['decision'] == 'allow')
    check('redact_leaves_bare_umrn', not _m3['changed'] and _m3['value'] == {'title': 'UMRN 1234567 import'}, str(_m3))

    # Parity check against JS patient-filter.mjs
    js_script = (
        "import { readFileSync } from 'node:fs';"
        "import { checkPatientData, checkObjectPatientData } from './patient-filter.mjs';"
        "const fx = JSON.parse(readFileSync('./fixtures/patient-filter-canary.json', 'utf8'));"
        "const out = {};"
        "for (const [tk, tn] of [['read_tier','read'],['store_send_tier','store_send']]) {"
        "  for (const [list, st] of [[fx[tk].must_block, tn === 'store_send'], [fx[tk].must_pass, false]]) for (const c of list) {"
        "    if (st) process.env.HARDSTOPS_STRICT = '1';"
        "    const r = c.object ? checkObjectPatientData(c.object, { tier: tn }) : checkPatientData(c.text, { tier: tn });"
        "    delete process.env.HARDSTOPS_STRICT;"
        "    out[c.id] = { blocked: r.blocked, reasons: [...r.reasons].sort() };"
        "  }"
        "}"
        "console.log(JSON.stringify(out));"
    )
    proc = subprocess.run(['node', '--input-type=module', '-e', js_script], cwd=str(ROOT), capture_output=True, text=True, check=True)
    js_verdicts = json.loads(proc.stdout)
    check('js_python_full_parity', js_verdicts == py_verdicts, f'mismatch: py={py_verdicts} js={js_verdicts}')

    # Memory option A (Josh 10 Dec 2026): Supermemory uses the 'read' tier (identifier AND name only).
    check('memory_name_no_id_allowed', sm_hook._is_phi_or_optout('Patient: Jane Citizen on clozapine, DOB 14/05/1982') is False)
    check('memory_id_alone_allowed', sm_hook._is_phi_or_optout('UMRN: A1234567 workflow note') is False)
    # Josh, 1 Jan 2027: hide, don't block.
    check('memory_id_plus_name_kept', sm_hook._is_phi_or_optout('Patient: Jane Citizen UMRN: A1234567') is False)
    check('memory_id_plus_name_hidden', sm_hook.redact_secrets('Patient: Jane Citizen UMRN: A1234567') == 'Patient: Jane Citizen UMRN: [patient number hidden]')
    check('memory_optout_still_blocked', sm_hook._is_phi_or_optout('do not save this') is True)
    with strict():
        check('store_send_unchanged_name_dob', pf.check_patient_data('Patient: Jane Citizen DOB: 14/05/1982 clozapine', tier='store_send')['blocked'] is True)

    # Paperclip write tier (Josh, 10 Dec 2026): a bare UMRN/MRN is allowed; a UMRN/MRN near a likely patient name is not.
    pw = json.loads((ROOT / 'fixtures' / 'patient-filter-paperclip-write.json').read_text(encoding='utf-8'))['paperclip_write_tier']
    pw_py: dict[str, dict] = {}
    for case in pw['text_cases']:
        res = pf.check_patient_data(case['text'], tier='paperclip_write')
        check(f"paperclip_write_{case['id']}", res['blocked'] is case['blocked'], str(res))
        check(f"paperclip_write_{case['id']}_reason", res['reasons'] == (['paperclip_umrn_and_name'] if case['blocked'] else []), str(res))
        check(f"paperclip_write_{case['id']}_tier", res['tier'] == 'paperclip_write')
        pw_py[case['id']] = {'blocked': res['blocked'], 'reasons': res['reasons']}
    for case in pw['object_cases']:
        res = pf.check_object_patient_data(case['object'], tier='paperclip_write')
        check(f"paperclip_write_object_{case['id']}", res['blocked'] is case['blocked'], str(res))
        pw_py[case['id']] = {'blocked': res['blocked'], 'reasons': res['reasons']}
    # The Paperclip tier is additive over store_send; the read tier now shares its broad name detection (below).
    # Owner rule (10 Dec 2026): a UMRN next to a likely name is masked in the read tier too, labelled or not.
    for i, t in enumerate(['UMRN 1234567 Jane Citizen', 'Jane Citizen A1234567 referral for involuntary bed.',
                           'Voluntary referral Jane Citizen-Smith E1234567', 'Re: jane citizen A1234567', 'Jane Citizen mrn 1234567', 'Jane Citizen umrn: 1234567', 'Jane_Citizen A1234567', 'Jane\u200bCitizen A1234567']):
        check(f'read_tier_unlabelled_name_masked_{i}', pf.check_patient_data(t, tier='read')['blocked'] is True, t)
    for i, t in enumerate(['Voluntary Referral - C1234567', 'RE: Voluntary referral, UMRN E1234567',
                           'Weekend Shift A1234567', 'UMRN 1234567', 'Claude Code pushed e1234567 to main']):
        check(f'read_tier_bare_umrn_shows_{i}', pf.check_patient_data(t, tier='read')['blocked'] is False, t)
    with strict():
        check('store_send_tier_unchanged_bare_umrn', pf.check_patient_data('UMRN 1234567', tier='store_send')['blocked'] is True)
    check('core_store_send_bare_umrn_passes', pf.check_patient_data('UMRN 1234567', tier='store_send')['blocked'] is False)
    check('paperclip_write_superset_of_read', pf.check_patient_data('Patient: Jane Citizen | UMRN: A1234567', tier='read')['blocked'] is True and pf.check_patient_data('Patient: Jane Citizen | UMRN: A1234567', tier='paperclip_write')['blocked'] is True)
    check('paperclip_write_no_store_send_patterns', pf.check_patient_data('Patient: Jane Citizen DOB: 14/05/1982 clozapine', tier='paperclip_write')['blocked'] is False)
    check('paperclip_write_fail_closed_fallback', pf.check_patient_data('Jane Citizen UMRN 1234567', tier='paperclip_write', spec=fb)['blocked'] is True)
    js_pw = (
        "import { readFileSync } from 'node:fs';"
        "import { checkPatientData, checkObjectPatientData } from './patient-filter.mjs';"
        "const fx = JSON.parse(readFileSync('./fixtures/patient-filter-paperclip-write.json', 'utf8')).paperclip_write_tier;"
        "const out = {};"
        "for (const c of fx.text_cases) { const r = checkPatientData(c.text, { tier: 'paperclip_write' }); out[c.id] = { blocked: r.blocked, reasons: [...r.reasons] }; }"
        "for (const c of fx.object_cases) { const r = checkObjectPatientData(c.object, { tier: 'paperclip_write' }); out[c.id] = { blocked: r.blocked, reasons: [...r.reasons] }; }"
        "console.log(JSON.stringify(out));"
    )
    proc_pw = subprocess.run(['node', '--input-type=module', '-e', js_pw], cwd=str(ROOT), capture_output=True, text=True, check=True)
    check('paperclip_write_js_python_parity', json.loads(proc_pw.stdout) == pw_py, f'py={pw_py} js={proc_pw.stdout}')

    print(json.dumps({'ok': True, 'suite': 'test-patient-filter.py', 'passed': passed}))
    return 0


class StructuredPatientFilterTests(unittest.TestCase):
    def test_name_and_medicare_apart_and_dose_kept(self):
        mask, number = '[patient details removed]', '2950 12345 1'
        cases = [
            ({'name': 'Jane Citizen', 'medicareNumber': number}, {'name': mask, 'medicareNumber': mask}),
            ({'name': 'Jane Citizen', 'medicareNumber': '2950.12345.1'}, {'name': mask, 'medicareNumber': mask}),
            ({'name': 'Jane Citizen', 'note': f'Medicare {number}'}, {'name': mask, 'note': mask}),
            ({'name': 'Jane Citizen', 'note': 'Medicare 2950.12345.1'}, {'name': mask, 'note': mask}),
        ] + [
            ({'name': 'Jane Citizen', 'note': f'Medicare {number} {dose}'}, {'name': mask, 'note': f'{mask} {dose}'})
            for dose in ('mg daily', '5 mg daily', '500 mg daily', '2.5 mg daily', '12.5 mg daily', '1 1/2 tablets', '1\u00bd tablets', '1 \u00bd tablets', '1 1\u20442 tablets', '5 or 10 mg', '5-10 mg')
        ]
        for value, want in cases:
            with self.subTest(value=value):
                self.assertEqual(pf.redact_object_patient_data(value)['value'], want)

    def test_software_term_keeps_other_protected_pairs(self):
        term = "client-side rendering for id A1234567"
        protected_example = "patient: jane doe, A9182736 follow up plan"
        labelled = 'client: alex example ' + term.split()[-1]
        for tier in ('store_send', 'read', 'paperclip_write'):
            self.assertFalse(pf.check_object_patient_data({'content': term}, tier=tier)['blocked'])
            terminal = 'id ' + term.split()[-1] + ' client-side rendering'
            self.assertFalse(pf.check_object_patient_data({'content': terminal}, tier=tier)['blocked'])
            for ending in ('\n', '\r\n'):
                self.assertTrue(pf.check_object_patient_data({'content': terminal + ending}, tier=tier)['blocked'])
            for text in (
                protected_example, term + '. ' + protected_example, protected_example + '. ' + term,
                labelled, term + '. ' + labelled, labelled + '. ' + term,
            ):
                self.assertTrue(pf.check_object_patient_data({'content': text}, tier=tier)['blocked'])

    def test_structured_projection(self):
        os.environ['HARDSTOPS_STRICT'] = '1'  # clinical-label projection is part of the older store_send tier
        self.addCleanup(os.environ.pop, 'HARDSTOPS_STRICT', None)
        for key in ("name", "client", "pt"):
            self.assertFalse(pf.check_object_patient_data({key: "Example Product", "notes": "diagnosis discussion"})["blocked"])
        for patient in (
            {"patient_name": "Jane Citizen", "client_dob": "1980-01-01"},
            {"patient": {"name": "Jane Citizen"}, "notes": "diagnosis discussion"},
            {"client": {"name": "Jane Citizen"}, "notes": "diagnosis discussion"},
            {"pt": {"name": "Jane Citizen"}, "notes": "diagnosis discussion"},
            {"patient.name": "Jane Citizen", "notes": "diagnosis discussion"},
            {"given_name": "Jane", "notes": "diagnosis discussion"},
        ):
            self.assertTrue(pf.check_object_patient_data(patient)["blocked"])

    def test_fixture_exemption_is_scoped_to_explicit_source_path(self):
        text = "Patient: Jane Citizen | UMRN: A1234567"
        for source_path in ("src/guard.test.mjs", "tests/sub/sample.json", r"C:\repo\fixtures\sample.json"):
            self.assertFalse(pf.check_patient_data(text, source_path=source_path)["blocked"])
            self.assertFalse(pf.check_object_patient_data({"body": text}, source_path=source_path)["blocked"])
            self.assertTrue(pf.check_object_patient_data({"body": text}, source_path=source_path,
                                                        tier="paperclip_write")["blocked"])
            self.assertTrue(pf.check_object_patient_data({"body": text, "source_path": source_path})["blocked"])
        for source_path in ("source/sample.json", "fixtures/../patients/sample.json", "src/guard.spec.mjs"):
            self.assertTrue(pf.check_patient_data(text, source_path=source_path)["blocked"])
        invalid_spec = {**pf.load_patient_spec(), "synthetic_fixture_path_regex": "["}
        self.assertTrue(pf.check_patient_data(text, source_path="tests/fixture.json", spec=invalid_spec)["blocked"])


    def test_uuid_first_group_is_not_a_umrn(self):
        # Paperclip task ids are UUIDs; a first group like d5872133 is a letter plus seven digits.
        uuid_text = "Test note on task d5872133-18e1-40d4-8f1f-0cc9a6d479d2 for Jane Citizen"
        for tier in (None, "paperclip_write"):
            kwargs = {} if tier is None else {"tier": tier}
            self.assertFalse(pf.check_patient_data(uuid_text, **kwargs)["blocked"])
        # A real UMRN next to a name still blocks, also when a UUID is nearby.
        real = "Patient: Jane Citizen, UMRN A1234567, task d5872133-18e1-40d4-8f1f-0cc9a6d479d2"
        self.assertTrue(pf.check_patient_data(real)["blocked"])
        self.assertTrue(pf.check_patient_data(real, tier="paperclip_write")["blocked"])
        self.assertTrue(pf.check_patient_data("Patient: Jane Citizen d5872133")["blocked"])

    def test_uuid_letter_letter_joins_are_not_a_umrn(self):
        # Fake task ids with a letter-letter join at each inner hyphen (2nd, 3rd, 4th; the 1st follows a digit here).
        ids = (
            "d5872133-18ea-b0d4-8f1f-0cc9a6d479d2",
            "d5872133-18e1-40da-bf1f-0cc9a6d479d2",
            "d5872133-18e1-40d4-8f1e-ecc9a6d479d2",
            "D5872133-18EA-B0DA-BF1E-ECC9A6D479D2",
            "a1234567-abcd-efab-cdef-abcdefabcdef",
            "f7654321-000a-b00c-d00e-f00000000000",
        )
        for uuid in ids:
            text = f"Test note on task {uuid} for Jane Citizen"
            with self.subTest(uuid=uuid):
                self.assertFalse(pf.check_patient_data(text)["blocked"])
                self.assertFalse(pf.check_patient_data(text, tier="paperclip_write")["blocked"])

    def test_umrn_near_broken_uuid_still_blocks(self):
        uuid = "d5872133-18ea-b0da-bf1e-ecc9a6d479d2"
        blocked = (
            "Patient: Jane Citizen A1234567",
            "Patient: Jane Citizen d5872133",
            f"Patient: Jane Citizen, UMRN A1234567, task {uuid}",
            f"Patient: Jane Citizen, UMRN {uuid}",
            f"Patient: Jane Citizen A1234567 {uuid}",
            "Patient: Jane Citizen d5872133-18ea-b0da-bf1e-ecc9a6d479d",
            "Patient: Jane Citizen d5872133-18ea-b0da-bf1e",
            "Patient: Jane Citizen d5872133-18ea-b0da-bf1e-ecc9a6d479d2a",
            "Patient: Jane Citizen d5872133-18ea-b0da-bf1e-ecc9a6d479dz",
            "Patient: Jane Citizen d5872133-18ex-b0da-bf1e-ecc9a6d479d2",
            "Patient: Jane Citizen d5872133 -18ea-b0da-bf1e-ecc9a6d479d2",
            "Patient: Jane Citizen d5872133- 18ea-b0da-bf1e-ecc9a6d479d2",
        )
        for text in blocked:
            with self.subTest(text=text):
                self.assertTrue(pf.check_patient_data(text)["blocked"])
                self.assertTrue(pf.check_patient_data(text, tier="paperclip_write")["blocked"])
        # Only A-F can start a UUID, so a G-Z letter plus seven digits blocks even with a UUID-shaped tail.
        for lead in ("Z1234567", "g1234567"):
            with self.subTest(lead=lead):
                text = f"Test note on task {lead}-18ea-b0da-bf1e-ecc9a6d479d2 for Jane Citizen"
                self.assertTrue(pf.check_patient_data(text, tier="paperclip_write")["blocked"])
                self.assertTrue(pf.check_patient_data(f"Patient: Jane Citizen {lead}-18ea-b0da-bf1e-ecc9a6d479d2")["blocked"])

    def test_pin_passcode_keys_in_serialised_json(self):
        must_block = [
            ("json_pin_string", '{"p' + 'in":"48' + '21"}'),
            ("json_pin_number", '{"p' + 'in":48' + '21}'),
            ("json_pin_escaped", '{\\"p' + 'in\\":\\"48' + '21\\"}'),
            ("json_passcode_string", '{"pass' + 'code":"482' + '193"}'),
            ("json_passcode_escaped", '{\\"pass' + 'code\\":\\"482' + '193\\"}'),
            ("json_prefixed_pin", '{"user_p' + 'in":"48' + '21"}'),
        ]
        for label, text in must_block:
            with self.subTest(label=label):
                res = pf.check_patient_data(text, tier="paperclip_write")
                self.assertTrue(res["blocked"], f"must block {label}")
                self.assertIn("secret", res["reasons"])
        for text in ('{"pinned":true}', '{"spin":"x"}', '{"pinned":"1234"}', '{"pin":"x"}', '{"pin":null}', '{"pin_count":"1234"}'):
            with self.subTest(text=text):
                self.assertFalse(pf.check_patient_data(text, tier="paperclip_write")["blocked"])

    def test_brace_inside_plain_text_passcode_is_kept(self):
        blocked = [
            ("brace_inside_passcode", 'pass' + 'code=ab}Cd' + '1234'),
            ("brace_then_tail", 'pass' + 'code: hun' + 'ter2}tail'),
            ("json_pin_number_spaced", '{"p' + 'in": 48' + '21 }'),
            ("json_pin_number_then_key", '{"p' + 'in":48' + '21,"x":1}'),
        ]
        for label, text in blocked:
            with self.subTest(label=label):
                res = pf.check_patient_data(text, tier="paperclip_write")
                self.assertTrue(res["blocked"], f"must block {label}")
                self.assertIn("secret", res["reasons"])
        t1, _ = pf.redact_patient_data('pass' + 'code: hun' + 'ter2}tail', tier='store_send', replacement='[X]')
        self.assertNotIn('tail', t1)
        self.assertNotIn('}', t1)
        t2, _ = pf.redact_patient_data('pass' + 'code=ab}Cd' + '1234', tier='store_send', replacement='[X]')
        self.assertNotIn('Cd1234', t2)
        t3, _ = pf.redact_patient_data('{"p' + 'in":48' + '21}', tier='store_send', replacement='[X]')
        self.assertTrue(t3.endswith('}'))
        self.assertNotIn('4821', t3)

    def test_password_and_secret_keys_in_serialised_json(self):
        v = 'Made-Up-' + 'Value-1'
        must_block = [
            ("json_password_plain", '{"pass' + 'word":"' + v + '"}'),
            ("json_password_escaped", '{\\"pass' + 'word\\":\\"' + v + '\\"}'),
            ("json_password_escaped_spaced", '{\\"pass' + 'word\\": \\"' + v + '\\", \\"x\\":1}'),
            ("json_prefixed_password_escaped", '{\\"db_pass' + 'word\\":\\"' + v + '\\"}'),
            ("json_api_key_escaped", '{\\"api_' + 'key\\":\\"' + v + '\\"}'),
            ("json_token_escaped", '{\\"to' + 'ken\\":\\"' + v + '\\"}'),
        ]
        for label, text in must_block:
            with self.subTest(label=label):
                res = pf.check_patient_data(text, tier="paperclip_write")
                self.assertTrue(res["blocked"], f"must block {label}")
                self.assertIn("secret", res["reasons"])
        must_pass = [
            '{\\"pass' + 'word_hint\\":\\"' + v + '\\"}',
            '{\\"pass' + 'word\\":\\"short\\"}',
            '{\\"pass' + 'word\\":\\"changeme\\"}',
            '{\\"pass' + 'word\\":\\"<redacted>\\"}',
            '{\\"pass' + 'word\\":null}',
            '{\\"pass' + 'word\\":\\"\\"}',
            '{\\"next_page_to' + 'ken\\":\\"' + v + '\\"}',
            '{"pass' + 'word_hint":"' + v + '"}',
        ]
        for text in must_pass:
            with self.subTest(text=text):
                self.assertFalse(pf.check_patient_data(text, tier="paperclip_write")["blocked"])

    def test_prose_secrets_and_false_positives(self):
        must_block = [
            ("prose_password_is", "pass" + "word is " + "Hun" + "ter2abc"),
            ("prose_password_is_colon", "Your pass" + "word is: " + "Xy7!" + "kQ9z"),
            ("prose_password_is_quoted", 'The pass' + 'word is "' + 'mysecret' + 'phrase"'),
            ("prose_passphrase_is", "Your pass" + "phrase is: " + "correct-" + "horse-99"),
            ('hyphenated words', 'The pass' + 'word is ' + 'blue' + '-horse-battery'),
            ('hyphenated words and number', 'The pass' + 'word is ' + 'blue' + '-horse-42'),
            ('capital before a description word', 'The pass' + 'word is ' + 'Blue' + '-protected'),
            ('words around a known pair', 'The pass' + 'word is ' + 'blue' + '-user-supplied'),
            ('digits before a description word', 'The pass' + 'word is ' + 'tige' + 'r7-protected'),
            ('ordinary word before a description word', 'The pass' + 'word is ' + 'hors' + 'e-protected'),
            ('four parts ending in a description word', 'The pass' + 'word is ' + 'my-b' + 'lue-horse-protected'),
            ('description word then more', 'The pass' + 'word is ' + 'user' + '-supplied-99'),
            ('description after a colon', 'The pass' + 'word is: ' + 'hors' + 'e-protected'),
            ('quoted description', 'The pass' + 'word is "' + 'hors' + 'e-protected"'),
            ('default account word', 'The pass' + 'word is ' + 'admi' + 'n-default'),
            ("passcode_colon_digits", "Pass" + "code: " + "482" + "193"),
            ("passcode_is_digits", "Your pass" + "code is " + "482" + "193."),
            ("passcode_colon_mixed", "Pass" + "code: " + "Xy7!" + "kQ9z"),
            ("pin_colon_4_digits", "P" + "IN: " + "48" + "21"),
            ("pin_is_4_digits", "Your P" + "IN is " + "48" + "21"),
            ("pin_code_colon", "P" + "IN code: " + "482" + "193"),
            ("pin_hash_digits", "P" + "IN #" + "48" + "21"),
            ("auth_bearer_long", "Authori" + "zation: Bear" + "er " + "m7KpQ2vX9" + "rL4wN8zB3cF"),
            ("auth_bearer_short", "Authori" + "zation: Bear" + "er " + "Ab12Cd" + "34Ef"),
            ("auth_bearer_quoted_token", 'Authori' + 'zation: Bear' + 'er "' + 'm7KpQ2vX9' + 'rL4wN8zB3cF"'),
            ("auth_bearer_json_header", '{"Authori' + 'zation": "Bear' + 'er ' + 'Ab12Cd' + '34Ef"}'),
            ("bracket_prefix_bypass_token", "to" + "ken=[x]" + "Ab12Cd" + "34Ef"),
            ("bracket_prefix_bypass_prose", "pass" + "word is [REDACTED]" + "Ab12Cd" + "34Ef"),
        ]
        for label, text in must_block:
            with self.subTest(label=label):
                res = pf.check_patient_data(text, tier="paperclip_write")
                self.assertTrue(res["blocked"], f"must block {label}")
                self.assertIn("secret", res["reasons"])
        self.assertTrue(pf.check_object_patient_data({"pin": "48" + "21"}, tier="paperclip_write")["blocked"])
        self.assertTrue(pf.check_object_patient_data({"user_pin": "48" + "21"}, tier="paperclip_write")["blocked"])
        self.assertTrue(pf.check_object_patient_data({"passcode": "482" + "193"}, tier="paperclip_write")["blocked"])
        self.assertTrue(pf.check_object_patient_data({"login_passcode": "482" + "193"}, tier="paperclip_write")["blocked"])
        self.assertTrue(pf.check_object_patient_data({"Authorization": "Bear" + "er " + "Ab12Cd" + "34Ef"}, tier="paperclip_write")["blocked"])
        self.assertFalse(pf.check_object_patient_data({"pin": 12}, tier="paperclip_write")["blocked"])
        self.assertFalse(pf.check_object_patient_data({"authorization": "required"}, tier="paperclip_write")["blocked"])

        must_pass = [
            "password reset done",
            "your password was changed",
            "PIN code sent to your phone",
            "The password is required for login.",
            "The password is (optional).",
            "The password is (required)",
            "password is x\u00a0yz1234",
            "Your password is incorrect.",
            "Your password is expired.",
            "The password is encrypted in transit.",
            "The password is case-sensitive.",
            "The password is user-supplied.",
            "The password is bcrypt-hashed before storage.",
            "The staging password is operator-only.",
            "The password is sha-256-hashed, then stored.",
            "The passphrase is well-protected.",
            "The passcode is server-generated.",
            "The password is 12-character minimum.",
            "The password is [REDACTED]",
            "Your password is: [REDACTED]",
            "Your password is: [patient details removed]",
            "Passcode: [REDACTED]",
            "PIN: [REDACTED]",
            "PIN: required",
            "PIN: 12",
            "PIN code is sent to your phone",
            "Authorization: Bearer <token>",
            "Authorization: Bearer [REDACTED]",
            "Authorization: Bearer $API_TOKEN",
            "Authorization: Bearer your-token-here",
            "Authorization: Bearer process.env.API_TOKEN",
        ]
        for text in must_pass:
            with self.subTest(text=text):
                res = pf.check_patient_data(text, tier="paperclip_write")
                self.assertFalse(res["blocked"], f"must pass: {text} ({res['reasons']})")

    def test_100kb_linear_timing(self):
        import time
        inputs = [
            "a-" * 50_000,
            "password is " * 8_500,
            "password is" + (" " * 100_000),
            "Passcode: " * 10_000,
            "PIN: " * 20_000,
            "Authorization: Bearer \n" * 4_500,
            "password reset done; your password was changed; PIN code sent to your phone. " * 1_350,
        ]
        for idx, text in enumerate(inputs):
            self.assertGreaterEqual(len(text), 100_000)
            t0 = time.perf_counter()
            res = pf.check_patient_data(text, tier="paperclip_write")
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            self.assertFalse(res["blocked"], f"input {idx} unexpectedly blocked: {res['reasons']}")
            self.assertLess(elapsed_ms, 500.0, f"100 KB input {idx} took {elapsed_ms:.1f}ms")


class AdversarialInputTimingTests(unittest.TestCase):
    """B3 K8 (JOSA-1166): crafted 100 KB inputs must be screened in well under a second on every route.

    Each input is made-up text of one shape that used to take seconds to forever (cubic or quadratic regex scans). The
    verdict must also stay correct: padding never hides a real finding, and a harmless pad never creates one.
    """

    N = 100_000
    LIMIT_SECONDS = 0.5

    @staticmethod
    def _repeat(unit: str, size: int = 100_000) -> str:
        return (unit * (size // len(unit) + 1))[:size]

    def _inputs(self) -> dict[str, str]:
        n, rep = self.N, self._repeat
        return {
            'whitespace after "UMRN:"': 'UMRN:' + ' ' * n,
            'whitespace after "UMRN #"': 'UMRN #' + ' ' * n + 'x',
            'whitespace after "MRN"': 'MRN' + ' ' * n,
            'repeated "a-b-"': rep('a-b-'),
            'repeated "a-b-" then a secret word': rep('a-b-') + 'tok' + 'en=abcdefghijkl',
            'capital word plus apostrophes before a UMRN': 'UMRN A1234567 ' + rep("Ab'"),
            'capital word plus apostrophes before DOB': rep("Ab'") + ' DOB',
            'many PEM BEGIN lines': rep('-----BEGIN PRIVATE KEY-----\n'),
            'many PEM BEGIN lines then one END': rep('-----BEGIN PRIVATE KEY-----\n', n - 40) + '-----END PRIVATE KEY-----',
            'names next to numbers': rep('Jane Citizen A1234567 '),
            'repeated URL scheme characters': rep('a.'),
            'URL scheme characters then "://"': rep('a.', n - 20) + '://u:pw1234@host',
            'whitespace after "BSB"': 'BSB' + ' ' * n,
            'whitespace after "TFN"': 'TFN' + ' ' * n,
            'whitespace after "medicare"': 'medicare' + ' ' * n,
            'whitespace after "passport"': 'passport' + ' ' * n,
            'whitespace after "account no"': 'account no' + ' ' * n,
            'whitespace after "IBAN"': 'IBAN' + ' ' * n,
            'whitespace after "MHA order"': 'MHA order' + ' ' * n,
            'whitespace after "DOB"': 'DOB' + ' ' * n,
            'whitespace after "NDIS"': 'NDIS' + ' ' * n,
            'whitespace after "IHI"': 'IHI' + ' ' * n,
            'whitespace after "DVA"': 'DVA' + ' ' * n,
            'capitalised words': rep('Ab Cd '),
            'upper-case words with apostrophes': rep("AB'"),
            'lower-case label names': rep('re: jane '),
            'names before labelled numbers': rep('jane citizen | mrn: 1234567 '),
        }

    def _routes(self):
        def read(t):
            return pf.check_patient_data(t, tier='read')

        def store_send(t):
            return pf.check_patient_data(t, tier='store_send')

        def paperclip(t):
            return pf.check_patient_data(t, tier='paperclip_write')

        def strict_store_send(t):
            os.environ['HARDSTOPS_STRICT'] = '1'
            try:
                return pf.check_patient_data(t, tier='store_send')
            finally:
                os.environ.pop('HARDSTOPS_STRICT', None)

        def core(t):
            return pf.find_core_spans(t)

        def redact(t):
            return pf.redact_patient_data(t, tier='store_send')

        return {'read': read, 'store_send': store_send, 'paperclip_write': paperclip, 'strict': strict_store_send, 'core': core, 'redact': redact}

    def test_each_100kb_input_is_fast_on_every_route(self):
        import time
        slow = []
        for label, text in self._inputs().items():
            self.assertGreaterEqual(len(text), self.N - 100, label)
            for route, fn in self._routes().items():
                started = time.perf_counter()
                fn(text)
                took = time.perf_counter() - started
                if took >= self.LIMIT_SECONDS:
                    slow.append(f'{label} / {route}: {took * 1000:.0f} ms')
        self.assertEqual(slow, [])

    def test_padding_does_not_hide_findings(self):
        pad = ' ' * 50_000
        cases = {
            'umrn near a name': (pad + 'Patient: Jane Citizen UMRN A1234567', ('read', 'store_send', 'paperclip_write'), False),
            'secret after a long name-like run': (self._repeat('a-b-', 50_000) + 'pass' + 'word=hunter2hunter2', ('store_send',), True),
            'url password after scheme characters': (self._repeat('a.', 50_000) + '://user:pw1234@host', ('store_send',), True),
            'private key after many BEGIN lines': (self._repeat('-----BEGIN PRIVATE KEY-----\n', 50_000) + 'x', ('store_send',), True),
            'bsb after spaces': ('BSB' + pad + '123-456', ('store_send',), True),
            'bank number after label and spaces': ('BSB:' + pad + '123456', ('store_send',), True),
            'tfn after spaces': ('TFN' + pad + '123 456 782', ('store_send',), True),
            'name before dob after a long capital run': (self._repeat("Ab'", 50_000) + ' Jane Citizen DOB 01/02/1980 A1234567', ('paperclip_write',), False),
        }
        for label, (text, tiers, core_only) in cases.items():
            for tier in tiers:
                with self.subTest(case=label, tier=tier):
                    res = pf.check_patient_data(text, tier=tier)
                    self.assertTrue(res['blocked'])
        # A harmless pad stays allowed.
        for tier in ('read', 'store_send', 'paperclip_write'):
            for text in (self._repeat('a-b-', 100_000), self._repeat('Ab Cd ', 100_000), 'UMRN' + ' ' * 100_000, 'DOB' + ' ' * 100_000):
                with self.subTest(tier=tier, text=text[:12]):
                    self.assertFalse(pf.check_patient_data(text, tier=tier)['blocked'])

    def test_many_names_and_numbers_block_with_every_span_found(self):
        text = self._repeat('Jane Citizen A1234567 ', 40_000)
        res = pf.check_patient_data(text, tier='paperclip_write')
        self.assertTrue(res['blocked'])
        redacted, reasons = pf.redact_patient_data(text, tier='paperclip_write')
        self.assertTrue(reasons)
        self.assertNotIn('A1234567', redacted)
        self.assertNotIn('Citizen', redacted)

    def test_scanned_patterns_match_the_regexes_they_replace(self):
        """The code-scanned patterns give the same matches as the regexes they replaced, on short generated strings."""
        import random
        old_url = re.compile(r'\b[a-z][a-z0-9+.-]*://[^\s/@:<>"\'`]*:([^\s/@<>"\'`]+)@', re.I | re.A)
        old_assign = re.compile(
            r'\b((?:[A-Za-z][A-Za-z0-9]*[_-])*(?:api[_-]?key|access[_-]?key[_-]?id|secret[_-]?access[_-]?key|access[_-]?token|auth[_-]?token|refresh[_-]?token'
            r'|token|password|passwd|pwd|secret|client[_-]?secret|private[_-]?key))["\']?\s*[:=]\s*("(?:[^"\\\n]|\\.)*"|\'(?:[^\'\\\n]|\\.)*\'|[^\s,;"\'`<>]+)',
            re.I | re.A,
        )
        old_pem = re.compile(r'-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----(?:[\s\S]*?-----END (?:[A-Z0-9]+ )*PRIVATE KEY-----)?', re.A)
        old_dob = re.compile(
            r'\b' + pf._PP_CAP_WORD + r'(?:\s*[,(]\s*|\s+)(?:' + pf._ci('DOB') + r'|D\.O\.B\.?)(?![A-Za-z])'
        )
        rng = random.Random(1166)
        alphabets = ["aAbB'-_ :=\n1", "AbDOBdob ,(\n'", "token_-aA=: \n\"'1", "a-://:@x. 1Ab", "-BEGINPRIVATEKEYEND\n ", "AB' \u00e9\u00a0\u2019-"]
        for _ in range(4000):
            text = ''.join(rng.choice(rng.choice(alphabets)) for _ in range(rng.randint(1, 36)))
            self.assertEqual([(m.start(), m.end(), m.group(1)) for m in old_url.finditer(text)],
                             [(h.start(), h.end(), h.group(1)) for h in pf._url_password_matches(text)], text)
            self.assertEqual([(m.start(), m.end(), m.group(1), m.group(2)) for m in old_assign.finditer(text)],
                             [(h.start(), h.end(), h.group(1), h.group(2)) for h in pf._assign_matches(text)], text)
            self.assertEqual([(m.start(), m.end()) for m in old_pem.finditer(text)], pf._pem_spans(text, *pf._CORE_KEY_BLOCKS[0]), text)
            self.assertEqual([(m.start(), m.end()) for m in old_dob.finditer(text)], pf._cap_word_before_dob_spans(text), text)

    def test_umrn_typed_with_a_space_or_hyphen_beside_a_name(self):
        # Every name and number here is made up.
        must_block = [
            'Jane Citizen UMRN A 1234567',
            'Jane Citizen UMRN A-1234567',
            'Jane Citizen, A 1234567',
            'Jane Citizen, A-1234567',
            'Jane Citizen UMRN A123 4567',
            'Jane Citizen UMRN A123-4567',
            'Jane Citizen A123-4567',
            'Jane Citizen A123 4567',
            'Jane Citizen UMRN 123 4567',
            'Jane Citizen UMRN 123-4567',
            'Jane Citizen MRN: 12 34 567',
            'Patient: Jane Citizen (A 1234567) reviewed',
            'Jane Citizen UMRN: A\xa01234567',
            'Jane Citizen UMRN A\u20111234567',
            'A-1234567 Jane Citizen',
            'Re Jane Citizen\nUMRN A 123 4567',
            'Jane Citizen UMRN 1234567',
            'Jane Citizen A1234567',
            'Jane Citizen A - 1234567',
            'Jane Citizen A-123-4567',
            'Jane Citizen A 1234 567',
            'Jane Citizen A 12 34 567',
            'Jane Citizen A 1 2 3 4 5 6 7',
            'Jane Citizen UMRN A-123-4567',
            'Jane Citizen MRN: 12 34 56 78',
            'Jane Citizen URN no. 123 4567',
            'Jane Citizen UMRN 123 - 4567',
            '{"patient_name":"Jane Citizen","umrn":"a1234567"}',
            '{"patient_name":"Jane Citizen","mrn": 1234567}',
            '{\\"patient_name\\":\\"Jane Citizen\\",\\"umrn\\":\\"a1234567\\"}',
            'Jane Citizen UMRN A\u2009123\u20094567',
        ]
        must_pass = [
            'Jane Citizen phone 9224 1234',
            'Jane Citizen T 9224 1234',
            'Jane Citizen M 0412 345 678',
            'Jane Citizen on 2026-12-22',
            'Jane Citizen MRN reviewed 2026-12-22',
            'Jane Citizen UMRN 2026-12-22',
            'Jane Citizen UMRN 2026 - 12 - 22',
            'Smith J 2019 234 Lancet',
            'Jane Citizen 3f2a1b4c-b123-4567-8abc-1234567890ab',
            'Jane Citizen vitamin B 12 dose 100 mg',
            'Jane Citizen Form 1A 2026',
            'UMRN A 1234567',
            'A-1234567 is a made up id',
            'Jane Citizen took lithium 450 mg at 8 am',
            'Jane Citizen Section A 100-200',
            'Plan B 2025-2026 Jane Citizen',
            'Jane Citizen PR 1234',
            'Jane Citizen paid a 1 200 000 grant',
            'Jane Citizen Q4 2026-27 roster',
            'Jane Citizen B 2026-12-22',
            'Jane Citizen order AB 1234567',
            'Jane Citizen A1234567890',
            'Jane Citizen ref 550e8400-e29b-41d4-a716-446655440000',
            'Jane Citizen INV-M1670-032',
            'Jane Citizen account S-1-5-32-544',
            'Jane Citizen account S-1-5-80-3139',
            'Perth WA 6000 Jane Citizen ph 08 9224 1234',
            'Jane Citizen ICD F 32.1, F 33.2',
            '{"name":"Jane Citizen","umrn":"2026-12-22"}',
            '{"name":"Jane Citizen","mrn":null,"pages":1234567}',
        ]
        for tier in ('paperclip_write', 'store_send'):
            for text in must_block:
                self.assertTrue(pf.check_patient_data(text, tier=tier)['blocked'], (tier, text))
                self.assertNotRegex(pf.redact_patient_data(text, tier=tier)[0], r'\d{4,}', (tier, text))
            for text in must_pass:
                self.assertFalse(pf.check_patient_data(text, tier=tier)['blocked'], (tier, text))
        split = pf.redact_object_patient_data({'name': 'Jane Citizen', 'mrn': 'A123 4567', 'note': 'lithium level'})
        self.assertNotRegex(json.dumps(split), r'123|4567')

    def test_core_filter_catches_tax_and_medicare_numbers_in_json(self):
        # Every number here is made up.
        must_block = [
            '{"medicare":"2123456701"}',
            '{"medicareNumber":"2123456701"}',
            '{"tfn":"123456782"}',
            '{"tfn":" 123456782"}',
            '{"tfn":["123456782","987654321"]}',
            '{"tfn":[null, 123456782]}',
            '{"tfn":[{"n":1},"987654321"]}',
            '{"medicare":[["n/a"],["2123456701"]]}',
            '{"tfn":"\u202f123456782"}',
            '{"tfn":["123456782","[unknown]","987654321"]}',
            '{"tfn":["[unknown]","987654321"]}',
            '{"medicare":["{none}","2123456701"]}',
            '{\\"tfn\\":[\\"[unknown]\\",\\"987654321\\"]}',
            '{"tfn":["a \\"]\\" b","987654321"]}',
            '{"tfn":["it\'s [x]","987654321"]}',
            "{'tfn':['[x]','987654321']}",
            '{"tfn":[\'open, 987654321 [x]',
            '{"medicare":["n/a","2123456701","3123456701"]}',
            '{"tfn":"\xa0123456782"}',
            '{"medicare": [ "2123456701" ]}',
            '{\\"tfn\\":[\\" 123 456 782\\"]}',
            '{"taxFileNumber":"123 456 782"}',
            '{"tax_file_number": 123456782}',
            '{"medicare_no":"2123 45670 1"}',
            '{"medicareCardNumber":"2123456701"}',
            '{\\"tfn\\":\\"123456782\\"}',
            "{'medicare': '2123456701'}",
        ]
        must_pass = [
            '{"id":"123456782"}',
            '{"run_id":2123456701}',
            '{"medicare":true}',
            '{"medicareItem":"80010"}',
            '{"medicare_item_count":2123456701}',
            '{"tfn":null}',
            '{"tfn_valid":123456782}',
            '{"tfn":[null,"redacted"]}',
            '{"tfn":[],"id":123456782}',
            '{"medicare":[80010,80110]}',
            '{"note \\"tfn":123456782}',
            '{"note \'tfn":123456782}',
            '{"note \'medicare":2123456701}',
            '{"note \'tfn":["123456782"]}',
            '{"tfn":["[none]"],"id":["123456782"]}',
            '{"note \\"medicare":"2123456701"}',
            '{"has_tfn":123456782}',
            '{"previous tfn":123456782}',
            '{"item.medicare":2123456701}',
            '{"medicareUrl":"2123456701"}',
            '{"medicare":"https://x/2123456701"}',
            '{"tfn":"redacted"}',
            '{"tfn":"123"}',
            '{"medicare_rebate":"2123.45"}',
            '{"job":"2123456701","note":"medicare rebate query"}',
            '{"phone":"0412345678"}',
            '{"tfn":"123456782-abc"}',
            '{"medicare_batch":"2123456701"}',
            '{"clinical":"Medicare item 291 needs a GP referral"}',
        ]
        for text in must_block:
            for tier in ('paperclip_write', 'store_send'):
                res = pf.check_patient_data(text, tier=tier)
                self.assertTrue(res['blocked'], (tier, text))
        self.assertTrue(pf.check_patient_data('Jane Citizen Medicare 2123 45670 1', tier='paperclip_write')['blocked'])
        for text in must_pass:
            self.assertFalse(pf.check_patient_data(text, tier='paperclip_write')['blocked'], text)
        for value in ({'tfn': '123456782'}, {'tfn': '\u00a0123456782'}, {'medicare': ['2123456701']}, {'taxFileNumber': 123456782}, {'medicare': '2123456701'},
                      {'medicareCardNumber': '2123456701'}, {'medicare-number': '2123456701'}, {'medicare number': '2123456701'}, {'a': [{'medicare_no': '2123 45670 1'}]}):
            self.assertTrue(pf.check_object_patient_data(value, tier='paperclip_write')['blocked'], value)
        for value in ({'tfn': None}, {'tfn': 'redacted'}, {'id': 123456782}, {'medicareItem': '80010'}, {'item.medicare': 2123456701}, {'medicare': True}):
            self.assertFalse(pf.check_object_patient_data(value, tier='paperclip_write')['blocked'], value)

    def test_proximity_spans_match_the_pairwise_rule(self):
        import random
        rng = random.Random(7)
        for _ in range(600):
            a = [(s_, s_ + rng.randint(1, 12)) for s_ in (rng.randint(0, 400) for _ in range(rng.randint(0, 8)))]
            b = [(s_, s_ + rng.randint(1, 12)) for s_ in (rng.randint(0, 400) for _ in range(rng.randint(0, 8)))]
            dist = rng.choice((0, 5, 40, 200))
            pairwise = set()
            for x in a:
                for y in b:
                    if pf._span_distance(x, y) <= dist:
                        pairwise.update((x, y))
            self.assertEqual(set(pf._find_proximity_spans(a, b, dist)), pairwise)

    def test_hospital_number_and_umrn_is_labels(self):
        """"hospital number" and "UMRN is" count as labels beside a name, and never alone (kept in step with the JS test)."""
        must_block = [
            "Jane Citizen, hospital number 1234567",
            "Jane Citizen hospital no. 1234567",
            "Jane Citizen Hospital No: 1234567",
            "Jane Citizen UMRN is 1234567",
            "Jane Citizen, MRN is 1234567",
            "Jane Citizen's hospital number is 1234567",
            "Patient: Jane Citizen, Hospital Number: 123456",
            "{\"name\":\"Jane Citizen\",\"hospital_number\":\"1234567\"}",
            "Jane Citizen hospital ID 1234567",
            "JANE CITIZEN HOSPITAL NUMBER 1234567",
        ]
        must_pass = [
            "hospital number 1234567",
            "Hospital Number 1234567",
            "HOSPITAL NUMBER 1234567",
            "The Hospital Number is 1234567",
            "UMRN is 1234567",
            "Dr Jane Citizen, hospital number 9224 2244",
            "Jane Citizen hospital number 08 9224 2244",
            "Jane Citizen works at the hospital, number 12",
            "Jane Citizen: the hospital number is unknown",
            "Royal Perth Hospital No 5 ward",
            "Jane Citizen, hospital no 12 bed",
            "Jane Citizen visited hospital 1234567",
            "MRN is the medical record number. Jane Citizen wrote this.",
            "HOSPITAL ID 1234567",
            "Royal Perth Hospital Number 1234567",
        ]
        for tier in ("paperclip_write", "store_send", "read"):
            for text in must_block:
                with self.subTest(tier=tier, text=text):
                    self.assertTrue(pf.check_patient_data(text, tier=tier)["blocked"])
            for text in must_pass:
                with self.subTest(tier=tier, text=text):
                    self.assertFalse(pf.check_patient_data(text, tier=tier)["blocked"])

    def test_masking_keeps_the_medicine_and_the_dose(self):
        cases = [
            ("Jane Citizen A1234567 Lithium Carbonate 450 mg bd", "Lithium Carbonate 450 mg bd"),
            ("Sodium Valproate 500 mg bd, Jane Citizen, UMRN A1234567", "Sodium Valproate 500 mg bd"),
            ("Jane Citizen MRN 1234567 5 mg diazepam", " 5 mg diazepam"),
            ("Jane Citizen UMRN A1234567 2.5 mg", " 2.5 mg"),
            ("Jane Citizen MRN 1234567 50 000 IU", " 50 000 IU"),
            ("JANE CITIZEN ZUCLOPENTHIXOL DECANOATE 200 MG IM A1234567", "ZUCLOPENTHIXOL DECANOATE 200 MG IM"),
            ("Midazolam 5 mg IM Jane Citizen A1234567", "Midazolam 5 mg IM"),
        ]
        for tier in ("paperclip_write", "store_send", "read"):
            for text, kept in cases:
                with self.subTest(tier=tier, text=text):
                    out = pf.redact_patient_data(text, tier=tier)[0]
                    self.assertIn(kept, out)
                    self.assertNotRegex(out.lower(), "citizen|1234567")
        for tier in ("paperclip_write", "store_send"):
            # A Medicare number is masked and the dose after it stays (31 Dec 2026).
            self.assertEqual(pf.redact_patient_data("Medicare 2345 67890 1 5 mg", tier=tier)[0], "[PATIENT_REDACTED] 5 mg")

    def test_no_digit_of_the_number_shows_beside_a_dose(self):
        for text, want in [
            ("Patient: Jane Citizen, MRN 123456-78 500 mg", "[PATIENT_REDACTED], [PATIENT_REDACTED] 500 mg"),
            ("Patient: Jane Citizen, MRN 123456 78 500 mg", "[PATIENT_REDACTED], [PATIENT_REDACTED] 500 mg"),
            ("Patient: Jane Citizen, MRN 123456 7 500 units", "[PATIENT_REDACTED], [PATIENT_REDACTED]"),
        ]:
            for tier in ("paperclip_write", "store_send", "read"):
                with self.subTest(tier=tier, text=text):
                    self.assertEqual(pf.redact_patient_data(text, tier=tier)[0], want)

    def test_a_dose_in_parts_is_never_cut(self):
        for text in [
            "Jane Citizen MRN 1234567 2.5-5 mg nocte",
            "Jane Citizen MRN 1234567 5-10 mg nocte",
            "Jane Citizen MRN 1234567 5 to 10 mg nocte",
            "Jane Citizen MRN 1234567 5 – 10 mg nocte",
            "Jane Citizen MRN 1234567 5 or 10 mg nocte",
            "Jane Citizen MRN 1234567 1/2 tab nocte",
            "Jane Citizen MRN 1234567 1 ½ tabs nocte",
            "Jane Citizen MRN 1234567 1 1/2 tabs nocte",
            "Jane Citizen MRN 1234567 2 × 5 mg nocte",
            "Jane Citizen MRN 1234567 2.5 nocte",
            "Jane Citizen MRN 1234567 1 500 mg nocte",
            "Jane Citizen MRN 1234567 2·5 mg nocte",
            "Jane Citizen MRN 1234567 1⁄2 tab nocte",
            "Jane Citizen MRN 1234567 1-½ tab nocte",
            "Jane Citizen MRN 1234567 5--10 mg nocte",
            "Jane Citizen MRN 1234567 5 mgs-10 mgs nocte",
            "Jane Citizen MRN 1234567 5 increasing to 10 mg nocte",
            "Jane Citizen MRN 1234567 5 and then 10 mg nocte",
            "Jane Citizen MRN 1234567 2 and a half tabs nocte",
            "Jane Citizen MRN 1234567 5, 10 or 15 mg nocte",
            "Jane Citizen MRN 1234567 5, 10, or 15 mg nocte",
            "Jane Citizen MRN 1234567 5 - to - 10 mg nocte",
            "Jane Citizen MRN 1234567 2 .5 mg nocte",
            "Jane Citizen MRN 1234567 5 titrated to 10 mg nocte",
            "Jane Citizen MRN 1234567 1&frac12; tabs nocte",
            "Jane Citizen MRN 123456 5-10 mg nocte",
            "Jane Citizen MRN 1234567 5, 10 mg nocte",
            "Jane Citizen MRN 1234567 5;10 mg nocte",
            "Jane Citizen MRN 1234567 5 ; 7.5 mg nocte",
            "Jane Citizen MRN 1234567 5, 10, 15 mg nocte",
            "Jane Citizen MRN 1234567 5, 10 mg/kg nocte",
            "Jane Citizen MRN 1234567 2 point 5 mg nocte",
            "Jane Citizen MRN 1234567 0 decimal 25 mg nocte",
            "Jane Citizen MRN 1234567 5 or possibly 10 mg nocte",
            "Jane Citizen MRN 1234567 5 to ten mg nocte",
            "Jane Citizen MRN 1234567 5(10) mg nocte",
            "Jane Citizen MRN 1234567 5 (five) mg nocte",
            "Jane Citizen MRN 1234567 5 (max 10) mg nocte",
            "Jane Citizen MRN 1234567 1 thousand units nocte",
            "Jane Citizen MRN 1234567 2 hundred and fifty mg nocte",
            "Jane Citizen MRN 1234567 0 point two five mg nocte",
            "Jane Citizen MRN 1234567 5 to twenty five mg nocte",
            "Jane Citizen MRN 1234567 5 to twenty-five mg nocte",
            "Jane Citizen MRN 1234567 5 to one hundred twenty mg nocte",
            "Jane Citizen MRN 1234567 5 to one hundred and twenty mg nocte",
            "Jane Citizen MRN 1234567 2 hundred fifty mg nocte",
            "Jane Citizen MRN 1234567 5 to eighteen mg nocte",
            "Jane Citizen MRN 1234567 5 (5-10) mg nocte",
            "Jane Citizen MRN 1234567 5 (max. 10) mg nocte",
            "Jane Citizen MRN 1234567 5 {10} mg nocte",
            "Jane Citizen MRN 1234567 5 vs 10 mg nocte",
            "Jane Citizen MRN 1234567 5 maybe 10 mg nocte",
            "Jane Citizen MRN 1234567 5, about 10 mg nocte",
            "Jane Citizen MRN 1234567 1'000 mg nocte",
            "Jane Citizen MRN 1234567 5|0 mg nocte",
            "Jane Citizen MRN 1234567 1 in 1000 1 mL nocte",
            "Jane Citizen MRN 1234567 1:1000 0.5 mL nocte",
            "Jane Citizen MRN 123456 10^6 units nocte",
        ]:
            for tier in ("paperclip_write", "store_send", "read"):
                with self.subTest(tier=tier, text=text):
                    self.assertEqual(pf.redact_patient_data(text, tier=tier)[0], "[PATIENT_REDACTED] [PATIENT_REDACTED] nocte")
            out = pf.redact_object_patient_data({"name": "Jane Citizen", "note": text[13:]})
            self.assertEqual(out["value"]["note"], pf.PATIENT_MASK + " nocte", text)
        for text, kept in [
            ("Jane Citizen MRN 1234567 2 x 5 mg", " 2 x 5 mg"),
            ("Jane Citizen MRN 1234567 2.5 mg", " 2.5 mg"),
            ("Jane Citizen A1234567 5-10 mg", " 5-10 mg"),
            ("Jane Citizen MRN 123 4567 - 5 mg", " - 5 mg"),
            ("Jane Citizen MRN 1234567, 5-10 mg", ", 5-10 mg"),
            ("Jane Citizen MRN 1234567 5mg-10mg", " 5mg-10mg"),
            ("Jane Citizen MRN 123 456 7, 10 mg", ", 10 mg"),
            ("Jane Citizen MRN 123 456 7; 10 mg", "; 10 mg"),
            ("Jane Citizen MRN 1234567 5; 10 days", "; 10 days"),
            ("Jane Citizen MRN 1234567 5, seen (two) days later", ", seen (two) days later"),
            ("Jane Citizen MRN 1234567 (10) mg", " (10) mg"),
        ]:
            for tier in ("paperclip_write", "store_send", "read"):
                with self.subTest(tier=tier, text=text):
                    self.assertEqual(pf.redact_patient_data(text, tier=tier)[0], "[PATIENT_REDACTED] [PATIENT_REDACTED]" + kept)

    def test_a_long_list_of_dose_changes_is_never_cut_inside_a_figure(self):
        steps = " ".join(f"to {135 + 25 * i} mg" for i in range(30))
        for k in range(40):
            text = f"Jane Citizen MRN 1234567 5-10{'0' * k} mg {steps} nocte"
            self.assertEqual(pf.redact_patient_data(text)[0], "[PATIENT_REDACTED] [PATIENT_REDACTED] nocte")

    def test_a_field_hidden_whole_because_of_a_long_dose_still_is(self):
        for dose in ("1 000 000 units", "1-10 000 units", "5-10-000 mL"):
            value = {"umrn": f"Patient Jane Citizen MRN 1234567 {dose}, sister mary ph 0412/345/678", "body": "UMRN 299524", "patient": "Bob Smythe"}
            self.assertEqual(pf.redact_object_patient_data(value)["value"]["umrn"], pf.PATIENT_MASK, dose)
            self.assertEqual(pf.redact_object_patient_data({"list": [value]})["value"]["list"][0]["umrn"], pf.PATIENT_MASK, dose)

    def test_masking_the_whole_dose_never_lets_a_refused_call_through(self):
        value = {"title": "Jane Citizen ID 7654321", "body": "token=MRN 1234567 5-10 mg"}
        self.assertTrue(pf.redact_object_patient_data(value)["blocked"])

    def test_surnames_that_look_like_dose_words_stay_masked(self):
        for text in [
            "Patient: Jane Im, UMRN A1234567",
            "Midazolam 5 mg Im Jane, UMRN A1234567",
            "Patient: Jane May Lithium Carbonate 450 mg, UMRN A1234567",
            "Lithium Carbonate May Jane A1234567",
            "Patient: May West Lithium Carbonate, UMRN A1234567",
            "Jane May Lithium Carbonate West A1234567",
            "JANE IM A1234567",
            "A1234567 Im Jane",
            "MRN 1234567 Im Jane",
            "Jane Po UMRN A1234567",
            "Jane Consta A1234567",
            "Jane Depot A1234567 5 mg",
            "Jane Pr, 5 mg, UMRN A1234567",
            "Jane McCillin A1234567",
        ]:
            for tier in ("paperclip_write", "store_send", "read"):
                with self.subTest(tier=tier, text=text):
                    out = pf.redact_patient_data(text, tier=tier)[0]
                    self.assertNotRegex(out.lower(), r"\b(?:jane|may|west|im|po|consta|depot|pr|mccillin|1234567)\b")

    def test_accented_letters_do_not_hide_a_name_or_number(self):
        for text in ('Jane Citizen G1234567\u00e9', 'Name: Jane Garc\u00eda G1234567', 'Jane Garc\u00eda, UMRN 1234567'):
            for tier in ('paperclip_write', 'store_send', 'read'):
                with self.subTest(tier=tier, text=text):
                    self.assertNotIn('1234567', pf.redact_patient_data(text, tier=tier)[0])
        out = pf.redact_object_patient_data({'title': 'URN#(c694 2241)', 'body': 'Name: Jane Garc\u00eda'})
        self.assertNotIn('2241', json.dumps(out['value']))

    def test_other_scripts_digits_and_letters_stay_hidden(self):
        # Hidden before accented letters were read the JavaScript way, so still hidden.
        for text, number in (
            ('Jane Citizen UMRN \uff11\uff12\uff13\uff14\uff15\uff16\uff17 seen', '\uff13\uff14\uff15'),
            ('Jane Citizen MRN \u0661\u0662\u0663\u0664\u0665\u0666\u0667', '\u0663\u0664\u0665'),
            ('Jane Citizen URN 9615 46 10\u00b5g', '9615'),
            ('Jane Citizen URN 2015 46 10\u00b5g', '2015'),
        ):
            for tier in ('paperclip_write', 'store_send', 'read'):
                with self.subTest(tier=tier, text=text):
                    self.assertNotIn(number, pf.redact_patient_data(text, tier=tier)[0])
        out = pf.redact_object_patient_data({'name': 'Jane Citizen', 'mrn': '\uff11\uff12\uff13\uff14\uff15\uff16\uff17'})
        self.assertNotIn('\uff13\uff14\uff15', json.dumps(out['value'], ensure_ascii=False))

    def test_seeing_more_names_never_masks_or_refuses_less(self):
        # Refused before the accented name was seen, so still refused.
        self.assertTrue(pf.redact_object_patient_data(
            {'name': 'Mr John Example', 'mrn': 'b7068\u200b350', 'note': 'Name: Jane Garc\u00eda\n"mrn":"[b9099767]"'})['blocked'])
        out = pf.redact_object_patient_data({'patient': 'c1128874) 1 - Name: Jane Garc\u00eda', 'umrn': 'A0158861\n8-20ml'})
        self.assertNotIn('0158861', json.dumps(out['value']))

    def test_number_formats_shared_with_the_js_filter(self):
        path = pathlib.Path(__file__).resolve().parent / 'fixtures' / 'patient-filter-number-formats.json'
        for case in json.loads(path.read_text(encoding='utf-8'))['cases']:
            for tier in case.get('tiers', ('paperclip_write', 'store_send', 'read')):
                with self.subTest(case=case['id'], tier=tier):
                    text = pf.redact_patient_data(case['text'], tier=tier)[0]
                    blocked = pf.check_patient_data(case['text'], tier=tier)['blocked']
                    if case['want'] == 'pass':
                        self.assertFalse(blocked)
                    elif case['want'] == 'hide':
                        self.assertTrue(blocked)
                        left = ''.join(ch for ch in text if ch.isdigit())
                        # Every digit left must be one the case expects to see ("left": the dose or date after the number).
                        self.assertEqual(left, case.get('left', ''))
                    else:
                        self.assertIn(case['keep'], text)

    def test_reading_more_spellings_never_shows_or_allows_more(self):
        path = pathlib.Path(__file__).resolve().parent / 'fixtures' / 'patient-filter-number-formats.json'
        for record in json.loads(path.read_text(encoding='utf-8'))['records']:
            with self.subTest(record=record['id']):
                env = {'HARDSTOPS_STRICT': '1'} if record.get('strict') else {}
                with unittest.mock.patch.dict(os.environ, env):
                    out = pf.redact_object_patient_data(record['value'], **({'tier': record['tier']} if 'tier' in record else {}))
                self.assertEqual(out['blocked'], record.get('refused', False))
                for part in record.get('gone', ()):
                    self.assertNotIn(part, json.dumps(out['value']))

    def test_key_formats_shared_with_the_js_filter(self):
        path = pathlib.Path(__file__).resolve().parent / 'fixtures' / 'patient-filter-key-formats.json'
        sets = {
            'a': 'abcdefghjkmnpqrstuvwxyzABCDEFGHJKMNPQRSTUVWXYZ23456789', 'U': 'ABCDEFGHJKMNPQRSTUVWXYZ23456789',
            'h': '0123456789abcdef', 'd': '123456789', 'B': 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567',
            'b': 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/',
        }

        def make(kind, n):
            return ''.join(sets[kind][(i * 7 + 3) % len(sets[kind])] for i in range(n))

        def fill(template):
            template = template.replace('{uuid}', '-'.join(make('h', n) for n in (8, 4, 4, 4, 12)))
            return re.sub(r'\{([aUhdbB])(\d+)\}', lambda m: make(m.group(1), int(m.group(2))), template)

        for case in json.loads(path.read_text(encoding='utf-8'))['cases']:
            text = fill(''.join(case['template']))
            with self.subTest(case=case['id']):
                self.assertEqual(pf.check_patient_data(text, tier='store_send')['blocked'], case['want'] == 'hide')
                if 'gone' in case:
                    at = text.index(fill(case['gone']))
                    end = at + len(fill(case['gone']))
                    spans = [span for found in pf.find_core_spans(text).values() for span in found]
                    self.assertTrue(any(s <= at and e >= end for s, e in spans), 'the mask must cover all of it')

    def test_private_key_is_masked_to_its_own_last_line(self):
        first, last = (f'-----{word} RSA PRIVATE ' + 'KEY-----' for word in ('BEGIN', 'END'))
        for inside in ('Private-' + 'MAC: 0a1b', last.replace('KEY', 'KEY BLOCK')):
            with self.subTest(inside=inside):
                text = pf.redact_patient_data(f'{first}\nabc\n{inside}\nmadeUpBody\n{last} after', tier='store_send')[0]
                self.assertNotIn('madeUpBody', text)
                self.assertTrue(text.endswith(' after'))

    def test_a_medicare_number_in_its_own_field_is_masked_with_the_name(self):
        """30 Dec 2026 review: masking across fields hides the Medicare number too, not only the name."""
        for value in ({'name': 'Zorblat Quenneth', 'medicare': '2123 45670 1'}, {'name': 'Zorblat Quenneth', 'medicareNumber': 2123456701}, {'name': 'Zorblat Quenneth', 'umrn': 'A7316482', 'medicare': '2123.45670.1'}, {'name': 'Zorblat Quenneth', 'umrn': 'A7316482', 'note': 'Medicare 2123\u00a045670\u00a01'}):
            out = pf.redact_object_patient_data(value)
            self.assertFalse(out['blocked'])
            self.assertNotIn('2123', json.dumps(out['value']))
            self.assertNotIn('Quenneth', json.dumps(out['value']))

    def test_a_dose_in_web_text_is_whole_or_hidden(self):
        for text, want in (
            ("MRN 1234567&nbsp;1&nbsp;000 units", "# #&nbsp;1&nbsp;000 units"),
            ("MRN 1234567&nbsp;5<b>-10</b> mg", "# #"),
            ("MRN 1234567</td><td>5 mg", "# #</td><td>5 mg"),
            ("MRN 1234567</td><td>2</td><td>5 mg", "# #</td><td>2</td><td>5 mg"),
            ("MRN 123&nbsp;4567&nbsp;2.5&nbsp;mg", "# #&nbsp;2.5&nbsp;mg"),
            ("MRN \uff11\uff12\uff13\uff14\uff15\uff16\uff17 5-10 mg", "# #"),
            ("MRN</td><td>1234567</td><td>2.5 mg", "# #</td><td>2.5 mg"),
            ("</td><td>Hosp No</td><td>1234567</td><td>5 mg", "#</td><td>5 mg"),
            ("</td><td>MRN =</td><td>1234567", "# </td><td>#"),
            ("</td><td>MRN</td><td>123/4567", "# </td><td>#"),
            ("</td><td>Hosp No</td><td>200-200-400 mg", "Jane Citizen </td><td>Hosp No</td><td>200-200-400 mg"),
            ("</td><td>Hosp No</td><td>200/200/400mg", "Jane Citizen </td><td>Hosp No</td><td>200/200/400mg"),
            ("</td><td>Hosp No</td><td>1000/125/5 mg", "Jane Citizen </td><td>Hosp No</td><td>1000/125/5 mg"),
            ("</td><td>Hosp No</td><td>1000-1500 mg", "Jane Citizen </td><td>Hosp No</td><td>1000-1500 mg"),
            ("</td><td>Hosp No</td><td>200000 units", "Jane Citizen </td><td>Hosp No</td><td>200000 units"),
            ("</td><td>Hosp No</td><td>200 000 units", "Jane Citizen </td><td>Hosp No</td><td>200 000 units"),
            ("</td><td>Hosp No</td><td>2500/125 mg", "Jane Citizen </td><td>Hosp No</td><td>2500/125 mg"),
            ("</td><td>Hosp No</td><td>200000 to 300000 units", "Jane Citizen </td><td>Hosp No</td><td>200000 to 300000 units"),
            ("</td><td>Hosp No</td><td>100-200-62.5 mg", "Jane Citizen </td><td>Hosp No</td><td>100-200-62.5 mg"),
            ("</td><td>MRN</td><td>1000000 units", "Jane Citizen </td><td>MRN</td><td>1000000 units"),
            ("</td><td>Hosp No</td><td>1234-567-5 mg", "#-5 mg"),
            ("</td><td>MRN</td><td>123-4567 Day 3", "# </td><td># Day 3"),
            ("</td><td>MRN</td><td>123-4567<br>Day 3", "# </td><td>#<br>Day 3"),
            ("</td><td>MRN</td><td>1234-567 L ward", "# </td><td># L ward"),
            ("</td><td>MRN</td><td>803-435<br>mL", "# </td><td>#<br>mL"),
            ("</td><td>MRN</td><td>1234/567 NG feeds", "# </td><td># NG feeds"),
            ("</td><td>MRN</td><td>123-4567 NG tube", "# </td><td># NG tube"),
            ("</td><td>MRN</td><td>803-435 unit record", "# </td><td># unit record"),
            ("</td><td>MRN</td><td>123/4567 daily obs", "# </td><td># daily obs"),
            ("</td><td>MRN</td><td>4000/500 mg", "Jane Citizen </td><td>MRN</td><td>4000/500 mg"),
            ("</td><td>MRN</td><td>1000-1500 units", "Jane Citizen </td><td>MRN</td><td>1000-1500 units"),
        ):
            for tier in ('store_send', 'paperclip_write'):
                with self.subTest(text=text, tier=tier):
                    self.assertEqual(pf.redact_patient_data(f'Jane Citizen {text}', tier=tier, replacement='#')[0], want)


# Same cases as test-patient-filter.mjs.
MADE_UP = {
    'pass': ['UMRN 0000000 Jane Citizen', 'Safety Gate Fixture UMRN: 00000000', 'Jane Citizen dummy UMRN 1234567', 'Case Fixture | placeholder MRN: 1234567',
    'pay with 4242 4242 4242 4242', 'Card 4111-1111-1111-1111 exp 12/29', '4242424242424242'],
    'hold': ['Jane Citizen UMRN 1234567', 'Jane Citizen UMRN A0000000', 'Jane Citizen dummy UMRN A1234567', 'UMRN 0000001 Jane Citizen', 'Jane Citizen blood test UMRN 1234567', 'Jane Citizen urine sample MRN 1234567', 'dummy UMRN 2345678 Jane Citizen',
    'UMRN 0000000 7654321 Jane Citizen', 'UMRN 0000000, UMRN 7654321 Jane Citizen', 'UMRN 0000000 / A7654321 Jane Citizen', 'UMRN 0000000, really 76 54 321, Jane Citizen',
    'dummy\nUMRN 1234567 Jane Citizen', 'Patient: Jane Citizen UMRN 0000000', 'CITIZEN, Jane UMRN 0000000', 'Mrs Citizen dummy UMRN 1234567', 'jane citizen umrn 0000000',
    'Citizen DOB 01/02/1990 UMRN 0000000', 'Card 4000 0566 5566 5556', 'Card 4242 4242 4242 4242 or 5555 5555 5555 4444', 'Card 4242 4242 4242 4259'],
}


class MadeUpNumberTests(unittest.TestCase):
    def test_made_up_numbers_pass_and_real_shapes_hold(self):
        for want, texts in ((False, MADE_UP['pass']), (True, MADE_UP['hold'])):
            for text in texts:
                for tier in ('paperclip_write', 'store_send'):
                    with self.subTest(text=text, tier=tier):
                        self.assertIs(pf.check_patient_data(text, tier=tier)['blocked'], want)


if __name__ == '__main__':
    suite = unittest.TestSuite([
        unittest.defaultTestLoader.loadTestsFromTestCase(StructuredPatientFilterTests),
        unittest.defaultTestLoader.loadTestsFromTestCase(AdversarialInputTimingTests),
        unittest.defaultTestLoader.loadTestsFromTestCase(MadeUpNumberTests),
    ])
    if not unittest.TextTestRunner(verbosity=0).run(suite).wasSuccessful():
        raise SystemExit(1)
    raise SystemExit(main())
