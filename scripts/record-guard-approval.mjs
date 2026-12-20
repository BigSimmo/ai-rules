#!/usr/bin/env node
// Josh's approval route records a yes here (agents never run this; the state files are write-protected guard state).
//   node scripts/record-guard-approval.mjs lookup-job <task-or-session-id> [hours]   one yes covers read-only patient lookups for that job (G13)
//   node scripts/record-guard-approval.mjs mail-contact <address> [address...]        one yes per new address for replies and invites (G12)
import { recordLookupJobGrant } from '../shared-guard-adapter.mjs';
import { recordKnownContact } from '../mail-guard.mjs';

const [kind, ...rest] = process.argv.slice(2);
if (kind === 'lookup-job' && rest[0]) {
  const grant = recordLookupJobGrant(rest[0], rest[1] ? { hours: Number(rest[1]) } : {});
  console.log(`Patient lookups approved for job ${grant.job_id} until ${grant.expires_at}.`);
} else if (kind === 'mail-contact' && rest.length) {
  console.log(`Recorded: ${recordKnownContact(rest).join(', ') || 'nothing (no valid address)'}`);
} else {
  console.error('usage: record-guard-approval.mjs lookup-job <id> [hours] | mail-contact <address>...');
  process.exitCode = 2;
}
