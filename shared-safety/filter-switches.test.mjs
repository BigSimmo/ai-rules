import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, rmSync, writeFileSync, utimesSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import {
  DEFAULT_SWITCHES,
  HARDLINE_SWITCHES,
  clearSwitchesCache,
  isFilterEnabled,
  isHardlineSwitch,
  readSwitches,
} from './filter-switches.mjs';

test('defaults match the shared filter switch contract', () => {
  assert.deepEqual(DEFAULT_SWITCHES, {
    paperclip_privacy_filter: false,
    paperclip_secret_filter: false,
    paperclip_upload_scan: false,
    memory_auto_capture: true,
    memory_patient_filter: true,
    documents_cloud_privacy_gate: true,
    documents_unlabelled_strict: false,
    documents_colab_filter: false,
    mail_wa_health_draft_only: true,
    outbound_secret_filter: true,
  });
  assert.deepEqual([...HARDLINE_SWITCHES].sort(), [
    'mail_wa_health_draft_only',
    'outbound_secret_filter',
  ]);
  assert.equal(isHardlineSwitch('outbound_secret_filter'), true);
  assert.equal(isHardlineSwitch('mail_wa_health_draft_only'), true);
  assert.equal(isHardlineSwitch('paperclip_privacy_filter'), false);
});

test('missing or malformed switches.json falls back safely to defaults', () => {
  clearSwitchesCache();
  const dir = mkdtempSync(path.join(tmpdir(), 'josh-filters-mjs-'));
  try {
    const missing = path.join(dir, 'does-not-exist.json');
    assert.deepEqual(readSwitches({ path: missing }), DEFAULT_SWITCHES);
    assert.equal(isFilterEnabled('memory_patient_filter', { path: missing }), true);
    assert.equal(isFilterEnabled('paperclip_privacy_filter', { path: missing }), false);

    const badJson = path.join(dir, 'bad.json');
    writeFileSync(badJson, '{not valid json', 'utf8');
    assert.deepEqual(readSwitches({ path: badJson }), DEFAULT_SWITCHES);

    const nonBool = path.join(dir, 'nonbool.json');
    writeFileSync(nonBool, JSON.stringify({ memory_patient_filter: 'yes', paperclip_privacy_filter: true }), 'utf8');
    const parsed = readSwitches({ path: nonBool });
    assert.equal(parsed.memory_patient_filter, true);
    assert.equal(parsed.paperclip_privacy_filter, true);
  } finally {
    rmSync(dir, { recursive: true, force: true });
    clearSwitchesCache();
  }
});

test('hot-reloads updated switches.json with zero restart and honours env override', () => {
  clearSwitchesCache();
  const dir = mkdtempSync(path.join(tmpdir(), 'josh-filters-hot-'));
  const file = path.join(dir, 'switches.json');
  const prevEnv = process.env.JOSH_FILTER_SWITCHES_PATH;
  try {
    process.env.JOSH_FILTER_SWITCHES_PATH = file;
    writeFileSync(file, JSON.stringify({ paperclip_privacy_filter: false, memory_patient_filter: true }), 'utf8');
    const t0 = new Date(Date.now() - 5000);
    utimesSync(file, t0, t0);
    assert.equal(isFilterEnabled('paperclip_privacy_filter'), false);
    assert.equal(isFilterEnabled('memory_patient_filter'), true);

    // Update file and bump mtime so cache invalidates immediately.
    writeFileSync(file, JSON.stringify({ paperclip_privacy_filter: true, memory_patient_filter: false }), 'utf8');
    const t1 = new Date(Date.now() + 2000);
    utimesSync(file, t1, t1);
    assert.equal(isFilterEnabled('paperclip_privacy_filter'), true);
    assert.equal(isFilterEnabled('memory_patient_filter'), false);

    // BOM-prefixed JSON still parses cleanly.
    writeFileSync(file, '\uFEFF' + JSON.stringify({ documents_colab_filter: true }), 'utf8');
    const t2 = new Date(Date.now() + 4000);
    utimesSync(file, t2, t2);
    assert.equal(isFilterEnabled('documents_colab_filter'), true);
  } finally {
    if (prevEnv === undefined) delete process.env.JOSH_FILTER_SWITCHES_PATH;
    else process.env.JOSH_FILTER_SWITCHES_PATH = prevEnv;
    rmSync(dir, { recursive: true, force: true });
    clearSwitchesCache();
  }
});
