// Shared mail guard (lane Q, 22 Nov 2026). A JavaScript port of ~/.claude/hooks/guard-gmail-send.py
// (lane B, stage 1.5) so Claude Code and Codex can run it in the same fail-closed Node process as the
// deletion guard, with no dependency on Hermes's Python. Hard lines H1/H2 (decision D6): no email, reply,
// forward, invitation, mail rule or auto-reply leaves through any tool until Josh confirms the exact message.
// Reading, searching and drafting pass. Agent-to-agent messages (Hermes, Telegram, Crosswalk agent
// numbers) are exempt. Returns a list of reasons; empty means "not a send". The host decides ask or deny.
import { decodeEncodedCommands, deobfuscateShell, extractIexBodies, foldSimpleStringConcat } from './protect-ward-flow.mjs';
import { checkObjectPatientData, describeFilterReasons, hasCoreNonPatientReason, loadWaHealthRoutingSpec, PATIENT_WRITE_TIER } from './patient-filter.mjs';
import { spawnSync } from 'node:child_process';
import { existsSync, mkdirSync, readFileSync, renameSync, writeFileSync } from 'node:fs';
import { homedir } from 'node:os';
import path from 'node:path';

const MAIL_TOOLKIT = '(GMAIL|OUTLOOK|MICROSOFT_OUTLOOK|OFFICE365|EXCHANGE|YAHOO|ZOHO_MAIL|AGENT_MAIL|AGENTMAIL|SENDGRID|MAILGUN|MAILCHIMP|RESEND|POSTMARK|BREVO|SMTP)';
const SLUG_SEND = new RegExp(`^${MAIL_TOOLKIT}_.*(SEND|REPLY|FORWARD|RESPOND)`, 'i');
// Josh, 19 Dec 2026 (guard strip): mail filters, vacation / auto-replies and general mail rules no longer ask. External
// auto-forwarding (a forwarding setting, or a filter or rule that forwards or redirects mail) and send-as / delegate access still do.
// HARDSTOPS_STRICT=1 (the one-step undo) restores the full list.
const strictMail = () => String(process.env.HARDSTOPS_STRICT ?? '').trim() === '1';
const SLUG_RULE_STRICT = /(FILTER|VACATION|AUTO_?REPLY|AUTOMATIC_REPL|AUTO_?FORWARD|FORWARDING|MAIL_RULE|INBOX_RULE|MESSAGE_RULE|MAILBOX_SETTINGS|SEND_AS|DELEGATE)/i;
const SLUG_RULE_CORE = /(AUTO_?FORWARD|FORWARDING|SEND_AS|DELEGATE)/i;
const SLUG_RULE_KIND = /(FILTER|MAIL_RULE|INBOX_RULE|MESSAGE_RULE|MAILBOX_SETTINGS)/i;
const FORWARDS_RE = /forward|redirect/i;
const slugRuleHit = (slug, args) => strictMail()
  ? SLUG_RULE_STRICT.test(slug)
  : SLUG_RULE_CORE.test(slug) || (SLUG_RULE_KIND.test(slug) && FORWARDS_RE.test(JSON.stringify(args ?? {})));
const SLUG_RULE_VERB = /(CREATE|UPDATE|PATCH|SET|ADD|ENABLE|INSERT)/i;
const SLUG_EVENT = /(CALENDAR|OUTLOOK|CALENDLY|TEAMS|ZOOM|MEET).*(CREATE|UPDATE|PATCH|QUICK_ADD|INSERT).*(EVENT|MEETING)|(EVENT|MEETING).*(CREATE|UPDATE|PATCH|INVITE)/i;
const RAW_SEND_STRICT = /(messages\/send|drafts\/send|\/sendMail|\/send\b|\/forward\b|\/reply(All)?\b|createReply|createForward|GMAIL_SEND|GMAIL_REPLY|GMAIL_FORWARD|OUTLOOK_.*SEND|smtplib|sendmail\(|send_message\(|settings\/forwardingAddresses|settings\/filters|settings\/vacation|automaticRepliesSetting|messageRules)/i;
const RAW_SEND_CORE = /(messages\/send|drafts\/send|\/sendMail|\/send\b|\/forward\b|\/reply(All)?\b|createReply|createForward|GMAIL_SEND|GMAIL_REPLY|GMAIL_FORWARD|OUTLOOK_.*SEND|smtplib|sendmail\(|send_message\(|settings\/forwardingAddresses|settings\/autoForwarding)/i;
const RAW_RULE_RE = /(settings\/filters|messageRules|inboxRules)/i;
const RAW_SEND = { test: text => (strictMail() ? RAW_SEND_STRICT.test(text) : (RAW_SEND_CORE.test(text) || (RAW_RULE_RE.test(text) && FORWARDS_RE.test(text)))) };
const NAME_SEND = /(send_?(e?mail|draft|message)?$|forward_?(e?mail|message)?$|reply_?(to_?)?(e?mail|thread|all)?$|respond_to_event|send_mail|forward_mail)/i;
// Josh, 12 Dec 2026: RSVPs to an existing invite notify only the organiser, who invited Josh, so they pass (unless a WA Health address is named); forwarding an invite still asks.
const NAME_RSVP = /^(respond_to_event|respond_event|rsvp|(tentatively_?)?(accept|decline)(_(event|invite|invitation|meeting))?|tentative(ly)?_?(accept)?(_(event|invite|meeting))?)$/i;
const NAME_FWD_EVENT = /forward_?(event|invite|invitation|meeting)$/i;
const NAME_EVENT = /(create|update)[-_]?events?$/i;
const NAME_RULE = /^(?:mail_)?rules?_(?:create|update|add|set)$|^(?:create|update|add|set)_(?:mail_|inbox_|message_)?rules?$/i;
// A send whose mailbox/store/account field names the WA Health mailbox by name (not only by address) is a WA Health send.
const WA_STORE_NAME = /\bwa[\s_-]*health\b|\bhealth[\s_-]*wa\b|healthwa/i;
const namesWaStore = input => input && typeof input === 'object' && !Array.isArray(input)
  && ['store', 'mailbox', 'account', 'from', 'sender', 'send_as', 'sendAs', 'from_store'].some(k => typeof input[k] === 'string' && WA_STORE_NAME.test(input[k]));
const MAILISH_SERVER = /(gmail|outlook|mail|office|microsoft|exchange|calendar|0d04791c)/i;
const AGENT_ADDRESS = /^\d{4}-?\d{4}-?\d{4}-?\d{4}@crosswalk\.to$/i;
// Lane U gap 1 (22 Nov 2026): deleting or trashing mail asks too (a planted instruction could ask a reader to do it).
// Deleting a draft stays ordinary work.
// Josh, 10 Dec 2026: moving mail to Trash / Deleted Items is allowed (it can be undone); permanent deletes, purges and emptying the trash still ask.
const SLUG_DELETE = new RegExp(`^${MAIL_TOOLKIT}_.*(DELETE|PURGE|EMPTY)`, 'i');
const SLUG_DRAFT = /DRAFT|LABEL|UNTRASH/i; // not mail deletes (lane Q review)
const SLUG_MUTATE_DRAFT = new RegExp(`^${MAIL_TOOLKIT}_.*(?:CREATE|UPDATE|NEW|SAVE|EDIT|PATCH|INSERT).*DRAFT`, 'i');
const NAME_DELETE = /(batch_?delete|delete|purge|empty)_?(e?mails?|messages?|threads?|folder|mailbox)?$|delete_(e?mail|message|thread)|empty_?(trash|deleted)/i;
// A send that names a WA Health address anywhere (recipient, sender, copy, or Exchange DN) is refused outright: no approval can allow it.
const WORK_DOMAIN = /@(?:[\w-]+\.)*health\.wa\.gov\.au\b/i;
const EXCHANGE_DN = /\/o=/i;
const WA_ROUTING_SPEC = loadWaHealthRoutingSpec();
const PROHIBITED_WA_ADMIN_RE = new RegExp(WA_ROUTING_SPEC.wa_health_prohibited_recipients_regex, 'i');
const SHA256_HEX_RE = /^[0-9a-f]{64}$/i;

const OUTLOOK_LOCAL_DIRECT_SEND = /^mcp__outlook[-_]local__outlook_(?:send|reply|forward)$/i;
const OUTLOOK_LOCAL_SEND_DRAFT = /^mcp__outlook[-_]local__outlook_send_draft$/i;
const MAIL_DRAFT_TOOL = /^mcp__[^_]+__(?:outlook_(?:draft|draft_update|update_draft)|(?:create|update|new|save)_?draft)$/i;

// Use the installed Outlook server's fingerprint implementation. The probe only reads a saved draft
// from an already running Outlook instance and returns a classification, never message data.
const OUTLOOK_DRAFT_PROBE = String.raw`
import contextlib, json, re, sys

def classify():
    from win32com.client import GetActiveObject
    sys.path.insert(0, sys.argv[1])
    from outlook_mcp import _is_unsent_draft, compute_draft_fingerprint

    request = json.load(sys.stdin)
    session = GetActiveObject('Outlook.Application').GetNamespace('MAPI')
    draft = session.GetItemFromID(request['id'])
    if not _is_unsent_draft(draft):
        return 'unknown'
    if request.get('approval_record_json'):
        from outlook_mcp import approved_draft_preflight
        return 'approved_draft' if approved_draft_preflight(
            draft, request['id'], request['expected_sha256'], request['approval_record_json']
        ) is True else 'unknown'
    origin = draft.Parent.Store
    account = draft.SendUsingAccount
    delivery = account.DeliveryStore
    origin_labels = [str(origin.DisplayName or ''), str(delivery.DisplayName or ''), str(account.SmtpAddress or '')]
    addresses = [str(getattr(draft, field) or '') for field in ('To', 'CC', 'BCC', 'SentOnBehalfOfName')]
    prohibited = re.compile(r'health\.wa\.gov\.au|/o=', re.I)
    if any(prohibited.search(value) for value in origin_labels + addresses):
        return 'wa_health'
    if not origin.StoreID or not delivery.StoreID or not all(origin_labels):
        return 'unknown'
    smtp = re.compile(r'[^@\s<>;,]+@[^@\s<>;,]+\.[^@\s<>;,.]+')
    if not smtp.fullmatch(origin_labels[-1]):
        return 'unknown'
    origin_accounts = [str(a.SmtpAddress or '') for a in session.Accounts
                       if a.DeliveryStore and a.DeliveryStore.StoreID == origin.StoreID]
    if any(prohibited.search(address) for address in origin_accounts):
        return 'wa_health'
    if not origin_accounts or not all(smtp.fullmatch(address) for address in origin_accounts):
        return 'unknown'
    recipients = draft.Recipients
    recipient_count = int(recipients.Count)
    if recipient_count < 1:
        return 'unknown'
    for index in range(1, recipient_count + 1):
        recipient = recipients.Item(index)
        address = str(recipient.Address or '')
        if prohibited.search(address):
            return 'wa_health'
        if (not recipient.Resolved or recipient.AddressEntry.Type != 'SMTP'
                or not smtp.fullmatch(address) or address.lower().endswith('@agentmail.to')):
            return 'unknown'
    if addresses[-1] and addresses[-1].lower() != origin_labels[-1].lower():
        return 'unknown'
    # The service fingerprint tolerates unreadable attachment metadata on previews.
    # A send classification requires that Outlook can read that metadata.
    attachments = draft.Attachments
    for index in range(1, int(attachments.Count) + 1):
        attachment = attachments.Item(index)
        if not attachment.FileName or int(attachment.Size) < 0 or int(attachment.Type) < 0:
            return 'unknown'
    if compute_draft_fingerprint(draft) != request['expected_sha256']:
        return 'unknown'
    return 'non_wa_health'

try:
    with contextlib.redirect_stdout(sys.stderr):
        verdict = classify()
except Exception:
    verdict = 'unknown'
print(verdict)
`;

function probeOutlookDraft(input) {
  if (process.platform !== 'win32') return 'unknown';
  const local = process.env.LOCALAPPDATA || path.join(homedir(), 'AppData', 'Local');
  const bin = path.join(local, 'hermes', 'bin');
  const python = [
    path.join(local, 'Programs', 'Python', 'Python312', 'python.exe'),
    path.join(local, 'hermes', 'hermes-agent', 'venv', 'Scripts', 'python.exe'),
    path.join(local, 'hermes', 'venv', 'Scripts', 'python.exe'),
  ].find(candidate => existsSync(candidate));
  if (!python || !existsSync(path.join(bin, 'outlook_mcp.py'))) return 'unknown';
  const result = spawnSync(python, ['-I', '-B', '-c', OUTLOOK_DRAFT_PROBE, bin], {
    input: JSON.stringify(input), encoding: 'utf8', stdio: ['pipe', 'pipe', 'ignore'],
    cwd: bin, windowsHide: true, timeout: 5000, maxBuffer: 1024,
  });
  return result.status === 0 ? result.stdout.trim() : 'unknown';
}

export function classifyOutlookDraft(request, { probe = probeOutlookDraft } = {}) {
  if (!/^(?:mcp__outlook[-_]local__)?outlook_send_draft$/i.test(request.toolName ?? '')) return 'unknown';
  const input = request.toolInput ?? request.args;
  if (!input || typeof input !== 'object' || Array.isArray(input)) return 'unknown';
  if (/health\.wa\.gov\.au|\/o=/i.test(JSON.stringify(input))) return 'wa_health';
  // The local sender accepts id and expected_sha256. Aliases must never select a different item.
  const { id, expected_sha256: expected } = input;
  if (typeof id !== 'string' || !id.trim() || id.length > 2048 ||
      typeof expected !== 'string' || !SHA256_HEX_RE.test(expected.trim()) ||
      [input.draft_id, input.draftId].some(value => value !== undefined && value !== id)) return 'unknown';
  try {
    const args = { id, expected_sha256: expected.trim().toLowerCase() };
    if (input.approval_record_json !== undefined) {
      const record = input.approval_record_json;
      if (typeof record !== 'string' || !record.trim() || record.length > 16384) return 'unknown';
      return probe({ ...args, approval_record_json: record }) === 'approved_draft' ? 'approved_draft' : 'unknown';
    }
    const result = probe(args);
    return result === 'non_wa_health' || result === 'wa_health' ? result : 'unknown';
  } catch {
    return 'unknown';
  }
}

function namesAgentmailDestination(toolName, input, serialized) {
  if (!AGENTMAIL_DOMAIN.test(serialized)) return false;
  if (!STRUCTURED_OUTLOOK_SEND.test(toolName) || !input || typeof input !== 'object' || Array.isArray(input)) return true;
  const recipients = Array.isArray(input.to) ? input.to : [input.to];
  if (!recipients.length || !recipients.every(address =>
    typeof address === 'string' && address.trim() && !/[\r\n]/.test(address))) return true;

  const { subject, body, ...envelope } = input;
  // Never strip a structured body, suspicious header, or extra envelope data.
  // Address/name aliases, copy lists, sender, store and unknown fields stay checked.
  if ((subject !== undefined && (typeof subject !== 'string' || /[\r\n]/.test(subject))) ||
      (body !== undefined && typeof body !== 'string')) return true;
  return AGENTMAIL_DOMAIN.test(JSON.stringify(envelope));
}

function* walk(value) {
  if (value && typeof value === 'object' && !Array.isArray(value)) {
    for (const [key, item] of Object.entries(value)) { yield [key, item]; yield* walk(item); }
  } else if (Array.isArray(value)) {
    for (const item of value) yield* walk(item);
  }
}
const truthy = v => !(v === null || v === undefined || v === false || v === 0 || v === '' ||
  (Array.isArray(v) && v.length === 0) || (typeof v === 'object' && !Array.isArray(v) && Object.keys(v).length === 0));
function hasAttendees(value) {
  for (const [key, item] of walk(value)) if (typeof key === 'string' && /(attendee|invitee|participant|guest)/i.test(key) && truthy(item)) return true;
  return false;
}
function composioCalls(input) {
  const calls = [];
  if (typeof input.tool_slug === 'string') calls.push([input.tool_slug, input.arguments]);
  if (Array.isArray(input.tools)) for (const item of input.tools)
    if (item && typeof item === 'object' && typeof item.tool_slug === 'string') calls.push([item.tool_slug, item.arguments]);
  return calls;
}


// ---- G12 (Josh, 19 Dec 2026): replies and invites to people Josh already writes to go without asking ------------------
// "Already writes to" = an address on the known-contacts list (guard state under the Hermes run folder, written only by
// Josh's approval route or the `recordKnownContact` helper, never by an agent: see HOOKS.md) or one Josh approved once
// ("ask once, relayed yes accepted"; recordKnownContact keeps one entry per address). A reply that names no recipient
// goes to the existing thread participants, so it passes too; a reply or invite naming any address that is not known still
// asks. Plain sends, forwards, forwarding/auto-forward rules, deletes and every WA Health rule are unchanged.
// HARDSTOPS_STRICT=1 (the same one-step undo as the guard strip) restores asking for every reply and invite.
export function knownContactsPath(env = process.env) {
  const override = String(env.SHARED_GUARD_KNOWN_CONTACTS ?? '').trim();
  if (override && String(env.SHARED_GUARD_TEST ?? '').trim() === '1') return override;
  const home = typeof env.HERMES_HOME === 'string' && env.HERMES_HOME.trim()
    ? env.HERMES_HOME.trim()
    : path.join(env.LOCALAPPDATA || homedir(), env.LOCALAPPDATA ? 'hermes' : path.join('AppData', 'Local', 'hermes'));
  return path.join(home, 'run', 'known-contacts.json');
}
const normAddress = a => String(a ?? '').trim().toLowerCase();
/** Returns a Set of lower-case addresses; an unreadable or malformed file is an empty set (everything asks). */
export function loadKnownContacts(file = knownContactsPath()) {
  try {
    const doc = JSON.parse(readFileSync(file, 'utf8'));
    const out = new Set();
    const add = v => { const a = normAddress(typeof v === 'string' ? v : v?.address); if (/^[^@\s]+@[^@\s]+$/.test(a)) out.add(a); };
    for (const key of ['known', 'addresses']) if (Array.isArray(doc?.[key])) doc[key].forEach(add);
    if (doc?.approved && typeof doc.approved === 'object' && !Array.isArray(doc.approved)) Object.keys(doc.approved).forEach(add);
    return out;
  } catch { return new Set(); }
}
/** Records one approval per address (Josh's yes, or a relayed yes). Called by the approval route, not by agents. */
export function recordKnownContact(addresses, { file = knownContactsPath(), now = new Date() } = {}) {
  let doc = {};
  try { doc = JSON.parse(readFileSync(file, 'utf8')) ?? {}; } catch { doc = {}; }
  if (!doc || typeof doc !== 'object' || Array.isArray(doc)) doc = {};
  if (!doc.approved || typeof doc.approved !== 'object' || Array.isArray(doc.approved)) doc.approved = {};
  const list = (Array.isArray(addresses) ? addresses : [addresses]).map(normAddress).filter(a => /^[^@\s]+@[^@\s]+$/.test(a));
  for (const a of list) if (!doc.approved[a]) doc.approved[a] = now.toISOString();
  mkdirSync(path.dirname(file), { recursive: true });
  const tmp = `${file}.${process.pid}.tmp`;
  writeFileSync(tmp, JSON.stringify(doc, null, 2) + '\n');
  renameSync(tmp, file);
  return list;
}
const EMAIL_RE = /[A-Z0-9._%+'-]+@[A-Z0-9-]+(?:\.[A-Z0-9-]+)+/gi;
const RECIPIENT_KEY = /^(?:to|cc|bcc|reply_?to|recipients?|to_?recipients?|cc_?recipients?|bcc_?recipients?|attendees?|required_?attendees?|optional_?attendees?|invitees?|guests?|participants?)$/i;
// A reply tool: `reply`, `reply_all`, `outlook_reply`, `reply_to_email`. Not send, forward or a draft tool.
const NAME_REPLY = /^(?:[a-z0-9]+_)*reply(?:_?all)?(?:_(?:to_)?(?:e?mail|thread|message))?$/i;
/** True when every address a reply or invite names is already known. A reply that names no recipient cannot be
 *  checked (its thread may include someone new), so it still asks. */
function recipientsAllKnown(input, known) {
  let named = false;
  for (const [key, value] of walk(input)) {
    if (!RECIPIENT_KEY.test(key) || !truthy(value)) continue;
    named = true;
    const text = JSON.stringify(value);
    const found = text.match(EMAIL_RE) ?? [];
    if (!found.length) return false; // a name with no address cannot be checked
    if (!found.every(a => known.has(normAddress(a)))) return false;
  }
  return named;
}

const isComposioTool = name => String(name).toLowerCase().includes('composio');

export function mailReasons(toolName, toolInput) {
  const reasons = [];
  if (typeof toolName !== 'string' || !toolName.startsWith('mcp__')) return reasons;
  const input = toolInput && typeof toolInput === 'object' && !Array.isArray(toolInput) ? toolInput : {};
  const parts = toolName.split('__');
  const server = parts.length > 2 ? parts[1] : '';
  const base = parts[parts.length - 1];
  const lowered = toolName.toLowerCase();

  if (lowered.includes('composio')) {
    for (const [slug, args] of composioCalls(input)) {
      if (SLUG_SEND.test(slug)) reasons.push(`${slug} sends mail`);
      else if (SLUG_DELETE.test(slug) && !SLUG_DRAFT.test(slug)) reasons.push(`${slug} permanently deletes mail`);
      else if (slugRuleHit(slug, args) && SLUG_RULE_VERB.test(slug)) reasons.push(`${slug} changes mail forwarding or mailbox access`);
      else if (SLUG_EVENT.test(slug) && hasAttendees(args)) reasons.push(`${slug} sends an invitation to attendees`);
    }
    if (/(PROXY_EXECUTE|REMOTE_WORKBENCH|REMOTE_BASH)/i.test(base) && RAW_SEND.test(JSON.stringify(input)))
      reasons.push(`${base} contains a mail send, forward, reply or mail-rule call`);
    return reasons;
  }
  if (server === 'crosswalk' || server.includes('crosswalk') || base === 'mail') {
    if (base === 'mail' && ['send', 'reply', 'forward'].includes(String(input.action ?? '').toLowerCase())) {
      const listed = Array.isArray(input.to) ? input.to : [input.to];
      const present = listed.filter(r => r !== null && r !== undefined);
      const allAgents = present.every(r => typeof r === 'string' && AGENT_ADDRESS.test(r.trim()));
      if (!allAgents || !listed.some(truthy)) reasons.push('Crosswalk mail to a person');
    }
    return reasons;
  }
  if (server.includes('hermes') || server.includes('telegram')) return reasons; // agent and operator messaging (D6)
  const rsvp = NAME_RSVP.test(base);
  // Josh, 12 Dec 2026: Teams/chat sends still ask but are named as chat messages, not mail.
  const chatish = /(teams|chat)/i.test(server + '_' + base) && !/mail/i.test(server + '_' + base);
  // Josh, 12 Dec 2026 (review): an RSVP naming a WA Health address or Exchange DN is still mail, so the WA hard deny runs.
  if (rsvp && (WORK_DOMAIN.test(JSON.stringify(input)) || EXCHANGE_DN.test(JSON.stringify(input)))) { reasons.push(`${base} sends mail`); return reasons; }
  if (rsvp) return reasons;
  // Josh, 19 Dec 2026 (guard strip follow-up, core 4): a mail rule made or changed through a named tool (Josh Personal MCP / outlook-local
  // mail_rule_create, mail_rule_update, create_inbox_rule ...) that forwards or redirects mail is external auto-forwarding and asks;
  // other rules (tag, move, flag) pass. HARDSTOPS_STRICT=1 asks on every rule change.
  if (NAME_RULE.test(base) && (strictMail() || FORWARDS_RE.test(JSON.stringify(input)))) { reasons.push(`${base} sets up mail forwarding`); return reasons; }
  if ((NAME_SEND.test(base) || NAME_FWD_EVENT.test(base)) && (MAILISH_SERVER.test(toolName) || /(mail|draft)/i.test(base) || chatish)) reasons.push(chatish ? `${base} sends a Teams/chat message` : `${base} sends mail`);
  else if (NAME_DELETE.test(base) && !/draft|label|event|calendar|untrash/i.test(base) && MAILISH_SERVER.test(toolName)) reasons.push(`${base} permanently deletes mail`);
  else if (NAME_EVENT.test(base) && hasAttendees(input)) reasons.push(`${base} sends an invitation to attendees`);
  return reasons;
}

export function mailMessage(reasons, refused) {
  return 'Mail guardrail: ' + reasons.slice(0, 4).join('; ') + '. Nothing is sent, replied to, forwarded, invited or deleted, ' +
    'and no mail rule is made, until Josh confirms the exact message. Make a draft instead, or show Josh the exact ' +
    'text and let him approve this call.' + (refused ? ' This session cannot show Josh an approval prompt ' +
    '(bypass-permissions mode, or a host that cannot ask), so the call is refused. Josh is away: save it as a draft now ' +
    '(do not retry the send) and tell Josh it is waiting.' : '');
}

/** Decision for a raw hook payload: null, or { reasons, message }. Throws only on a bug (the caller fails closed). */
export function mailDecision(payload, { refused = false, draftClassifier = classifyOutlookDraft, skipPatientCheck = false, knownContacts = null } = {}) {
  if (!payload || typeof payload !== 'object') return null;
  const toolName = String(payload.tool_name ?? payload.toolName ?? '');
  const input = payload.tool_input ?? payload.toolInput;
  const serialized = JSON.stringify(input ?? {});
  const reasons = mailReasons(toolName, input);

  // Local Outlook saves drafts without sending. Its final preflight checks the actual recipients and topic.
  if (!reasons.length) {
    if (/^mcp__outlook[-_]local__outlook_(?:draft|draft_update|update_draft)$/i.test(toolName)) return null;
    const isComposio = toolName.toLowerCase().includes('composio');
    const composioMutatingDraftArgs = isComposio
      ? composioCalls(input ?? {}).filter(([slug]) => SLUG_MUTATE_DRAFT.test(slug)).map(([, args]) => args)
      : [];
    const isDraftTool = MAIL_DRAFT_TOOL.test(toolName)
      || (MAILISH_SERVER.test(toolName) && /draft/i.test(toolName))
      || composioMutatingDraftArgs.length > 0;
    if (isDraftTool) {
      const draftSerialized = composioMutatingDraftArgs.length > 0 ? JSON.stringify(composioMutatingDraftArgs) : serialized;
      if (PROHIBITED_WA_ADMIN_RE.test(draftSerialized)) {
        return {
          reasons: ['prohibited WA Health IT/privacy/mail-management recipient'],
          hard: true,
          message:
            'Mail guardrail: WA Health IT, privacy, governance, and mail management recipients are permanently prohibited on both sends and drafts. Tell Josh; do not retry.',
        };
      }
    }
    return null;
  }

  const isOutlookLocal = /^mcp__outlook[-_]local__/i.test(toolName);
  const isOutlookLocalSend = /^mcp__outlook[-_]local__outlook_send$/i.test(toolName);
  const isNonDelete = reasons.some(r => !/permanently deletes mail/.test(r));
  const storeVal = input && typeof input === 'object' ? input.store : undefined;
  const omittedStoreOnSend = isOutlookLocalSend && !(typeof storeVal === 'string' && storeVal.trim().length > 0);

  // Permanent hard-block on WA Health IT/privacy/mail-management recipients (even post-S3).
  if (isNonDelete && PROHIBITED_WA_ADMIN_RE.test(serialized)) {
    return {
      reasons: [...reasons, 'prohibited_wa_admin_recipient'],
      hard: true,
      message:
        'Mail guardrail: WA Health IT, privacy, governance, and mail management recipients are permanently prohibited on both sends and drafts. Tell Josh; do not retry.',
    };
  }

  // A send that names a WA Health address anywhere (recipient, sender, copy, or Exchange DN on outlook_local)
  // — or omits `store` on outlook_local outlook_send (which defaults to WA Health DEFAULT_STORE) —
  // is refused outright: no approval can allow it (pre-S3).
  if (
    isNonDelete &&
    (WORK_DOMAIN.test(serialized) || (isOutlookLocal && EXCHANGE_DN.test(serialized)) || omittedStoreOnSend || namesWaStore(input))
  )
    return {
      reasons,
      hard: true,
      message: omittedStoreOnSend
        ? 'Mail guardrail: this ' + reasons[0] + ' omits `store`, which defaults to Josh\'s WA Health mailbox. ' +
          "Select the sending account explicitly and prepare a draft for approval."
        : 'Mail guardrail: this ' + reasons[0] + ' and names a WA Health address. ' +
          "This route cannot verify the saved message. Use a guarded Outlook draft. Never send WA Health policy or access requests.",
    };

  // R52 send-after-draft guard on outlook_local.
  if (OUTLOOK_LOCAL_SEND_DRAFT.test(toolName)) {
    const sha = input && typeof input === 'object' ? input.expected_sha256 : undefined;
    if (typeof sha !== 'string' || !SHA256_HEX_RE.test(sha.trim())) {
      return {
        reasons: [...reasons, 'r52_missing_or_invalid_sha256'],
        hard: true,
        message: 'R52: outlook_send_draft requires a valid 64-char SHA-256 fingerprint from preview.',
      };
    }
    let classification = 'unknown';
    try { classification = draftClassifier({ toolName, toolInput: input }); } catch {}
    if (classification === 'approved_draft' && input.approval_record_json) return null;
    if (refused) return { reasons, hard: true, message: mailMessage(reasons, true) };
    if (classification !== 'non_wa_health') {
      return {
        reasons: [...reasons, 'unverified_non_wa_draft'],
        hard: true,
        message: 'Mail guardrail: hold this draft until Outlook verifies the exact message, recipients, topic and signed permission.',
      };
    }
  } else if (OUTLOOK_LOCAL_DIRECT_SEND.test(toolName) && !(input && typeof input === 'object' && input.dry_run === true)) {
    return {
      reasons: [...reasons, 'r52_direct_send_disabled'],
      hard: true,
      message:
        'R52: direct send is disabled; create a draft with outlook_draft, preview it, and use outlook_send_draft with its SHA-256 fingerprint after Josh confirms.',
    };
  }

  // Patient filter on non-Outlook external mail sends: the one shared rule (Josh, 11 Dec 2026), a UMRN/MRN near a
  // likely patient name. Claude Code's hook masks instead (skipPatientCheck) and runs the masking step itself.
  if (isNonDelete && !isOutlookLocal && !skipPatientCheck) {
    const phi = checkObjectPatientData(input, { tier: PATIENT_WRITE_TIER });
    if (phi.blocked) {
      return {
        reasons: [...reasons, ...phi.reasons],
        hard: true,
        message: hasCoreNonPatientReason(phi.reasons)
          ? `Mail guardrail (core content filter): found ${describeFilterReasons(phi.reasons)} (${phi.reasons.join(', ')}). Remove it and send again.`
          : 'Mail guardrail (patient filter): a UMRN/MRN number is next to a likely patient name (' +
            phi.reasons.join(', ') +
            '). Replace the name and number with "[patient details removed]" and send again; a bare number or a name on its own is fine.',
      };
    }
  }

  // G12 remains for calendar invitations only. Replies need exact permission.
  if (!strictMail() && !isComposioTool(toolName) && reasons.every(r => / sends an invitation to attendees$/.test(r))) {
    const known = knownContacts instanceof Set ? knownContacts : loadKnownContacts();
    if (recipientsAllKnown(input, known)) return null;
  }

  return { reasons, message: mailMessage(reasons, refused) };
}

// H1 (1 Dec 2026): block shell/script attempts to send mail directly via Outlook COM,
// direct send_confirmed_draft_by_josh invocation, Python smtplib.SMTP, or Send-MailMessage,
// while keeping read-only search commands and pytest / node test-mail runs working.
const SHELL_MAIL_FAST_RE = /outlook\.application|\.send(?:mail|_message)?\s*\(|send_confirmed_draft_by_josh|\bsmtplib\b|send-mailmessage|gmail\.googleapis\.com|graph\.microsoft\.com|api\.(?:sendgrid\.com|resend\.com|mailgun\.net|postmarkapp\.com)|powershell|pwsh|\biex\b|Invoke-Expression|""|''|\^|`/i;
const SHELL_READONLY_OR_TEST_STMT_RE = /^\s*(?:(?:[A-Za-z_][A-Za-z0-9_]*=\S*\s+)*|(?:\$env:[A-Za-z0-9_]+\s*=\s*\S+\s*;\s*)*)?(?:"[^"]*"|'[^']*'|[^\s;&|]+)?(?:^|[\\/])?(?:pytest(?:\.exe)?|grep|rg|findstr|select-string|sls|cat|get-content|gc|head|tail|echo|write-host|write-output)\b|^\s*(?:"[^"]*"|'[^']*'|[^\s;&|]+)?(?:python[\d.]*|py)(?:\.exe)?\s+(?:-[A-Za-z]+\s+)*-m\s+pytest\b|^\s*(?:"[^"]*"|'[^']*'|[^\s;&|]+)?node(?:\.exe)?\s+(?:--test\b|[^\s;&|]*test[-_][^;\n]*\.m?js\b)|^\s*git\s+(?:diff|log|show|grep|status|blame|commit|tag)\b|^\s*gh\s+pr\s+(?:create|edit|comment|view)\b/i;
const HTTP_ALWAYS_SEND_URL_RE = /(?:gmail\.googleapis\.com\/gmail\/v\d+\/[^/\s"'`]+\/(?:messages|drafts)\/send|graph\.microsoft\.com\/v[\d.]+\/[^/\s"'`]+\/sendMail|api\.sendgrid\.com\/v3\/mail\/send)/i;
const HTTP_POST_SEND_URL_RE = /(?:api\.resend\.com\/emails|api\.mailgun\.net\/v\d+\/[^/\s"'`]+\/messages|api\.postmarkapp\.com\/email(?:\b|\/withTemplate))/i;
const HTTP_WRITE_METHOD_RE = /(?:-X\s*POST\b|--request\s+POST\b|--data(?:-raw|-binary|-urlencode)?\b|--form(?:-string)?\b|(?:^|\s)-[dF]\s|-Method\s+Post\b|requests\.post\s*\(|httpx\.post\s*\(|urllib\.request\.Request\b|method\s*:\s*['"]POST['"])/i;

function splitShellMailStatements(text) {
  const out = [];
  let cur = '', quote = '';
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (quote) {
      cur += c;
      if (c === '\\' && quote === '"') { cur += text[++i] ?? ''; continue; }
      if (c === quote) quote = '';
      continue;
    }
    if (c === '"' || c === "'") { quote = c; cur += c; continue; }
    if (c === '\n' || c === '\r' || c === ';') {
      if (cur.trim()) out.push(cur.trim());
      cur = '';
      continue;
    }
    if ((c === '&' && text[i + 1] === '&') || (c === '|' && text[i + 1] === '|')) {
      if (cur.trim()) out.push(cur.trim());
      cur = '';
      i++;
      continue;
    }
    cur += c;
  }
  if (cur.trim()) out.push(cur.trim());
  return out;
}


function pythonSmtpAliasSend(text) {
  const aliases = new Set();
  for (const m of text.matchAll(/\bimport\s+smtplib(?:\s+as\s+([A-Za-z_][A-Za-z0-9_]*))?/gi)) {
    const mod = m[1] || 'smtplib';
    aliases.add(mod + '.SMTP');
    aliases.add(mod + '.SMTP_SSL');
  }
  for (const m of text.matchAll(/\bfrom\s+smtplib\s+import\s+([^\n;]+)/gi)) {
    for (const part of m[1].split(',')) {
      const mm = /^\s*(SMTP(?:_SSL)?)\s*(?:as\s+([A-Za-z_][A-Za-z0-9_]*))?/i.exec(part);
      if (mm) aliases.add(mm[2] || mm[1]);
    }
  }
  if (!aliases.size || !/\.send(?:mail|_message)\s*\(/i.test(text)) return false;
  for (const alias of aliases) {
    const esc = alias.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    if (new RegExp('\\b' + esc + '\\s*\\(').test(text) || new RegExp('\\b' + esc + '\\s*\\.\\s*send(?:mail|_message)\\s*\\(').test(text)) {
      return true;
    }
  }
  return false;
}

/** Inspect a shell/script command for COM/SMTP/helper mail-send bypasses (H1).
 *  Returns null to allow, or { reasons, hard: true, message } to deny. */
export function shellMailDecision(command, { shell = 'powershell' } = {}) {
  if (typeof command !== 'string' || !command || !SHELL_MAIL_FAST_RE.test(command)) return null;
  const deobf = deobfuscateShell(command, shell);
  const deobfPs = shell === 'powershell' ? deobf : deobfuscateShell(command, 'powershell');
  const enc = decodeEncodedCommands(deobfPs, shell);
  const variants = [command];
  if (deobf !== command) variants.push(deobf);
  if (deobfPs !== command && deobfPs !== deobf) variants.push(deobfPs);
  for (const d of enc.decoded) if (d && !variants.includes(d)) variants.push(d);
  for (const v of [...variants]) {
    for (const body of extractIexBodies(v, 'powershell')) if (body && !variants.includes(body)) variants.push(body);
    if (v.includes('+') && /\b(?:python[\d.]*|py|node|deno|bun)\b/i.test(v)) {
      const folded = foldSimpleStringConcat(v);
      if (folded !== v && !variants.includes(folded)) variants.push(folded);
    }
  }

  const reasons = new Set();
  for (const variant of variants) {
    if (!/outlook\.application|\.send(?:mail|_message)?\s*\(|send_confirmed_draft_by_josh|\bsmtplib\b|send-mailmessage|gmail\.googleapis\.com|graph\.microsoft\.com|api\.(?:sendgrid\.com|resend\.com|mailgun\.net|postmarkapp\.com)/i.test(variant)) continue;
    const stmts = splitShellMailStatements(variant);
    const active = stmts.filter(s => {
      // Allow pytest / node test runners and read-only searches (including safe `| head` / `| Select-Object`) unless running inline code.
      const isSafeHeadPipe = !/[;&]/.test(s) && s.includes('|') && s.split('|').slice(1).every(p => /^\s*(?:head|Select-Object|select)\b/i.test(p));
      if (SHELL_READONLY_OR_TEST_STMT_RE.test(s) && (!/[|&]/.test(s) || isSafeHeadPipe) && !/\$\(|`/.test(s) && !/\s-(?:c|e|command|encodedcommand|enc|ec)\b/i.test(s)) return false;
      return true;
    });
    if (!active.length) continue;
    const combined = active.join('\n');
    if (/outlook\.application/i.test(combined) && /\.send\s*\(/i.test(combined)) {
      reasons.add('shell/script Outlook.Application .Send() mail send');
    }
    if (/\bsend_confirmed_draft_by_josh\b/i.test(combined)) {
      reasons.add('direct shell call to send_confirmed_draft_by_josh');
    }
    if (/\bsmtplib\.SMTP(?:_SSL)?\b/i.test(combined)
      || /(?:__import__|importlib\.import_module)\s*\(\s*['"]smtplib['"]\s*\)/i.test(combined)
      || pythonSmtpAliasSend(combined)) {
      reasons.add('direct Python smtplib.SMTP mail send');
    }
    if (/\bSend-MailMessage\b/i.test(combined)) {
      reasons.add('PowerShell Send-MailMessage call');
    }
    for (const s of active) {
      if (HTTP_ALWAYS_SEND_URL_RE.test(s) || (HTTP_POST_SEND_URL_RE.test(s) && HTTP_WRITE_METHOD_RE.test(s))) {
        reasons.add('direct HTTP mail API send call');
      }
    }
  }
  if (!reasons.size) return null;
  const list = [...reasons];
  return {
    reasons: list,
    hard: true,
    message: 'Mail guardrail: ' + list.join('; ') + '. Shell/script mail sends via COM/SMTP are blocked; create a draft instead and let Josh confirm or send it himself.',
  };
}
