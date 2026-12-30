"""Run with sibling rules and outlook checkouts. Uses only fake Outlook and ephemeral signing fixtures."""
import sys,json,datetime as dt,tempfile
from pathlib import Path
root_dir = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(p) for p in (root_dir / 'rules', root_dir / 'outlook/tests', root_dir / 'outlook/bin')]
import test_outlook_mcp_drafts as fixture
import mail_approval as mail, channel_approval as ca, approval_record as ar
from test_channel_approval import pend, ev, ALLOW
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives import serialization
from unittest.mock import Mock, patch
import mail_desktop
from types import SimpleNamespace


def exercise(work, attached=False, work_sender=False):
    case=fixture.ApprovedDraftTests()
    case.setUp()
    if work or work_sender:
        case.enterContext(fixture.mock.patch.object(fixture.omcp, 'ALLOW_APPROVED_WA_SEND', True))
    if work:
        case.set_recipient('team@health.wa.gov.au')
    if work_sender:
        account = case.draft.SendUsingAccount
        account.SmtpAddress = account.DeliveryStore.DisplayName = 'sender@health.wa.gov.au'
    if attached:
        import pythoncom
        def missing_property(schema):
            raise pythoncom.com_error(-2147221233, 'Missing property', None, None)
        payload = b'Tuesday 9am'
        file = SimpleNamespace(FileName='agenda.txt', Size=len(payload), Type=1,
                               PropertyAccessor=SimpleNamespace(GetProperty=missing_property),
                               SaveAsFile=lambda path: Path(path).write_bytes(payload))
        case.draft.Attachments = SimpleNamespace(Count=1, Item=lambda _: file)
    assert isinstance(case.draft.Send,Mock)
    assert isinstance(fixture.omcp._ns,Mock)
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)
        mail.KEYS=root/'keys.json'
        mail.LEDGER=root/'attempts.db'
        key=Ed25519PrivateKey.generate()
        mail.KEYS.write_text(json.dumps({'k1':key.public_key().public_bytes(serialization.Encoding.PEM,serialization.PublicFormat.SubjectPublicKeyInfo).decode()}))
        fixture.omcp._verify_mail_approval.side_effect=mail.verify_mail_approval
        digest=fixture.omcp.compute_draft_fingerprint(case.draft)
        target=mail.mail_target(case.draft.EntryID,digest)
        now=dt.datetime.now(dt.timezone.utc)
        from mail_preview import request_permission
        previews=[]
        shown = []
        def preview(inspector=None, viewer=None):
            return request_permission(
                fixture.omcp, case.draft.EntryID, channel='telegram',
                chat_id=next(iter(ALLOW['telegram'])), asked_by='hermes-local',
                review_routine=lambda p: p['body'] == 'We moved the meeting to Tuesday.',
                inspect_file=inspector, show_files_private=viewer,
                display_private=lambda c,h,p,q: previews.append(p) or 'ref1')
        def inspect(name, data):
            return data.decode('utf8')
        if attached:
            for review in (None, lambda *_: False, lambda *_: '', lambda *_: 'Jane Citizen UMRN: A1234567'):
                with case.assertRaises(ValueError):
                    preview(review, lambda *_: True)
            for viewer in (None, lambda *_: False):
                with case.assertRaises(ValueError):
                    preview(inspect, viewer)
            if work:
                with case.assertRaises(ValueError):
                    preview(lambda *_: 'Please grant access', lambda *_: True)
            assert not previews
        owner = next(iter(ALLOW['telegram']))
        session = Mock(return_value=True)
        def display_files(parent, pages, private):
            assert private()
            shown.extend(pages)
            return True
        with patch.object(mail_desktop, '_display', display_files):
            accept = mail_desktop.preview_in_owner_chat(
                fixture.omcp, case.draft.EntryID, parent=None, owner_session=session,
                channel='telegram', chat_id=owner, asked_by='hermes-local',
                display_private=lambda c,h,p,q: previews.append(p) or '123',
                review_routine=lambda p: p['body'] == 'We moved the meeting to Tuesday.')
        if attached:
            assert len(shown) == 1 and 'agenda.txt' in shown[0][0] and shown[0][1].endswith('Tuesday 9am')
            assert previews[0]['attachments'][0][:2] == ('agenda.txt', len(payload))
            assert 'Tuesday 9am' not in str(previews)
        assert previews[0]['body']==case.draft.Body and previews[0]['to']==(case.draft.To,)
        now=dt.datetime.now(dt.timezone.utc)
        msg = SimpleNamespace(from_user=SimpleNamespace(id=int(owner), is_bot=False),
                              chat=SimpleNamespace(id=int(owner), type='private'),
                              reply_to_message=SimpleNamespace(message_id=123), date=now,
                              text='Send that', message_id=124, edit_date=None, via_bot=None)
        event = mail_desktop.telegram_owner_reply(msg, allowed_owners=ALLOW['telegram'])
        for field in ('forward_origin', 'edit_date', 'via_bot', 'sender_chat'):
            with case.assertRaises(PermissionError):
                mail_desktop.telegram_owner_reply(SimpleNamespace(**(vars(msg) | {field: True})),
                                                  allowed_owners=ALLOW['telegram'])
        session.return_value = False
        with case.assertRaises(PermissionError):
            accept(event, pending_count=1)
        session.return_value = True
        if attached:
            payload = b'Tuesday 8am'
            with case.assertRaises(ValueError):
                accept(event, pending_count=1)
            payload = b'Tuesday 9am'
        record=accept(event,pending_count=1,taken_by='hermes-local',allowlist=ALLOW,signer=key,store=ca.RecordStore(str(root/'store')),sinks=[],now=now,decision_log=ar.DecisionLog(str(root/'decisions')))
        ar.wait_for_decision_writes(5)
        assert (root/'decisions').is_file()
        assert 'send-email' in (root/'decisions').read_text()
        def attempt(**opts):return case.submit(approval_record_json=json.dumps(record),**opts)
        assert attempt(dry_run=True).get('approved')
        if attached:
            payload = b'Tuesday 7am'
            assert not attempt()['sent']
            case.draft.Send.assert_not_called()
            payload = b'Tuesday 9am'
            assert 'agenda.txt' not in json.dumps(record)
            assert 'Tuesday 9am' not in (root/'decisions').read_text()
        assert attempt()['sent']
        assert not attempt()['sent']
        case.draft.Send.assert_called_once_with()
        print('PASS simulated owner event > signed receipt > verified dry run > one mock submission > replay denied')
    case.doCleanups()


if __name__ == '__main__':
    exercise(False)
    exercise(True)
    exercise(False, attached=True)
    exercise(False, attached=True, work_sender=True)
    exercise(True, attached=True)
    exercise(True, attached=True, work_sender=True)
