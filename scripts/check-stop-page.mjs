#!/usr/bin/env node
// Cloud agents run this right before a live change (Josh, 24 Dec 2026): "Cloud agents must check the emergency stop page before a
// live change, and hold that change if it says stopped or can't be read."
//   node scripts/check-stop-page.mjs    exit 0 go ahead, 10 stopped, 3 can't be read. Anything but 0 means hold the change.
// It only reads the page: no sign-in, no key, and it can't set or lift a stop.
import { readFileSync, realpathSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

const HOLD = 'Hold this change and carry on with other work. Only Josh lifts a stop.';
const TIMEOUT_MS = 10_000;
const MAX_BYTES = 64 * 1024;
const MAX_SKEW_MS = 120_000; // as in estop_hub_mirror.py: an older answer may miss a newer stop
// The hub's address lives in one place, mcp/manifest.json, so it isn't repeated here. No address means hold.
export function stopPage(manifest = new URL('../mcp/manifest.json', import.meta.url)) {
  return new URL('/api/estop/state', JSON.parse(readFileSync(manifest, 'utf8')).tools['edge-hub'].cloud_endpoint).href;
}
const HUB_TIME = /^20\d{2}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z$/;

/** What the page's answer means. Only a fresh, complete "not stopped" is a go. */
export function readAnswer(text, now = Date.now()) {
  let body;
  try { body = JSON.parse(text); } catch { return { state: 'unreadable', why: 'the answer is not JSON' }; }
  if (body?.stopped === true) return { state: 'stopped', why: 'the page says stopped' };
  if (body?.stopped !== false || body.corrupt !== false) return { state: 'unreadable', why: 'the answer is damaged or incomplete' };
  const hubTime = typeof body.server_time === 'string' && HUB_TIME.test(body.server_time) ? Date.parse(body.server_time) : NaN;
  if (!(Math.abs(now - hubTime) <= MAX_SKEW_MS)) return { state: 'unreadable', why: 'the answer is not from the last two minutes' };
  return { state: 'go', why: 'the page says not stopped' };
}

export async function checkStopPage({ page = stopPage, fetch: get = globalThis.fetch, now = Date.now, timeoutMs = TIMEOUT_MS } = {}) {
  let url;
  try { url = page(); } catch { return { state: 'unreadable', why: "the hub's address is missing from mcp/manifest.json" }; }
  try {
    const signal = AbortSignal.timeout(timeoutMs);
    const res = await get(url, { redirect: 'error', cache: 'no-store', headers: { accept: 'application/json' }, signal });
    if (res.status !== 200) return { state: 'unreadable', why: `the page answered ${res.status}` };
    const text = await res.text();
    return text.length > MAX_BYTES ? { state: 'unreadable', why: 'the answer is too long' } : readAnswer(text, now());
  } catch (e) {
    return { state: 'unreadable', why: `the page can't be reached (${e?.cause?.code ?? e?.name ?? 'error'})` };
  }
}

if (process.argv[1] && realpathSync(fileURLToPath(import.meta.url)) === realpathSync(process.argv[1])) {
  const { state, why } = await checkStopPage();
  console.log(state === 'go' ? `GO: ${why}.` : `HOLD: ${why}. ${HOLD}`);
  process.exitCode = { go: 0, stopped: 10 }[state] ?? 3;
}
