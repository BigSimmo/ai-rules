#!/usr/bin/env node
// Report whether another checkout's vendored shared-safety copy matches this tree.
// Default: print the report and exit 0. --strict: exit 1 on mismatch or a missing copy.
import { createHash } from 'node:crypto';
import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
export const SOURCE_DIR = path.resolve(HERE, '..', 'shared-safety');
export const SOURCE_ROOT = path.resolve(HERE, '..');
// Real consumer layout keeps vendored files under src/vendor. Also accept the
// documented root and a plain vendor/ folder. The patient-filter re-export
// resolves ../patient-filter.mjs, so that file must sit beside shared-safety/.
export const CANDIDATES = [
  'shared-safety',
  path.join('vendor', 'shared-safety'),
  path.join('src', 'vendor', 'shared-safety'),
];
export const FILTER_DEPENDENCIES = ['patient-filter.mjs', 'sensitive-patterns.json'];

function isRuntimeFile(name) {
  return name !== '.' && name !== '..' && !name.endsWith('.test.mjs');
}

export function listRuntimeFiles(dir) {
  if (!existsSync(dir) || !statSync(dir).isDirectory()) return [];
  return readdirSync(dir).filter((name) => {
    const full = path.join(dir, name);
    return isRuntimeFile(name) && statSync(full).isFile();
  }).sort();
}

export function hashFile(file) {
  return createHash('sha256').update(readFileSync(file)).digest('hex');
}

export function readVersion(dir) {
  const file = path.join(dir, 'VERSION');
  if (!existsSync(file)) return null;
  return readFileSync(file, 'utf8').replace(/^\uFEFF/, '').trim();
}

export function findVendoredDir(checkout) {
  const root = path.resolve(checkout);
  for (const rel of CANDIDATES) {
    const dir = path.join(root, rel);
    if (existsSync(dir) && statSync(dir).isDirectory()) return dir;
  }
  return null;
}

function checkFilterDependency(vendoredDir, mismatches) {
  const parent = path.dirname(vendoredDir);
  for (const name of FILTER_DEPENDENCIES) {
    const vendorFile = path.join(parent, name);
    const sourceFile = path.join(SOURCE_ROOT, name);
    if (!existsSync(vendorFile) || !statSync(vendorFile).isFile()) {
      mismatches.push(`missing patient-filter dependency ${name} beside ${path.basename(parent) || parent}`);
      continue;
    }
    if (!existsSync(sourceFile)) {
      mismatches.push(`source ${name} missing`);
      continue;
    }
    if (hashFile(sourceFile) !== hashFile(vendorFile)) {
      mismatches.push(`changed patient-filter dependency ${name}`);
    }
  }
}

export function compareVendor({ sourceDir = SOURCE_DIR, checkout }) {
  const sourceVersion = readVersion(sourceDir);
  const sourceFiles = listRuntimeFiles(sourceDir);
  const vendoredDir = findVendoredDir(checkout);
  const mismatches = [];
  if (!sourceVersion) mismatches.push('source VERSION missing');
  if (!vendoredDir) {
    return {
      match: false,
      sourceVersion,
      vendorVersion: null,
      vendoredDir: null,
      mismatches: [...mismatches, 'vendored shared-safety folder not found'],
    };
  }
  const vendorVersion = readVersion(vendoredDir);
  if (vendorVersion !== sourceVersion) {
    mismatches.push(`VERSION ${vendorVersion ?? '(missing)'} != ${sourceVersion ?? '(missing)'}`);
  }
  const vendorFiles = new Set(listRuntimeFiles(vendoredDir));
  for (const name of sourceFiles) {
    const src = path.join(sourceDir, name);
    const dst = path.join(vendoredDir, name);
    if (!vendorFiles.has(name)) {
      mismatches.push(`missing ${name}`);
      continue;
    }
    if (hashFile(src) !== hashFile(dst)) mismatches.push(`changed ${name}`);
  }
  for (const name of vendorFiles) {
    if (!sourceFiles.includes(name)) mismatches.push(`extra ${name}`);
  }
  checkFilterDependency(vendoredDir, mismatches);
  return {
    match: mismatches.length === 0,
    sourceVersion,
    vendorVersion,
    vendoredDir,
    mismatches,
  };
}

export function formatReport(result, checkout) {
  const lines = [
    `shared-safety vendor check: ${result.match ? 'MATCH' : 'MISMATCH'}`,
    `checkout: ${path.resolve(checkout)}`,
    `source VERSION: ${result.sourceVersion ?? '(missing)'}`,
    `vendor VERSION: ${result.vendorVersion ?? '(missing)'}`,
    `vendor path: ${result.vendoredDir ?? '(not found)'}`,
  ];
  for (const item of result.mismatches) lines.push(`- ${item}`);
  return lines.join('\n');
}

export function parseArgs(argv) {
  const strict = argv.includes('--strict');
  const positional = argv.filter((arg) => arg !== '--strict');
  return { strict, checkout: positional[0] ?? null };
}

export function main(argv = process.argv.slice(2), { stdout = process.stdout, stderr = process.stderr } = {}) {
  const { strict, checkout } = parseArgs(argv);
  if (!checkout) {
    stderr.write('usage: node scripts/check_shared_safety_vendor.mjs <checkout> [--strict]\n');
    return strict ? 1 : 0;
  }
  if (!existsSync(checkout)) {
    stdout.write(`shared-safety vendor check: MISMATCH\ncheckout: ${path.resolve(checkout)}\n- checkout path not found\n`);
    return strict ? 1 : 0;
  }
  const result = compareVendor({ checkout });
  stdout.write(`${formatReport(result, checkout)}\n`);
  if (strict && !result.match) return 1;
  return 0;
}

const invoked = process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url);
if (invoked) process.exit(main());
