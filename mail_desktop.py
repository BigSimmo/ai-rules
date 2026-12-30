"""Local, inert attachment display for a verified private Windows chat session.

Only the trusted chat host supplies the session check and signer. This module
does not accept tool arguments, launch a viewer app or grant send permission.
"""
from hashlib import sha256

from mail_preview import request_permission
from channel_approval import ChannelEvent


def _pages(files, inspect_file):
    for index, (name, data) in enumerate(files, 1):
        content = inspect_file(name, data)
        if not isinstance(content, str) or not content.strip():
            raise ValueError("File inspection incomplete")
        # Show control characters literally, including bidi overrides in names.
        safe = "".join(c if c.isprintable() or c in "\n\t" else ascii(c) for c in content)
        yield f"{index}. {ascii(name)}", f"{len(data)} bytes    SHA-256 {sha256(data).hexdigest()}\n\n{safe}"


def _display(parent, pages, still_private):
    from tkinter import Toplevel, ttk
    from tkinter.scrolledtext import ScrolledText

    window = Toplevel(parent)
    window.withdraw()
    try:
        window.title("Review email attachments")
        window.transient(parent)
        tabs = ttk.Notebook(window)
        tabs.pack(fill="both", expand=True)
        for title, text in pages:
            page = ttk.Frame(tabs)
            body = ScrolledText(page, wrap="word", exportselection=False, width=90, height=28)
            body.pack(fill="both", expand=True)
            body.insert("1.0", text)
            body.configure(state="disabled")
            body.bind("<<Copy>>", lambda _: "break")
            tabs.add(page, text=title)
        accepted = False

        def close_review():
            nonlocal accepted
            accepted = still_private() is True
            window.destroy()

        def check_session():
            try:
                if still_private() is True:
                    window.after(500, check_session)
                    return
            except Exception:
                pass
            window.destroy()

        ttk.Button(window, text="Continue to message preview", command=close_review).pack(pady=8)
        if not tabs.tabs() or still_private() is not True:
            return False
        window.deiconify()
        window.after(500, check_session)
        window.wait_window()
        return accepted
    finally:
        if window.winfo_exists():
            window.destroy()


def preview_in_owner_chat(outlook, entry_id, *, parent, owner_session, channel, chat_id,
                          asked_by, display_private, review_routine):
    """Bind display and reply to the authenticated host session, never an agent flag."""
    from mail_file_inspection import inspect_file

    def private():
        return owner_session(channel, chat_id) is True

    def require_private():
        if not private():
            raise PermissionError("Authenticated private owner session required")

    def show_files(_channel, _chat, files):
        require_private()
        return _display(parent, _pages(files, inspect_file), private)

    def show_message(*args):
        require_private()
        return display_private(*args)

    require_private()
    accept = request_permission(
        outlook, entry_id, channel=channel, chat_id=chat_id, asked_by=asked_by,
        display_private=show_message, review_routine=review_routine,
        inspect_file=inspect_file, show_files_private=show_files)

    def receive(event, **intake):
        require_private()
        if not isinstance(event, ChannelEvent) or (event.channel, event.chat_id) != (channel, chat_id):
            raise PermissionError("Different chat from the private preview")
        return accept(event, **intake)

    return receive


def telegram_owner_reply(message, *, allowed_owners):
    """Use only with the gateway's authenticated inbound Message, never a tool payload."""
    author = message.from_user
    reply = message.reply_to_message
    if (author is None or author.is_bot is not False or message.chat.type != "private"
            or author.id != message.chat.id or str(author.id) not in allowed_owners
            or not message.text or reply is None or message.edit_date is not None
            or message.via_bot is not None or getattr(message, "sender_chat", None)
            or getattr(message, "business_connection_id", None)
            or getattr(message, "is_automatic_forward", False)
            or any(getattr(message, attr, None) is not None for attr in
                   ("forward_origin", "forward_date", "forward_from", "forward_from_chat", "forward_sender_name"))):
        raise PermissionError("An original typed owner reply in the private conversation is required")
    return ChannelEvent(channel="telegram", chat_id=str(message.chat.id), chat_type="private",
                        sender_id=str(author.id), message_id=str(message.message_id),
                        text=message.text, sent_at=message.date.isoformat(), reply_to=str(reply.message_id))
