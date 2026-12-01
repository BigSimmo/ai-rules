#!/usr/bin/env node
// Maintained source for ~/.codex/hooks/archive-trigger.mjs. No remote writes.
// Exact user shortcuts only. A match selects a procedure, never grants authority.
import {readFileSync, realpathSync} from 'node:fs';
import {fileURLToPath, pathToFileURL} from 'node:url';

const SHORTCUT = /^\s*(?:\/archive|(?:archive|archivise)(?:\s+(?:this|the|our)\s+(?:conversation|chat))?[.!]?)\s*$/i;
const CONTEXT = `<conversation-archive-request>
The message matched the explicit archive shortcut. Apply the current request,
host instructions and existing authority before performing any action.

Before any ledger or memory action, read the current host's installed archive
SKILL.md. Windows Codex uses C:/Users/joshs/.codex/skills/archive/SKILL.md;
the cloud workspace uses ~/.agents/skills/archive/SKILL.md. Apply its full
receipt, deduplication and handoff procedure. If the skill is inaccessible,
report that gap and preserve a pending handoff; do not improvise a save.

Review this conversation for outstanding tasks and eligible durable facts.
Use the existing canonical task ledger contract only within applicable authority:
read a row before updating it, deduplicate existing tasks, keep one project per
task, and report any unsynchronised handoff in the existing checkpoint.
Never mark a task complete without evidence for that claim.

Use exactly the current host's one authorised memory writer. Windows Codex and
Claude Code use their official native Supermemory plugins for automatic
capture/recall; the legacy lifecycle bridge and final-response save markers are
retired. Do not emit legacy save or skip markers or create a second automatic
writer. For a separately needed explicit curated archive save, use only the
current client's supported scoped Supermemory tool after receipt prerequisites
and duplicate checks. An archive request does not justify bulk saving.

Preferences belong in josh_preferences; general setup in codex_continuity;
project facts require that project's verified explicit namespace. Never use a
default space. Keep secrets, real records, raw transcripts, code, diffs and logs
out of memory and external records. Curate only authorised minimal content.

Audit-only, no-save, privacy, provider, spending and publication restrictions
still apply. This reminder supplies no new permission and performs no write.
If nothing qualifies or authority is missing, finish the independent work and
report that precisely. Briefly report only verified outcomes.
</conversation-archive-request>`;

export function archiveContext(payload) {
  if (!payload || typeof payload !== 'object' || Array.isArray(payload)) return null;
  const prompt = payload.prompt ?? payload.user_prompt ?? payload.message ?? payload.text;
  return typeof prompt === 'string' && prompt.length <= 128 && SHORTCUT.test(prompt) ? CONTEXT : null;
}

export function archiveOutput(raw) {
  if (typeof raw !== 'string' || Buffer.byteLength(raw) > 65536) return null;
  try {
    const context = archiveContext(JSON.parse(raw));
    return context ? {hookSpecificOutput:{hookEventName:'UserPromptSubmit',additionalContext:context}} : null;
  } catch { return null; }
}

function isDirectEntry() {
  if (!process.argv[1]) return false;
  if (import.meta.url === pathToFileURL(process.argv[1]).href) return true;
  if (process.platform !== 'win32') return false;
  try {
    // Let the filesystem resolve path spelling, including case-sensitive directories.
    return realpathSync.native(fileURLToPath(import.meta.url)) === realpathSync.native(process.argv[1]);
  } catch {
    return false;
  }
}
if (isDirectEntry()) {
  try {
    const output = archiveOutput(readFileSync(0, 'utf8'));
    if (output) process.stdout.write(JSON.stringify(output) + '\n');
  } catch { /* An advisory cannot trap completion or grant a fallback action. */ }
}
