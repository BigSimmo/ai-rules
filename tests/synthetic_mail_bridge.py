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
from unittest.mock import Mock
def exercise(work):
    case=fixture.ApprovedDraftTests()
    case.setUp()
    if work:
        case.set_recipient('team@health.wa.gov.au')
        case.enterContext(fixture.mock.patch.object(fixture.omcp, 'ALLOW_APPROVED_WA_SEND', True))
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
        accept=request_permission(fixture.omcp,case.draft.EntryID,channel='telegram',chat_id=next(iter(ALLOW['telegram'])),asked_by='hermes-local',review_routine=lambda preview: preview['body']=='We moved the meeting to Tuesday.',display_private=lambda c,h,p,q:previews.append(p) or 'ref1')
        assert previews[0]['body']==case.draft.Body and previews[0]['to']==(case.draft.To,)
        now=dt.datetime.now(dt.timezone.utc)
        event=ev(sent_at=now.isoformat(),text='Send that',reply_to='ref1')
        record=accept(event,pending_count=1,taken_by='hermes-local',allowlist=ALLOW,signer=key,store=ca.RecordStore(str(root/'store')),sinks=[],now=now,decision_log=ar.DecisionLog(str(root/'decisions')))
        ar.wait_for_decision_writes(5)
        assert (root/'decisions').is_file()
        assert 'send-email' in (root/'decisions').read_text()
        def attempt(**opts):return case.submit(approval_record_json=json.dumps(record),**opts)
        assert attempt(dry_run=True).get('approved')
        assert attempt()['sent']
        assert not attempt()['sent']
        case.draft.Send.assert_called_once_with()
        print('PASS simulated owner event > signed receipt > verified dry run > one mock submission > replay denied')
    case.doCleanups()


if __name__ == '__main__':
    exercise(False)
    exercise(True)
