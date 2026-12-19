#!/usr/bin/env node
// Privacy tripwire: scans files for what the shared core patient filter blocks and prints LOCATIONS ONLY.
//   node scripts/privacy-tripwire.mjs <path...>
// Output is one `path:line reason_id` per finding; never the matched text or any part of the line. Exit 1 when
// something is found, 0 when clean, 2 on a usage or read error. Read-only: never writes, uploads or runs anything.
// Each line goes through checkCoreContent from the canonical ../patient-filter.mjs (patient name next to a UMRN-shaped
// id, secrets/tokens, card, bank, TFN, Medicare, passport). Limitation: the check is per line, so a name on one line and
// an id on the next is not seen. Skipped: .git, node_modules, any path segment named fixtures or tests, binaries
// (NUL in the first 8 KB) and files over 2 MB.
import { lstatSync, readdirSync, readFileSync, openSync, readSync, closeSync } from 'node:fs';
import path from 'node:path';
import { checkCoreContent } from '../patient-filter.mjs';

const MAX_BYTES = 2 * 1024 * 1024;
const SKIP_DIRS = new Set(['.git', 'node_modules']);
const ALLOW_SEGMENTS = new Set(['fixtures', 'tests']);

const allowlisted = (p) => p.split(/[\\/]+/).some((s) => ALLOW_SEGMENTS.has(s));

function isBinary(file) {
  const fd = openSync(file, 'r');
  try {
    const buf = Buffer.alloc(8192);
    const n = readSync(fd, buf, 0, 8192, 0);
    return buf.subarray(0, n).includes(0);
  } finally { closeSync(fd); }
}

function* walk(p) {
  const st = lstatSync(p);
  if (st.isSymbolicLink()) return;
  if (st.isDirectory()) {
    if (SKIP_DIRS.has(path.basename(p))) return;
    for (const name of readdirSync(p).sort()) yield* walk(path.join(p, name));
  } else if (st.isFile()) {
    yield { file: p, size: st.size };
  }
}

function scanFile(file, report) {
  if (isBinary(file)) return;
  const lines = readFileSync(file, 'utf8').split(/\r?\n/);
  lines.forEach((line, i) => {
    if (!line.trim()) return;
    const res = checkCoreContent(line);
    if (!res.blocked) return;
    for (const reason of res.reasons) report(`${file}:${i + 1} ${reason}`);
  });
}

function main(argv) {
  if (!argv.length) {
    process.stderr.write('usage: privacy-tripwire.mjs <path...>\n');
    return 2;
  }
  let found = false;
  let failed = false;
  const report = (s) => { found = true; process.stdout.write(`${s}\n`); };
  for (const arg of argv) {
    try {
      for (const { file, size } of walk(arg)) {
        // Allowlist only applies below the path given, so a root inside a tests/ folder is still scanned.
        if (allowlisted(path.relative(arg, file)) || size > MAX_BYTES) continue;
        scanFile(file, report);
      }
    } catch (e) {
      failed = true;
      process.stderr.write(`cannot read ${arg}: ${e.code || 'error'}\n`);
    }
  }
  return failed ? 2 : found ? 1 : 0;
}

process.exitCode = main(process.argv.slice(2));
