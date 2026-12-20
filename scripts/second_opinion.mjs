#!/usr/bin/env node
// F92 helper. Usage:
//   Normal route: copy the fingerprint the guard printed and use it with `record`. To reproduce it from the action instead:
//   node scripts/second_opinion.mjs request [--tool FULL_NAME] [--cwd DIR] [--input-json JSON] [--actor ID] <command text>   (or --file action.json with {tool,command,cwd,input})
//   --tool is the full tool name (e.g. mcp__server__name); --cwd the working directory the guard saw.
//   node scripts/second_opinion.mjs record --fingerprint HEX --verdict approve|reject --reviewer ID --actor ID [--ttl-minutes N] [--dir DIR]
// request prints the fingerprint and a plain-English summary with secrets and patient-like text removed. It writes nothing.
// record refuses reviewer == actor. Actor comes from --actor or env SECOND_OPINION_ACTOR / AGENT_ID.
import { readFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';
import { actionFingerprint, normalizeAction, unusualKinds, writeRecord, recordsDir, secondOpinionConfig } from '../second-opinion.mjs';
import { clean } from './audit_digest.mjs';

export function parseArgs(argv) {
  const flags = {};
  const rest = [];
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a.startsWith('--')) { flags[a.slice(2)] = argv[i + 1] && !argv[i + 1].startsWith('--') ? argv[++i] : true; } else rest.push(a);
  }
  return { flags, rest };
}

export function summarize(action) {
  const n = normalizeAction(action);
  const kinds = unusualKinds({ tool: n.tool, command: n.command, fileTargets: [], recipients: [] });
  const what = n.command
    ? `run a command: ${clean(n.command).slice(0, 200)}`
    : `call the tool "${clean(n.tool)}" with ${Object.keys(n.args).length} argument(s) (${Object.keys(n.args).map(clean).join(', ') || 'none'}; values not shown)`;
  return `An agent wants to ${what}.${kinds.length ? ` It looks like: ${kinds.join(', ')}.` : ''} Approve only if this exact action is expected and safe; otherwise reject.`;
}

export function main(argv = process.argv.slice(2), env = process.env, out = s => process.stdout.write(`${s}\n`)) {
  const [cmd, ...tail] = argv;
  const { flags, rest } = parseArgs(tail);
  if (cmd === 'request') {
    const action = flags.file
      ? JSON.parse(readFileSync(String(flags.file), 'utf8'))
      : { tool: flags.tool || 'bash', command: rest.join(' '), cwd: typeof flags.cwd === 'string' ? flags.cwd : '', input: flags['input-json'] ? JSON.parse(String(flags['input-json'])) : {} };
    if (!action.command && !action.tool) throw new Error('give a command, or --file with {tool,command,input}');
    out(`fingerprint: ${actionFingerprint(action)}`);
    out(`summary: ${summarize(action)}`);
    if (flags.actor) out(`actor: ${clean(flags.actor)} (the reviewer must be a different agent id)`);
    return 0;
  }
  if (cmd === 'record') {
    const actor = flags.actor || env.SECOND_OPINION_ACTOR || env.AGENT_ID;
    const dir = flags.dir || recordsDir(env);
    const ttl = flags['ttl-minutes'] ? Number(flags['ttl-minutes']) : secondOpinionConfig().ttl_minutes;
    const { file, record } = writeRecord({ fingerprint: flags.fingerprint, verdict: flags.verdict, reviewer: flags.reviewer, actor, ttlMinutes: ttl, dir });
    out(`recorded ${record.verdict} by ${record.reviewer}, expires ${record.expires_at}`);
    out(`file: ${file}`);
    return 0;
  }
  out('usage: second_opinion.mjs request [--tool NAME] [--cwd DIR] [--input-json JSON] <command> | record --fingerprint HEX --verdict approve|reject --reviewer ID --actor ID');
  return 2;
}

if (import.meta.url === pathToFileURL(process.argv[1] ?? '').href) {
  try { process.exitCode = main(); } catch (err) { process.stderr.write(`second_opinion: ${String(err?.message ?? err)}\n`); process.exitCode = 1; }
}
