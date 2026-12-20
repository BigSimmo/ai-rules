#!/usr/bin/env node
// Josh's approval route records a yes here. Each call needs Josh's signed approval record (R38/R41,
// verified with HERMES_APPROVAL_HMAC_KEY and JOSH_APPROVER_ID), bound by scope to this exact job or address,
// so an agent cannot grant itself a lookup or a new mail contact by running the script.
//   node scripts/record-guard-approval.mjs --approval <record.json> lookup-job <task-or-session-id> [hours]
//       scope guard_lookup_job:<id>; one yes covers read-only patient lookups for that job (G13)
//   node scripts/record-guard-approval.mjs --approval <record.json> mail-contact <address> [address...]
//       scope guard_mail_contact:<address> for every address; one yes per new address for replies and invites (G12)
import { readFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';
import { verifyApproval } from '../hardstops.mjs';

export function approvalScopes(kind, rest) {
  if (kind === 'lookup-job' && rest[0]) return [`guard_lookup_job:${rest[0]}`];
  if (kind === 'mail-contact' && rest.length) return rest.map((a) => `guard_mail_contact:${String(a).trim().toLowerCase()}`);
  return null;
}

// Returns null when every scope is covered by a valid, unexpired, signed approval; otherwise the refusal reason.
export function checkApproval(record, scopes, { secretKey, joshApproverId, now = Date.now() } = {}) {
  if (!record || typeof record !== 'object') return 'approval_missing_or_malformed';
  if (!String(record.expires_at ?? '').trim()) return 'approval_needs_expiry';
  if (Array.isArray(record.scope) ? record.scope.includes('*') : /(?:^|[,\s])\*(?:$|[,\s])/.test(String(record.scope ?? ''))) {
    return 'approval_scope_too_broad';
  }
  for (const requiredScope of scopes) {
    const ver = verifyApproval(record, { secretKey, joshApproverId, requiredScope, now });
    if (!ver.ok) return ver.reason;
  }
  return null;
}

async function main(argv) {
  const args = [...argv];
  const at = args.indexOf('--approval');
  const approvalPath = at >= 0 ? args.splice(at, 2)[1] : null;
  const [kind, ...rest] = args;
  const scopes = approvalScopes(kind, rest);
  if (!scopes || !approvalPath) {
    console.error('usage: record-guard-approval.mjs --approval <record.json> lookup-job <id> [hours] | mail-contact <address>...');
    return 2;
  }
  let record = null;
  try { record = JSON.parse(readFileSync(approvalPath, 'utf8')); } catch { record = null; }
  const refused = checkApproval(record, scopes, {
    secretKey: process.env.HERMES_APPROVAL_HMAC_KEY || undefined,
    joshApproverId: process.env.JOSH_APPROVER_ID || undefined,
  });
  if (refused) {
    console.error(`Refused: no valid signed approval from Josh for ${scopes.join(', ')} (${refused}).`);
    return 3;
  }
  if (kind === 'lookup-job') {
    const { recordLookupJobGrant } = await import('../shared-guard-adapter.mjs');
    const grant = recordLookupJobGrant(rest[0], rest[1] ? { hours: Number(rest[1]) } : {});
    console.log(`Patient lookups approved for job ${grant.job_id} until ${grant.expires_at}.`);
  } else {
    const { recordKnownContact } = await import('../mail-guard.mjs');
    console.log(`Recorded: ${recordKnownContact(rest).join(', ') || 'nothing (no valid address)'}`);
  }
  return 0;
}

if (import.meta.url === pathToFileURL(process.argv[1] ?? '').href) {
  process.exitCode = await main(process.argv.slice(2));
}
