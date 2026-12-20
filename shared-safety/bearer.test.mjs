import test from 'node:test';
import assert from 'node:assert/strict';
import { bearerMatches, parseBearer, tokensEqual } from './bearer.mjs';

const SAMPLE = ['fixture', 'shared', 'safety', 'sample'].join('-');

test('parseBearer reads a Bearer header and rejects other shapes', () => {
  assert.equal(parseBearer(`Bearer ${SAMPLE}`), SAMPLE);
  assert.equal(parseBearer(`bearer ${SAMPLE}`), SAMPLE);
  assert.equal(parseBearer(`Basic ${SAMPLE}`), null);
  assert.equal(parseBearer(''), null);
  assert.equal(parseBearer(null), null);
});

test('tokensEqual matches identical tokens and rejects others', () => {
  assert.equal(tokensEqual(SAMPLE, SAMPLE), true);
  assert.equal(tokensEqual(SAMPLE, `${SAMPLE}-x`), false);
  assert.equal(tokensEqual('short', SAMPLE), false);
  assert.equal(tokensEqual(SAMPLE, ''), false);
  assert.equal(tokensEqual('', ''), false);
});

test('bearerMatches requires a Bearer header and the expected token', () => {
  assert.equal(bearerMatches(`Bearer ${SAMPLE}`, SAMPLE), true);
  assert.equal(bearerMatches(`Bearer ${SAMPLE}-nope`, SAMPLE), false);
  assert.equal(bearerMatches(`Basic ${SAMPLE}`, SAMPLE), false);
  assert.equal(bearerMatches(`Bearer ${SAMPLE}`, ''), false);
});
