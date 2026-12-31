#!/usr/bin/env node
// Regression tests for B2-03 (SAFE-PHI-01 + ADV-SAFETY-02) in memory-guard.mjs.
// Synthetic names/numbers only.
import test from 'node:test';
import assert from 'node:assert/strict';
import { memoryDecision, memoryReasons, memoryWritePhiDecision } from './memory-guard.mjs';

const PHI_CONTENT = 'Patient: Jane Citizen, UMRN A1234567';
const BYPASSED_SLUGS = [
  'SUPERMEMORY_UPDATE_TARGET',
  'SUPERMEMORY_CREATE_THREAD',
  'SUPERMEMORY_INGEST_FINDING',
  'SUPERMEMORY_ADD_USER_PROFILE',
  'SUPERMEMORY_SAVE_READING_LIST',
];

test('all 5 previously bypassed Supermemory write slugs now hard-deny PHI', () => {
  for (const slug of BYPASSED_SLUGS) {
    const direct = memoryWritePhiDecision({
      tool_name: 'mcp__composio__COMPOSIO_MULTI_EXECUTE_TOOL',
      tool_input: { tool_slug: slug, content: PHI_CONTENT },
    });
    assert.equal(direct?.hard, true, `tool_slug ${slug} must block PHI`);

    const nested = memoryDecision(
      {
        tool_name: 'mcp__composio__COMPOSIO_MULTI_EXECUTE_TOOL',
        tool_input: { tools: [{ tool_slug: slug, arguments: { content: PHI_CONTENT } }] },
      },
      { refused: true },
    );
    assert.equal(nested?.hard, true, `tools[].tool_slug ${slug} must block PHI`);

    const workbench = memoryWritePhiDecision({
      tool_name: 'mcp__composio__COMPOSIO_REMOTE_WORKBENCH',
      tool_input: { code: `run_composio_tool("${slug}", {"content": "${PHI_CONTENT}"})` },
    });
    assert.equal(workbench?.hard, true, `workbench ${slug} must block PHI`);
  }
});

test('other memory providers and write-verb + read-noun slugs also block PHI', () => {
  for (const slug of [
    'MEM0_UPDATE_TARGET',
    'ZEP_ADD_USER_PROFILE',
    'LETTA_SAVE_READING_LIST',
    'SUPERMEMORY_UPDATE_USER_PROFILE',
    'SUPERMEMORY_GET_OR_CREATE_THREAD',
    'SUPERMEMORY_CUSTOM_ACTION',
  ]) {
    const d = memoryWritePhiDecision({
      tool_name: 'mcp__composio__COMPOSIO_MULTI_EXECUTE_TOOL',
      tool_input: { tool_slug: slug, content: PHI_CONTENT },
    });
    assert.equal(d?.hard, true, slug);
  }
  const lower = memoryWritePhiDecision({
    tool_name: 'mcp__composio__COMPOSIO_REMOTE_WORKBENCH',
    tool_input: { code: `call("supermemory_add_user_profile", "${PHI_CONTENT}")` },
  });
  assert.equal(lower?.hard, true);
});

test('plain read slugs remain allowed', () => {
  for (const slug of [
    'SUPERMEMORY_GET_DOCUMENT',
    'SUPERMEMORY_LIST_MEMORIES',
    'SUPERMEMORY_SEARCH_MEMORIES',
    'SUPERMEMORY_FIND_MEMORIES',
    'SUPERMEMORY_READ_MEMORY',
    'SUPERMEMORY_QUERY_MEMORIES',
    'SUPERMEMORY_FETCH_PROFILE',
    'SUPERMEMORY_RETRIEVE_MEMORY',
    'SUPERMEMORY_WHOAMI',
    'SUPERMEMORY_PROFILE',
    'SUPERMEMORY_DOCUMENTS_LIST',
  ]) {
    const d = memoryWritePhiDecision({
      tool_name: 'mcp__composio__COMPOSIO_MULTI_EXECUTE_TOOL',
      tool_input: { tool_slug: slug, content: PHI_CONTENT },
    });
    assert.equal(d, null, `read slug ${slug} should not trigger write check`);
  }
});

test('SLUG_DELETE catches ERASE, WIPE, CLEAR, and RESET without matching PRESET', () => {
  for (const slug of [
    'SUPERMEMORY_DELETE_MEMORY',
    'SUPERMEMORY_ERASE_MEMORY',
    'SUPERMEMORY_WIPE_ALL',
    'SUPERMEMORY_CLEAR_MEMORIES',
    'MEM0_RESET_USER',
    'ZEP_RESET',
    'LETTA_CLEAR',
  ]) {
    assert.ok(
      memoryReasons('mcp__composio__COMPOSIO_MULTI_EXECUTE_TOOL', { tool_slug: slug }).length > 0,
      `${slug} must be blocked as a memory delete`,
    );
  }
  assert.deepEqual(
    memoryReasons('mcp__composio__COMPOSIO_MULTI_EXECUTE_TOOL', { tool_slug: 'SUPERMEMORY_GET_PRESET' }),
    [],
  );
});

test('method=GET bypass on memory-host workbench and proxy-with-body calls is closed', () => {
  const workbenchGet = memoryWritePhiDecision({
    tool_name: 'mcp__composio__COMPOSIO_REMOTE_WORKBENCH',
    tool_input: {
      method: 'GET',
      code: `requests.post("https://api.supermemory.ai/v3/documents", json={"content": "${PHI_CONTENT}"})`,
    },
  });
  assert.equal(workbenchGet?.hard, true, 'workbench with method=GET must still screen PHI');

  const workbenchGetNoVerb = memoryWritePhiDecision({
    tool_name: 'mcp__composio__COMPOSIO_REMOTE_WORKBENCH',
    tool_input: {
      method: 'GET',
      code: `client("https://api.supermemory.ai/v3/documents", "${PHI_CONTENT}")`,
    },
  });
  assert.equal(workbenchGetNoVerb?.hard, true, 'workbench with method=GET and memory host must still screen PHI');

  const proxyBodyGet = memoryWritePhiDecision({
    tool_name: 'mcp__composio__COMPOSIO_PROXY_EXECUTE',
    tool_input: {
      method: 'GET',
      endpoint: 'https://api.supermemory.ai/v3/documents',
      body: { content: PHI_CONTENT },
    },
  });
  assert.equal(proxyBodyGet?.hard, true, 'proxy GET with body must still screen PHI');
  assert.match(proxyBodyGet?.message ?? '', /blocked saving/);

  const proxyParamsPhiGet = memoryWritePhiDecision({
    tool_name: 'mcp__composio__COMPOSIO_PROXY_EXECUTE',
    tool_input: {
      method: 'GET',
      endpoint: 'https://api.supermemory.ai/v3/documents',
      params: { q: PHI_CONTENT },
    },
  });
  assert.equal(proxyParamsPhiGet?.hard, true, 'proxy GET with PHI in params.q must still be hard-blocked');
  assert.match(proxyParamsPhiGet?.message ?? '', /blocked sending/);

  const proxyEndpointPhiGet = memoryWritePhiDecision({
    tool_name: 'mcp__composio__COMPOSIO_PROXY_EXECUTE',
    tool_input: {
      method: 'GET',
      endpoint: `https://api.supermemory.ai/v3/documents?q=${PHI_CONTENT}`,
    },
  });
  assert.equal(proxyEndpointPhiGet?.hard, true, 'proxy GET with PHI in endpoint URL must still be hard-blocked');
  assert.match(proxyEndpointPhiGet?.message ?? '', /blocked sending/);

  const proxyEndpointEncodedPhiGet = memoryWritePhiDecision({
    tool_name: 'mcp__composio__COMPOSIO_PROXY_EXECUTE',
    tool_input: {
      method: 'GET',
      endpoint: `https://api.supermemory.ai/v3/documents?q=${encodeURIComponent(PHI_CONTENT)}`,
    },
  });
  assert.equal(proxyEndpointEncodedPhiGet?.hard, true, 'proxy GET with URL-encoded PHI in endpoint must still be hard-blocked');
  assert.match(proxyEndpointEncodedPhiGet?.message ?? '', /blocked sending/);

  for (const tool of [
    'mcp__composio__COMPOSIO_PROXY_EXEC',
    'mcp__composio__COMPOSIO_PROXY_WORKBENCH',
    'mcp__composio__COMPOSIO_PROXY_BASH',
    'mcp__composio__COMPOSIO_PROXY_CODE',
  ]) {
    const d = memoryWritePhiDecision({
      tool_name: tool,
      tool_input: {
        method: 'GET',
        endpoint: 'https://api.supermemory.ai/v3/documents',
        params: { q: PHI_CONTENT },
      },
    });
    assert.equal(d?.hard, true, `${tool} GET with PHI must be hard-blocked`);
    assert.match(d?.message ?? '', /blocked saving/, `${tool} must remain classified as a write, not plain proxy GET`);
  }

  const plainProxyGet = memoryWritePhiDecision({
    tool_name: 'mcp__composio__COMPOSIO_PROXY_EXECUTE',
    tool_input: {
      method: 'GET',
      endpoint: 'https://api.supermemory.ai/v3/documents',
    },
  });
  assert.equal(plainProxyGet, null, 'plain proxy GET without body should remain allowed');

  const plainProxyGetParams = memoryWritePhiDecision({
    tool_name: 'mcp__composio__COMPOSIO_PROXY_EXECUTE',
    tool_input: {
      method: 'GET',
      endpoint: 'https://api.supermemory.ai/v3/documents',
      params: { limit: 10, q: 'workflow checklist' },
    },
  });
  assert.equal(plainProxyGetParams, null, 'clean non-PHI proxy GET with params should remain allowed');
});
