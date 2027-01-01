#!/usr/bin/env node
// Josh's approval route records a yes here. Each call needs Josh's signed approval record, bound by scope to this exact
// job or address, so an agent cannot grant itself a lookup or a new mail contact by running the script. Two kinds count:
//   - a v2 record of his typed words (Ed25519, verified with the public keys in OWNER_APPROVAL_PUBKEYS_PATH by
//     scripts/admin-broker/owner-record.mjs). scope.targets names each scope below and scope.steps the command. A card tap
//     is refused, and a v2 record never falls back to the HMAC check.
//   - a legacy record (R38/R41, verified with HERMES_APPROVAL_HMAC_KEY and JOSH_APPROVER_ID).
//   node scripts/record-guard-approval.mjs --approval <record.json> [--agent <id>] lookup-job <task-or-session-id> [hours]
//       scope guard_lookup_job:<id>; one yes covers read-only patient lookups for that job (G13)
//   node scripts/record-guard-approval.mjs --approval <record.json> [--agent <id>] mail-contact <address> [address...]
//       scope guard_mail_contact:<address> for every address; one yes per new address for replies and invites (G12)
// A v2 record also needs the calling agent's id, from --agent or OWNER_APPROVAL_AGENT.
import { readFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';
import { verifyApproval } from '../hardstops.mjs';
import { loadOwnerPublicKeys, verifyOwnerApprovalV2 } from './admin-broker/owner-record.mjs';

const WA_HEALTH_ADDR_RE = /@(?:[a-z0-9-]+\.)*health\.wa\.gov\.au$/i;
const isObject = (v) => v !== null && typeof v === 'object' && !Array.isArray(v);

export function approvalScopes(kind, rest) {
  if (kind === 'lookup-job' && rest[0]) return [`guard_lookup_job:${rest[0]}`];
  if (kind === 'mail-contact' && rest.length) return rest.map((a) => `guard_mail_contact:${String(a).trim().toLowerCase()}`);
  return null;
}

// Anything shaped like a v2 record is judged only as one.
const isV2Record = (record) => Object.hasOwn(record, 'v') || isObject(record.scope);

function scopeHasWildcard(scope) {
  if (isObject(scope)) return [scope.targets, scope.steps].flat().includes('*');
  if (Array.isArray(scope)) return scope.includes('*');
  return /(?:^|[,\s])\*(?:$|[,\s])/.test(String(scope ?? ''));
}

// What a v2 record must cover for one scope. Patient lookups and WA Health contacts are hard lines: typed words only.
function v2Request(requiredScope) {
  if (requiredScope.startsWith('guard_lookup_job:')) {
    return { target: requiredScope, step: 'lookup-job', hard_line: 'patient-data' };
  }
  return { target: requiredScope, step: 'mail-contact', hard_line: WA_HEALTH_ADDR_RE.test(requiredScope) ? 'wa-health-send' : null };
}

function checkV2(record, scopes, { publicKeys, publicKeysPath, agent, env, now }) {
  if (record.kind !== 'typed') return 'approval_needs_typed_words';
  const keys = publicKeys instanceof Map ? publicKeys : loadOwnerPublicKeys({ path: publicKeysPath, env });
  if (!keys.size) return 'verifier_config_missing';
  for (const requiredScope of scopes) {
    let ver;
    try {
      ver = verifyOwnerApprovalV2(record, v2Request(requiredScope), { publicKeys: keys, agent, now });
    } catch {
      return 'approval_check_failed';
    }
    if (!ver.ok) return ver.reason;
  }
  return null;
}

// Returns null when every scope is covered by a valid, unexpired, signed approval; otherwise the refusal reason.
export function checkApproval(
  record,
  scopes,
  { secretKey, joshApproverId, publicKeys, publicKeysPath, agent, env = process.env, now = Date.now() } = {},
) {
  if (!isObject(record)) return 'approval_missing_or_malformed';
  if (!String(record.expires_at ?? '').trim()) return 'approval_needs_expiry';
  if (scopeHasWildcard(record.scope)) return 'approval_scope_too_broad';
  if (isV2Record(record)) return checkV2(record, scopes, { publicKeys, publicKeysPath, agent, env, now });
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
  const ag = args.indexOf('--agent');
  const agent = ag >= 0 ? args.splice(ag, 2)[1] : process.env.OWNER_APPROVAL_AGENT;
  const [kind, ...rest] = args;
  const scopes = approvalScopes(kind, rest);
  if (!scopes || !approvalPath) {
    console.error('usage: record-guard-approval.mjs --approval <record.json> [--agent <id>] lookup-job <id> [hours] | mail-contact <address>...');
    return 2;
  }
  let record = null;
  try { record = JSON.parse(readFileSync(approvalPath, 'utf8')); } catch { record = null; }
  const refused = checkApproval(record, scopes, {
    secretKey: process.env.HERMES_APPROVAL_HMAC_KEY || undefined,
    joshApproverId: process.env.JOSH_APPROVER_ID || undefined,
    agent,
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
