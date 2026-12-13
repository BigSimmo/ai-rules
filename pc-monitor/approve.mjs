#!/usr/bin/env node
/**
 * For the agent Josh is talking to on this PC (Claude or Codex): show him pc-monitor's waiting cards and pass on his
 * answer. This is a local command only; it is not an MCP tool, so nothing that reaches pc-monitor over MCP can
 * answer its own card.
 *
 *   node approve.mjs --pending
 *   node approve.mjs --decide <card id> --code <code> --by claude|codex --chat "<chat>" --words "<Josh's exact words>" [--phone-code <6 digits>] [--said-at <ISO time>]
 *
 * A close card also needs the 6-digit code from the authenticator app on Josh's phone. Ask him for it with the card;
 * he may type it with his yes ("yes 482913") or on its own. Pass his words exactly; the code in them is enough.
 * Never make up, guess or look for a code: only Josh's phone has it, and the server checks it.
 *   node approve.mjs --off               (/pcmonoff: controls off; readings keep working. Anyone may switch it off.)
 *   node approve.mjs --on --by claude|codex   (/pcmonon: only Claude or Codex, and not while doing Hermes Cloud's work)
 */
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { cloudOriginFromEnv } from '../cloud-intake.mjs';
import { listPendingCards, needsPhoneCode, recordDecision, relayAgentId, relayAgents, setOff } from './approvals.mjs';

export function run(args, { env = process.env, now = Date.now() } = {}) {
  if (args[0] === '--off' || args[0] === '/pcmonoff') return { code: 0, out: setOff(true, { env }) };
  if (args[0] === '--on' || args[0] === '/pcmonon') {
    // Switching back on undoes Josh's off switch, so it is a relay action, as /shellon is for the shell gate.
    const i = args.indexOf('--by');
    const by = i > 0 ? args[i + 1] : '';
    if (!relayAgents(env).includes(relayAgentId(by)) || cloudOriginFromEnv(env).cloud) {
      return { code: 1, out: "REFUSED: only Claude or Codex (--by claude|codex), not doing Hermes Cloud's work, may switch pc-monitor's controls back on." };
    }
    return { code: 0, out: setOff(false, { env }) };
  }
  if (args[0] === '--pending') {
    const cards = listPendingCards({ env, now }).map(c => ({ id: c.id, code: c.code, card: c.card, needs_phone_code: needsPhoneCode(c), expires: new Date(c.expires).toISOString() }));
    return { code: 0, out: JSON.stringify(cards, null, 2) };
  }
  if (args[0] === '--decide') {
    const opt = n => { const i = args.indexOf(`--${n}`); return i > 0 ? args[i + 1] : undefined; };
    const saidAt = opt('said-at') ? Date.parse(opt('said-at')) : undefined;
    const r = recordDecision({ id: args[1], code: opt('code'), by: opt('by'), chat: opt('chat'), words: opt('words'), saidAt, phoneCode: opt('phone-code') }, { env, now });
    return { code: r.ok ? 0 : 1, out: JSON.stringify(r) };
  }
  return { code: 2, out: 'usage: approve.mjs --pending | --decide <id> --code <code> --by claude|codex --chat <chat> --words <words> [--phone-code <6 digits>] | --off | --on --by claude|codex' };
}

if (process.argv[1] && pathToFileURL(path.resolve(process.argv[1])).href === import.meta.url) {
  const r = run(process.argv.slice(2));
  process.stdout.write(r.out + '\n');
  process.exit(r.code);
}
