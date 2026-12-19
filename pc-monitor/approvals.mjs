/**
 * pc-monitor approvals: one-time cards that Josh answers in the chat he is having with Claude or Codex.
 * Same design as the Hermes Cloud shell gate (pc-shell-gate.mjs, PR #298): Josh, 12 Dec 2026, chose "Agent card"
 * over a Telegram bot for this connector. No bot, no token.
 *
 * A card is made by the server (pc_close_program, pc_restart_connector). The agent Josh is talking to lists cards
 * (approve.mjs --pending), shows him one, and passes on his exact words (approve.mjs --decide). Only agents listed in
 * ALLOWED_RELAY_AGENTS count. The decide route is a local command only: it is never an MCP tool, so a caller that
 * reaches pc-monitor over MCP (including Hermes Cloud through the gateway) cannot answer its own card.
 * Each code works once, a decision file is consumed when read, and no answer within 5 minutes counts as no.
 *
 * Closing a program (and a force close) also needs the 6-digit code from the authenticator app on Josh's phone
 * (phone-code.mjs; Josh, 12 Dec 2026: "Add the phone code"). The card's own code is in a file any local program can
 * read; the phone code is not on the PC, so an agent cannot approve a close by itself. The server checks the phone
 * code; approve.mjs only passes it on. Whether a card needs it follows from the card's kind, never from a field in
 * the card file, so editing a card cannot switch it off.
 */
import { createHash, randomBytes, timingSafeEqual } from 'node:crypto';
import { appendFileSync, existsSync, mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync, renameSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { cloudOriginFromEnv } from '../cloud-intake.mjs';
import { CODE_RE, splitCode } from './phone-code.mjs';

export const APPROVAL_TIMEOUT_MS = 5 * 60_000;
export const ALLOWED_RELAY_AGENTS = Object.freeze(['claude', 'codex']);
export const PHONE_CODE_KINDS = Object.freeze(['close', 'force']);
// The only kinds of card there are. Any other kind (an edited card file, say) is refused, never treated as a close.
export const CARD_KINDS = Object.freeze(['close', 'force', 'restart']);
export const needsPhoneCode = card => PHONE_CODE_KINDS.includes(String(card?.kind ?? ''));

export function stateDir(env = process.env) {
  // Not under AppData: packaged apps (the Claude desktop app among them) see a private copy of AppData, so a card
  // answered from such an app would never reach the server. The home folder is shared by every process of this user.
  return env.PC_MONITOR_DIR || path.join(env.USERPROFILE || os.homedir(), '.pc-monitor');
}

export function paths(env = process.env) {
  const base = stateDir(env);
  return {
    base,
    off: path.join(base, 'OFF'),
    config: path.join(base, 'config.json'),
    cards: path.join(base, 'cards'),
    decisions: path.join(base, 'decisions'),
    used: path.join(base, 'used'),
    log: path.join(base, 'actions.jsonl'),
  };
}

export function ensureDirs(env = process.env) {
  const p = paths(env);
  for (const d of [p.base, p.cards, p.decisions, p.used]) mkdirSync(d, { recursive: true });
  return p;
}

export function relayAgentId(by) {
  return String(by ?? '').trim().toLowerCase();
}

/** Relay agents: Claude and Codex by default. A config file may only narrow that list; a damaged config fails closed. */
export function relayAgents(env = process.env) {
  const p = paths(env);
  let list = [...ALLOWED_RELAY_AGENTS];
  if (existsSync(p.config)) {
    try {
      const cfg = JSON.parse(readFileSync(p.config, 'utf8').replace(/^﻿/, ''));
      if (Array.isArray(cfg.relayAgents)) list = cfg.relayAgents;
    } catch {
      return [];
    }
  }
  return [...new Set(list.map(relayAgentId).filter(id => ALLOWED_RELAY_AGENTS.includes(id)))];
}

// A yes must be the whole message: "yes", "yes please", "ok close it". Anything longer, any question, or any
// word of doubt anywhere ("yes, but not now", "ok wait", "go away") is not a yes. A decline word anywhere wins.
const YES = '(?:yes|y|yep|yeah|approve[ds]?|ok(?:ay)?|go ahead|close it|restart it|do it|allow(?:ed)?|confirm(?:ed)?)';
const APPROVE_WORDS_RE = new RegExp(`^${YES}(?:[ ,]+(?:please|${YES}))*$`, 'i');
const DECLINE_WORDS_RE = /(?:^|[^a-z'])(?:no|n|nope|not|never|decline[ds]?|deny|denied|stop|don'?t|do not|cancel|reject(?:ed)?|leave it|wait|hold|later|away)(?![a-z'])/i;

export function decisionFromWords(words) {
  const w = String(words ?? '').trim().replace(/\s+/g, ' ');
  if (!w) return null;
  if (DECLINE_WORDS_RE.test(w)) return 'decline';
  if (w.includes('?')) return null;
  if (APPROVE_WORDS_RE.test(w.replace(/[.!]+$/, '').trim())) return 'approve';
  return null;
}

/**
 * Josh's answer to a card. For a card that needs the phone code, the code may be in his words ("yes 482 913") or be
 * his whole answer ("482913"); passed on separately, it must match any code in his words.
 */
export function readAnswer(words, { phone = false, phoneCode } = {}) {
  if (!phone) return { decision: decisionFromWords(words), phoneCode: null };
  const { code, rest } = splitCode(words);
  const passed = phoneCode != null && String(phoneCode).trim() !== '' ? String(phoneCode).replace(/[\s-]/g, '') : null;
  if (rest && DECLINE_WORDS_RE.test(rest)) return { decision: 'decline', phoneCode: null };
  if (code && passed && code !== passed) return { decision: null, phoneCode: null };
  const given = passed ?? code;
  const decision = rest ? decisionFromWords(rest) : (given ? 'approve' : null);
  return { decision, phoneCode: given };
}

function safeEqual(a, b) {
  const x = Buffer.from(String(a ?? ''), 'utf8');
  const y = Buffer.from(String(b ?? ''), 'utf8');
  return x.length === y.length && timingSafeEqual(x, y);
}

const ID_RE = /^[a-z0-9]+-[0-9a-f]{8}$/;

export function cardText(card) {
  const t = card.target || {};
  const lines = [];
  if (card.kind === 'close') {
    lines.push(`${card.caller || 'An agent'} wants to close a program on your PC:`, '', `Program: ${t.name}`, `Process ID: ${t.pid}`, `Memory: ${t.memory_mb} MB`, '', 'It will be asked to close normally first (it may ask you to save).');
  } else if (card.kind === 'force') {
    lines.push(`${t.name} (process ${t.pid}) did not close within 20 seconds.`, '', 'Force close it now? Unsaved work in it will be lost.');
  }
  if (needsPhoneCode(card)) {
    lines.push('', 'To approve, say yes with the 6-digit pc-monitor code from the authenticator app on your phone. Each code works once, so wait for a new one if it still shows the last code you used.');
  } else if (card.kind === 'restart') {
    lines.push(`${card.caller || 'An agent'} wants to restart a connector on your PC:`, '', `Connector: ${t.connector}`);
  }
  lines.push('', 'Approve or Decline. No answer in 5 minutes = Decline.');
  return lines.join('\n');
}

export function createCard({ kind, target, caller }, { env = process.env, now = Date.now(), timeoutMs = APPROVAL_TIMEOUT_MS } = {}) {
  if (!CARD_KINDS.includes(kind)) throw new Error('unknown card kind');
  const p = ensureDirs(env);
  const id = `${now.toString(36)}-${randomBytes(4).toString('hex')}`;
  const card = { id, code: randomBytes(16).toString('hex'), kind, target, caller: String(caller || 'unknown').slice(0, 80), created: now, expires: now + timeoutMs, status: 'pending' };
  card.card = cardText(card);
  writeFileSync(path.join(p.cards, `${id}.json`), JSON.stringify(card), { flag: 'wx' });
  return card;
}

export function readCard(id, { env = process.env } = {}) {
  if (!ID_RE.test(String(id))) return null;
  const f = path.join(paths(env).cards, `${id}.json`);
  if (!existsSync(f)) return null;
  try { return JSON.parse(readFileSync(f, 'utf8')); } catch { return null; }
}

export function saveCard(card, { env = process.env } = {}) {
  const p = ensureDirs(env);
  const f = path.join(p.cards, `${card.id}.json`);
  const tmp = `${f}.${process.pid}.tmp`;
  writeFileSync(tmp, JSON.stringify(card));
  renameSync(tmp, f);
}

function allCards(env) {
  const p = paths(env);
  if (!existsSync(p.cards)) return [];
  return readdirSync(p.cards).filter(n => n.endsWith('.json')).map(n => {
    try { return JSON.parse(readFileSync(path.join(p.cards, n), 'utf8')); } catch { return null; }
  }).filter(Boolean);
}

/** Cards still waiting for Josh (not expired). */
export function listPendingCards({ env = process.env, now = Date.now() } = {}) {
  return allCards(env).filter(c => c.status === 'pending' && c.expires >= now);
}

/** Cards the server still has to act on: pending (including expired ones to decline) and graceful closes in progress. */
export function listOpenCards({ env = process.env } = {}) {
  return allCards(env).filter(c => c.status === 'pending' || c.status === 'closing');
}

/**
 * Called by the agent Josh is talking to once he answers. Records the decision only if the relaying agent is Claude or
 * Codex, his words are a clear yes or no said while the card was open, the card is still pending and the code matches.
 * A yes to a close also needs his phone code; the server checks it when it reads the decision.
 */
export function recordDecision({ id, code, by, words, chat, saidAt, phoneCode }, { env = process.env, now = Date.now() } = {}) {
  const p = ensureDirs(env);
  if (!relayAgents(env).includes(relayAgentId(by))) return { ok: false, reason: 'this agent is not allowed to pass on approvals (Claude and Codex only)' };
  if (cloudOriginFromEnv(env).cloud) return { ok: false, reason: "an agent doing Hermes Cloud's work cannot pass on Josh's answer" };
  if (!ID_RE.test(String(id))) return { ok: false, reason: 'bad card id' };
  if (!String(chat ?? '').trim()) return { ok: false, reason: 'name the chat Josh answered in' };
  const card = readCard(id, { env });
  if (!card || card.status !== 'pending') return { ok: false, reason: 'card is not pending (answered, expired or unknown)' };
  const answer = readAnswer(words, { phone: needsPhoneCode(card), phoneCode });
  const decision = answer.decision;
  if (!decision) return { ok: false, reason: "Josh's words are not a clear yes or no; ask him again" };
  if (decision === 'approve' && needsPhoneCode(card) && !CODE_RE.test(String(answer.phoneCode ?? ''))) {
    return { ok: false, reason: "closing needs the 6-digit pc-monitor code from Josh's phone as well as his yes; ask him for it" };
  }
  if (now > card.expires) return { ok: false, reason: 'card expired' };
  const said = Number(saidAt ?? now);
  if (!Number.isFinite(said) || said < card.created || said > card.expires || said > now) return { ok: false, reason: "Josh answered outside this card's 5 minutes" };
  if (!safeEqual(code, card.code)) return { ok: false, reason: 'code does not match' };
  const record = { id, code, decision, by: relayAgentId(by), chat: String(chat).slice(0, 200), words: String(words).slice(0, 500), saidAt: said, at: now };
  if (needsPhoneCode(card) && decision === 'approve') record.phoneCode = answer.phoneCode;
  try {
    writeFileSync(path.join(p.decisions, `${id}.json`), JSON.stringify(record), { flag: 'wx' });
  } catch {
    return { ok: false, reason: 'this card already has an answer' };
  }
  return { ok: true, reason: decision };
}

/**
 * Reads and consumes the decision for a card; every field is checked again, so a hand-written file still fails.
 * For a close, phoneCode (the server's checker from phone-code.mjs) must accept Josh's phone code; with no checker,
 * or a wrong, old or reused code, the card is declined.
 */
export function takeDecision(card, { env = process.env, phoneCode = null, now = Date.now() } = {}) {
  const p = ensureDirs(env);
  const file = path.join(p.decisions, `${card.id}.json`);
  if (!existsSync(file)) return null;
  let raw;
  try { raw = readFileSync(file, 'utf8'); } catch { return { decision: 'decline', why: 'decision unreadable' }; }
  rmSync(file, { force: true });
  try { writeFileSync(path.join(p.used, `${card.id}.json`), raw, { flag: 'wx' }); } catch { return { decision: 'decline', why: 'decision already used' }; }
  let d;
  try { d = JSON.parse(raw); } catch { return { decision: 'decline', why: 'decision unreadable' }; }
  if (!CARD_KINDS.includes(card?.kind)) return { decision: 'decline', why: 'unknown kind of card' };
  if (!d || typeof d !== 'object') return { decision: 'decline', why: 'decision unreadable' };
  if (!relayAgents(env).includes(relayAgentId(d.by))) return { decision: 'decline', why: 'decision not passed on by Claude or Codex' };
  if (d.id !== card.id || !safeEqual(d.code, card.code)) return { decision: 'decline', why: 'decision does not match this card' };
  // Recorded and said while the card was open, as recordDecision writes them; a hand-made file with at:0 fails here.
  const inWindow = t => typeof t === 'number' && t >= card.created && t <= card.expires;
  if (!inWindow(d.at) || !inWindow(d.saidAt) || d.saidAt > d.at) return { decision: 'decline', why: 'decision was not made while the card was open' };
  if (typeof d.words !== 'string' || typeof d.chat !== 'string' || !d.chat.trim()) return { decision: 'decline', why: 'decision unreadable' };
  const phone = needsPhoneCode(card);
  const answer = readAnswer(d.words, { phone, phoneCode: d.phoneCode });
  if (d.decision !== 'approve' || answer.decision !== 'approve') return { decision: 'decline', why: d.decision === 'decline' ? 'Josh declined' : "Josh's words were not a clear yes" };
  if (phone) {
    if (!phoneCode || typeof phoneCode.verify !== 'function') return { decision: 'decline', why: 'the phone code is not set up on this PC' };
    if (!CODE_RE.test(String(answer.phoneCode ?? '')) || !phoneCode.verify(answer.phoneCode, now)) return { decision: 'decline', why: 'the phone code was wrong, too old or already used' };
  }
  return { decision: 'approve', by: d.by };
}

export function sweep({ env = process.env, now = Date.now() } = {}) {
  const p = paths(env);
  for (const dir of [p.cards, p.decisions, p.used]) {
    if (!existsSync(dir)) continue;
    for (const name of readdirSync(dir)) {
      const f = path.join(dir, name);
      try {
        const j = JSON.parse(readFileSync(f, 'utf8'));
        const t = j.expires ?? j.at ?? 0;
        if (now - t > 86_400_000) rmSync(f, { force: true });
      } catch { rmSync(f, { force: true }); }
    }
  }
}

/** Action log: time, caller, tool, program or connector name, outcome. Never output. */
export function logAction(entry, { env = process.env } = {}) {
  const p = ensureDirs(env);
  const line = {
    ts: new Date(entry.ts ?? Date.now()).toISOString(),
    caller: entry.caller ?? null,
    tool: entry.tool ?? null,
    name: entry.name ?? null,
    card: entry.card ?? null,
    outcome: entry.outcome ?? null,
    reason: entry.reason ? String(entry.reason).slice(0, 200) : null,
  };
  appendFileSync(p.log, JSON.stringify(line) + '\n');
}

export function isOff(env = process.env) {
  return existsSync(paths(env).off);
}

export function setOff(off, { env = process.env } = {}) {
  const p = ensureDirs(env);
  if (off) writeFileSync(p.off, new Date().toISOString());
  else rmSync(p.off, { force: true });
  return off ? 'pc-monitor controls are off: closing, opening and restarting are refused until /pcmonon. Readings still work.' : (String(env?.HARDSTOPS_STRICT ?? '').trim() === '1' ? 'pc-monitor controls are on. Closing and restarting still need your approval.' : 'pc-monitor controls are on. Agents close programs and restart connectors straight away (protected programs are never closed).');
}

export function shortHash(text) {
  return createHash('sha256').update(String(text), 'utf8').digest('hex').slice(0, 12);
}
