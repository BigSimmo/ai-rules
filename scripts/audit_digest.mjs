#!/usr/bin/env node
// F132 audit trail in plain English. Renders the action ledgers into a dated markdown digest, one line per action,
// with secrets and patient-like text removed by the existing patient filter (redactPatientData, core tier).
//   node scripts/audit_digest.mjs [--date YYYY-MM-DD | --all] [--ledger path ...] [--out file]
// Default ledgers: ledger/estate-edits.jsonl and ledger/rule-ledger.jsonl. Read-only: never edits a ledger.
// Default date is the newest date present. Unreadable lines are counted, never printed.
import { readFileSync, writeFileSync, existsSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { redactPatientData } from '../patient-filter.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const DEFAULTS = ['estate-edits.jsonl', 'rule-ledger.jsonl'].map(f => path.join(HERE, '..', 'ledger', f));
const TOKEN_RES = [/\b(?:gh[pousr]_|github_pat_|sk-|xox[baprs]-)[A-Za-z0-9_-]{10,}/g, /\bBearer\s+[A-Za-z0-9._~+/=-]{12,}/gi, /\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}/g];

export function clean(text) {
  let s = String(text ?? '');
  for (const r of TOKEN_RES) s = s.replace(r, '[secret removed]');
  try { s = redactPatientData(s, { tier: 'paperclip_write', replacement: '[patient details removed]' }).text; } catch {}
  return s.replace(/\s+/g, ' ').trim();
}

const hhmm = iso => { const m = /T(\d{2}:\d{2})/.exec(String(iso ?? '')); return m ? m[1] : '--:--'; };
const dayOf = iso => (/^(\d{4}-\d{2}-\d{2})/.exec(String(iso ?? '')) ?? [])[1] ?? null;
const lower1 = s => (s ? s[0].toLowerCase() + s.slice(1) : s);

// One plain-English line for one ledger record. Handles the estate-edits and rule-ledger shapes.
export function line(rec) {
  const who = clean(rec.actor ?? rec.agent ?? 'someone');
  const what = clean(rec.summary ?? rec.plain_summary ?? 'made a change');
  const where = Array.isArray(rec.services_affected) && rec.services_affected.length && !rec.services_affected.includes('none')
    ? ` in ${rec.services_affected.map(clean).join(', ')}` : '';
  const how = rec.approval_ref ? ` (approval: ${clean(rec.approval_ref).slice(0, 80)})` : '';
  const status = rec.status && rec.status !== 'verified' && rec.status !== 'active' ? ` [${clean(rec.status)}]` : '';
  const id = rec.id ? ` (${clean(rec.id)})` : '';
  return `- ${hhmm(rec.date_awst)} ${who}: ${lower1(what)}${where}${how}${status}${id}`;
}

export function readLedger(file) {
  const out = []; let bad = 0;
  if (!existsSync(file)) return { out, bad, missing: true };
  for (const l of readFileSync(file, 'utf8').split(/\r?\n/)) {
    if (!l.trim()) continue;
    try { out.push(JSON.parse(l)); } catch { bad++; }
  }
  return { out, bad, missing: false };
}

export function digest(files, { date = null, all = false } = {}) {
  const recs = []; let bad = 0; const missing = [];
  for (const f of files) { const r = readLedger(f); recs.push(...r.out); bad += r.bad; if (r.missing) missing.push(path.basename(f)); }
  const dated = recs.filter(r => dayOf(r.date_awst));
  const days = [...new Set(dated.map(r => dayOf(r.date_awst)))].sort();
  const chosen = all ? days : [date ?? days.at(-1)].filter(Boolean);
  const body = chosen.flatMap(d => [`## ${d}`, '', ...dated.filter(r => dayOf(r.date_awst) === d).sort((a, b) => String(a.date_awst).localeCompare(String(b.date_awst))).map(line), '']);
  return [`# Audit digest (plain English)`, '', `Times are AWST. Secrets and patient-like text are removed. Source: ${files.map(f => path.basename(f)).join(', ')}.`, '', ...(body.length ? body : ['No ledger entries for that date.', '']), ...(bad ? [`_${bad} unreadable ledger line(s) skipped._`, ''] : []), ...(missing.length ? [`_Missing ledger file(s): ${missing.join(', ')}._`, ''] : [])].join('\n');
}

if (import.meta.url === pathToFileURL(process.argv[1] ?? '').href) {
  const a = process.argv.slice(2);
  const get = f => { const i = a.indexOf(f); return i >= 0 ? a[i + 1] : undefined; };
  const files = a.reduce((acc, v, i) => (v === '--ledger' && a[i + 1] ? [...acc, a[i + 1]] : acc), []);
  const text = digest(files.length ? files : DEFAULTS, { date: get('--date') ?? null, all: a.includes('--all') });
  if (get('--out')) writeFileSync(get('--out'), text); else process.stdout.write(text + '\n');
}
