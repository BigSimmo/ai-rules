// The lighter patient filter, made-up details only. fixtures/light-cases.json also drives test-light-filter.py.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { lightFilter, lightText } from './light-filter.mjs';

const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8');
const cases = JSON.parse(read('./fixtures/light-cases.json'));

test('hides the three kinds, keeps the rest, and changes nothing the second time', () => {
  for (const [text, gone, kept] of cases.hide) {
    const out = lightText(text);
    for (const g of gone) assert.ok(!out.includes(g), `${text} => ${out}`);
    for (const k of kept) assert.ok(out.includes(k), `${text} => ${out}`);
    assert.equal(lightText(out), out);
  }
});
test('ordinary text passes unchanged', () => {
  for (const text of cases.pass) assert.equal(lightText(text), text);
});
test('every dose stays whole after a patient number', () => {
  const { units, amounts, places } = cases.doses;
  for (const place of places) for (const amount of amounts) for (const unit of units) {
    const [before, after] = place.split('{d}');
    const dose = `${amount} ${unit} IV${after}`;
    const out = lightText(before + dose);
    assert.ok(out.endsWith(dose), `${before + dose} => ${out}`);
  }
});
test('fields and tables', () => {
  for (const [value, want] of cases.objects) assert.deepEqual(lightFilter(value).value, want);
});
test('the OpenClaw plugin carries the same copies', () => {
  for (const name of ['light-filter.mjs', 'light-finder.mjs', 'light-guard.mjs']) {
    assert.equal(read(`./openclaw/estop-guard-plugin/${name}`), read(`./${name}`), name);
  }
});
