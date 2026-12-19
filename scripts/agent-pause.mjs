#!/usr/bin/env node
// Per-agent pause (JOSA-979): stop ONE agent without the global ESTOP. Every other agent keeps running.
//
//   node scripts/agent-pause.mjs pause <agent> [--for 2h] [--reason "why"]
//   node scripts/agent-pause.mjs resume <agent>     Josh runs it in his own terminal; an agent caller is refused
//   node scripts/agent-pause.mjs status [<agent>]
//   node scripts/agent-pause.mjs check <agent> [--json]   exit 0 running, 10 paused, 3 unreadable/corrupt (also paused), for Paperclip,
//                                                          OpenClaw and other non-hook callers
//
// hardstops.mjs / hardstops.py read the file this writes (agent-pauses/<agent>.json beside ESTOP; HERMES_AGENT_PAUSE_DIR overrides) and
// refuse that agent's non-read-only tool calls. The agent is identified by HERMES_AGENT_ID, PAPERCLIP_AGENT_ID or AGENT_ID.
import { lstatSync, mkdirSync, readdirSync, renameSync, rmSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { checkAgentPause, defaultAgentPauseDir, normalizeAgentId } from '../hardstops.mjs';
import { detectAgentCaller, parseDuration } from './estop.mjs';

function parseArgs(argv) {
  const out = { cmd: argv[0], agent: undefined, flags: {} };
  for (let i = 1; i < argv.length; i++) {
    const a = argv[i];
    if (!a.startsWith('--')) {
      if (out.agent !== undefined) throw new Error(`unexpected argument: ${a}`);
      out.agent = a;
      continue;
    }
    const key = a.slice(2);
    if (key === 'json') { out.flags.json = true; continue; }
    if (!['for', 'reason', 'dir'].includes(key)) throw new Error(`unknown option: --${key}`);
    const val = argv[++i];
    if (val === undefined || val === '') throw new Error(`--${key} needs a value`);
    out.flags[key] = val;
  }
  return out;
}

export function pausePause({ agent, pauseDir, forMs, reason, setBy = 'cli', now = Date.now(), env = process.env }) {
  const id = normalizeAgentId(agent);
  if (!id) throw new Error('an agent name is required (letters, digits, . _ -)');
  // An agent may start a pause but never overwrite one that is in force: re-pausing with a short --for would be a resume.
  const marker = detectAgentCaller(env) ?? detectAgentCaller(process.env);
  if (marker && checkAgentPause({ agentId: id, pauseDir, now }).blocked) {
    const e = new Error(`BLOCKED: agent_repause_denied (${marker} set). ${id} is already paused; only Josh may change it.`);
    e.code = 'AGENT_REPAUSE_DENIED';
    throw e;
  }
  const body = {
    schema_version: 1,
    agent: id,
    active: true,
    reason: (reason || 'Manual pause').slice(0, 120),
    set_by: setBy,
    created_at: new Date(now).toISOString(),
    expires_at: forMs ? new Date(now + forMs).toISOString() : null,
  };
  mkdirSync(pauseDir, { recursive: true });
  const file = path.join(pauseDir, `${id}.json`);
  const tmp = `${file}.tmp-${process.pid}`;
  writeFileSync(tmp, `${JSON.stringify(body, null, 2)}\n`);
  renameSync(tmp, file);
  return { id, file, body };
}

export function resumeAgent({ agent, pauseDir, env = process.env }) {
  // The caller's own env and the real process env are both checked, so passing a clean env object cannot dodge the refusal.
  const marker = detectAgentCaller(env) ?? detectAgentCaller(process.env);
  if (marker) {
    const e = new Error(`BLOCKED: agent_resume_denied (${marker} set). Only Josh may resume a paused agent.`);
    e.code = 'AGENT_RESUME_DENIED';
    throw e;
  }
  const id = normalizeAgentId(agent);
  if (!id) throw new Error('an agent name is required');
  const file = path.join(pauseDir, `${id}.json`);
  try { lstatSync(file); } catch { return { id, removed: false }; }
  rmSync(file, { force: true });
  return { id, removed: true };
}

export function listPaused({ pauseDir, now = Date.now() }) {
  let names = [];
  try { names = readdirSync(pauseDir).filter(n => n.endsWith('.json')).map(n => n.slice(0, -5)); } catch { return []; }
  return names.map(id => ({ id, ...checkAgentPause({ agentId: id, pauseDir, now }) })).filter(r => r.blocked);
}

export function main(argv, { now = Date.now(), env = process.env, log = console.log, err = console.error } = {}) {
  let args;
  try { args = parseArgs(argv); } catch (e) { err(e.message); return 2; }
  const pauseDir = args.flags.dir ?? defaultAgentPauseDir(env);
  switch (args.cmd) {
    case 'pause': {
      let forMs = null;
      if (args.flags.for !== undefined) {
        forMs = parseDuration(args.flags.for);
        if (forMs === null) { err(`cannot read --for "${args.flags.for}" (try 30m, 2h, 1d)`); return 2; }
      }
      try {
        const marker = detectAgentCaller(env);
        const r = pausePause({ agent: args.agent, pauseDir, forMs, reason: args.flags.reason, setBy: marker ? `agent:${marker}` : 'josh:cli', now, env });
        log(`Agent ${r.id} paused${r.body.expires_at ? ` until ${r.body.expires_at}` : ' until resumed'}. Others keep running. Resume: node scripts/agent-pause.mjs resume ${r.id}`);
        return 0;
      } catch (e) { err(e.message); return e.code === 'AGENT_REPAUSE_DENIED' ? 3 : 2; }
    }
    case 'resume': {
      try {
        const r = resumeAgent({ agent: args.agent, pauseDir, env });
        log(r.removed ? `Agent ${r.id} resumed.` : `Agent ${r.id} was not paused.`);
        return 0;
      } catch (e) {
        err(e.message);
        return e.code === 'AGENT_RESUME_DENIED' ? 3 : 2;
      }
    }
    case 'status': {
      if (args.agent) {
        const st = checkAgentPause({ agentId: args.agent, pauseDir, now });
        log(st.blocked ? st.reason : `Agent ${normalizeAgentId(args.agent)} is running.`);
        return 0;
      }
      const paused = listPaused({ pauseDir, now });
      log(paused.length ? paused.map(p => p.reason).join('\n') : 'No agents are paused.');
      return 0;
    }
    case 'check': {
      if (!normalizeAgentId(args.agent)) { err('check needs an agent name'); return 2; }
      const st = checkAgentPause({ agentId: args.agent, pauseDir, now });
      const unreadable = st.blocked && /unreadable|malformed|corrupt/.test(st.reason);
      if (args.flags.json) log(JSON.stringify({ blocked: st.blocked, corrupt: unreadable, reason: st.blocked ? st.reason : null }));
      else log(st.blocked ? st.reason : `Agent ${normalizeAgentId(args.agent)} is running.`);
      return !st.blocked ? 0 : unreadable ? 3 : 10;
    }
    default:
      err('usage: node scripts/agent-pause.mjs pause <agent> [--for 2h] [--reason "..."] | resume <agent> | status [<agent>] | check <agent> [--json]   [--dir DIR]');
      return 2;
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href) {
  process.exitCode = main(process.argv.slice(2));
}
