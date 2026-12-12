#!/usr/bin/env node
/**
 * For the agent Josh is talking to on this PC (Claude or Codex): show him pc-monitor's waiting cards and pass on his
 * answer. This is a local command only; it is not an MCP tool, so nothing that reaches pc-monitor over MCP can
 * answer its own card.
 *
 *   node approve.mjs --pending
 *   node approve.mjs --decide <card id> --code <code> --by claude|codex --chat "<chat>" --words "<Josh's exact words>" [--said-at <ISO time>]
 *   node approve.mjs --off | --on        (/pcmonoff, /pcmonon: controls off or on; readings keep working)
 */
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { listPendingCards, recordDecision, setOff } from './approvals.mjs';

export function run(args, { env = process.env, now = Date.now() } = {}) {
  if (args[0] === '--off' || args[0] === '/pcmonoff') return { code: 0, out: setOff(true, { env }) };
  if (args[0] === '--on' || args[0] === '/pcmonon') return { code: 0, out: setOff(false, { env }) };
  if (args[0] === '--pending') {
    const cards = listPendingCards({ env, now }).map(c => ({ id: c.id, code: c.code, card: c.card, expires: new Date(c.expires).toISOString() }));
    return { code: 0, out: JSON.stringify(cards, null, 2) };
  }
  if (args[0] === '--decide') {
    const opt = n => { const i = args.indexOf(`--${n}`); return i > 0 ? args[i + 1] : undefined; };
    const saidAt = opt('said-at') ? Date.parse(opt('said-at')) : undefined;
    const r = recordDecision({ id: args[1], code: opt('code'), by: opt('by'), chat: opt('chat'), words: opt('words'), saidAt }, { env, now });
    return { code: r.ok ? 0 : 1, out: JSON.stringify(r) };
  }
  return { code: 2, out: 'usage: approve.mjs --pending | --decide <id> --code <code> --by claude|codex --chat <chat> --words <words> | --off | --on' };
}

if (process.argv[1] && pathToFileURL(path.resolve(process.argv[1])).href === import.meta.url) {
  const r = run(process.argv.slice(2));
  process.stdout.write(r.out + '\n');
  process.exit(r.code);
}
