import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, mkdirSync, writeFileSync, readFileSync, cpSync, rmSync, copyFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { compareVendor, SOURCE_DIR, SOURCE_ROOT } from './check_shared_safety_vendor.mjs';

const SCRIPT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), 'check_shared_safety_vendor.mjs');

function tempCheckout() {
  return mkdtempSync(path.join(tmpdir(), 'shared-safety-vendor-'));
}

function copyFilterDeps(parent) {
  mkdirSync(parent, { recursive: true });
  copyFileSync(path.join(SOURCE_ROOT, 'patient-filter.mjs'), path.join(parent, 'patient-filter.mjs'));
  copyFileSync(path.join(SOURCE_ROOT, 'sensitive-patterns.json'), path.join(parent, 'sensitive-patterns.json'));
}

function copyVendor(root, rel = 'shared-safety') {
  const dest = path.join(root, rel);
  mkdirSync(path.dirname(dest), { recursive: true });
  cpSync(SOURCE_DIR, dest, { recursive: true });
  copyFilterDeps(path.dirname(dest));
  return dest;
}

test('matching vendored copy reports MATCH', () => {
  const root = tempCheckout();
  try {
    copyVendor(root);
    const result = compareVendor({ checkout: root });
    assert.equal(result.match, true);
    assert.equal(result.sourceVersion, readFileSync(path.join(SOURCE_DIR, 'VERSION'), 'utf8').trim());
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});

test('src/vendor shared-safety with sibling patient-filter dependency reports MATCH', () => {
  const root = tempCheckout();
  try {
    copyVendor(root, path.join('src', 'vendor', 'shared-safety'));
    const result = compareVendor({ checkout: root });
    assert.equal(result.match, true, result.mismatches.join('; '));
    assert.equal(result.vendoredDir, path.join(root, 'src', 'vendor', 'shared-safety'));
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});

test('src/vendor shared-safety without the parent patient-filter is a mismatch', () => {
  const root = tempCheckout();
  try {
    const dest = path.join(root, 'src', 'vendor', 'shared-safety');
    mkdirSync(path.dirname(dest), { recursive: true });
    cpSync(SOURCE_DIR, dest, { recursive: true });
    const result = compareVendor({ checkout: root });
    assert.equal(result.match, false);
    assert.ok(result.mismatches.some((line) => line.includes('patient-filter dependency patient-filter.mjs')));
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});

test('root shared-safety re-export can load the sibling canonical filter', async () => {
  const mod = await import('../shared-safety/index.mjs');
  assert.equal(typeof mod.readEstop, 'function');
  assert.equal(typeof mod.checkPatientData, 'function');
});

test('changed VERSION or file is a mismatch', () => {
  const root = tempCheckout();
  try {
    const dest = copyVendor(root);
    writeFileSync(path.join(dest, 'VERSION'), '0.0.0\n');
    const versionDrift = compareVendor({ checkout: root });
    assert.equal(versionDrift.match, false);
    assert.ok(versionDrift.mismatches.some((line) => line.startsWith('VERSION')));

    writeFileSync(path.join(dest, 'VERSION'), readFileSync(path.join(SOURCE_DIR, 'VERSION')));
    writeFileSync(path.join(dest, 'bearer.mjs'), '// drifted\n');
    const fileDrift = compareVendor({ checkout: root });
    assert.equal(fileDrift.match, false);
    assert.ok(fileDrift.mismatches.includes('changed bearer.mjs'));
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});

test('CLI is report-only by default and --strict exits 1 on mismatch', () => {
  const missing = tempCheckout();
  const matched = tempCheckout();
  try {
    copyVendor(matched);
    const reportMissing = spawnSync(process.execPath, [SCRIPT, missing], { encoding: 'utf8' });
    assert.equal(reportMissing.status, 0);
    assert.match(reportMissing.stdout, /MISMATCH/);

    const strictMissing = spawnSync(process.execPath, [SCRIPT, missing, '--strict'], { encoding: 'utf8' });
    assert.equal(strictMissing.status, 1);

    const reportMatch = spawnSync(process.execPath, [SCRIPT, matched], { encoding: 'utf8' });
    assert.equal(reportMatch.status, 0);
    assert.match(reportMatch.stdout, /MATCH/);

    const strictMatch = spawnSync(process.execPath, [SCRIPT, matched, '--strict'], { encoding: 'utf8' });
    assert.equal(strictMatch.status, 0);
  } finally {
    rmSync(missing, { recursive: true, force: true });
    rmSync(matched, { recursive: true, force: true });
  }
});
