"""In-process bridge for the trusted private chat host. Never expose callbacks as tool inputs."""
from datetime import datetime, timezone
from hashlib import sha256

from channel_approval import Pending, take_approval
from mail_approval import mail_target


def _snapshot(outlook, entry_id, review_routine, inspect_file):
    item = outlook._ns().GetItemFromID(entry_id)
    if item.EntryID != entry_id or not outlook._is_unsent_draft(item) or not item.Recipients.ResolveAll():
        raise ValueError("Unverified draft")
    # Never put raw files in chat, receipts or logs. The local reviewer inspects
    # exactly the payloads used for the signed fingerprint.
    files = outlook._review_draft_attachments(item)
    if len(files) != item.Attachments.Count:
        raise ValueError("Attachment list changed during review")
    digest = outlook.compute_draft_fingerprint(item, reviewed_attachments=files)
    target = mail_target(entry_id, digest)
    routing = tuple((int(r.Type), outlook._recipient_smtp(r)) for r in item.Recipients)
    sender = outlook._smtp(outlook._effective_account(item))
    if not sender or not routing or any(not address or kind not in (1, 2, 3) for kind, address in routing):
        raise ValueError("Unverified routing")
    attachments = tuple((name, len(data), sha256(data).hexdigest()) for name, data in files)
    preview = dict(sender=sender, to=tuple(a for k, a in routing if k == 1),
                   cc=tuple(a for k, a in routing if k == 2), bcc=tuple(a for k, a in routing if k == 3),
                   subject=item.Subject, body=item.Body, html=item.HTMLBody, attachments=attachments)
    wa = any(outlook._is_wa_domain_or_store(a) for _, a in routing)
    # The host must inspect the whole document locally, including OCR or nested
    # items when needed. A boolean, a filename or an incomplete extraction is not a review.
    for name, data in files:
        text = inspect_file(name, data) if inspect_file else None
        if not isinstance(text, str) or not text.strip():
            raise ValueError("Attachment content could not be verified")
        result = outlook._get_patient_filter().check_object_patient_data(
            {"filename": name, "content": text}, tier="store_send")
        if result.get("blocked") is not False:
            raise ValueError("Attachment did not pass the privacy check")
        if wa and (outlook._WA_POLICY_OR_ACCESS_RE.search(text)
                   or review_routine is None
                   or review_routine(dict(preview, reviewed_file=(name, text))) is not True):
            raise ValueError("Attachment purpose is prohibited or unverified")
    if wa and (outlook._WA_POLICY_OR_ACCESS_RE.search(outlook._outbound_text(item))
               or any(outlook._WA_POLICY_OR_ACCESS_RE.search(name) for name, _ in files)
               or review_routine is None
               or review_routine(dict(preview)) is not True):
        raise ValueError("WA Health purpose is prohibited or unverified")
    if digest != outlook.compute_draft_fingerprint(item):
        raise ValueError("Draft changed during preview")
    return preview, target, ("routine-wa-" if wa else "") + target[5:], files


def request_permission(outlook, entry_id, *, channel, chat_id, asked_by, display_private,
                       review_routine=None, inspect_file=None, show_files_private=None):
    """The host supplies a private, inert renderer and independent purpose review.

    Return a closure bound to this display. Only the authenticated event handler
    may call it. No message content is put in the pending record.
    """
    preview, target, binding, files = _snapshot(outlook, entry_id, review_routine, inspect_file)
    question = ("Send this exact routine email to WA Health? Policy and access requests are excluded."
                if binding.startswith("routine-wa-") else "Send this exact email?")
    if files and (show_files_private is None or show_files_private(channel, chat_id, files) is not True):
        raise ValueError("Exact files unavailable for private owner inspection")
    asked = datetime.now(timezone.utc).isoformat()
    ref = display_private(channel, chat_id, preview, question)
    if not isinstance(ref, str) or not ref.strip():
        raise ValueError("No confirmed private preview")
    pending = Pending(ref, channel, chat_id, asked, target, "send-email", question, asked_by,
                      hard_line="wa-health-send", action_digest=binding)

    def accept(event, *, pending_count, **intake):
        _, current_target, current, _ = _snapshot(outlook, entry_id, review_routine, inspect_file)
        if current_target != target or current != binding:
            raise ValueError("Draft changed since preview")
        return take_approval(event, pending, pending_count=pending_count, expected_digest=current, **intake)

    return accept
