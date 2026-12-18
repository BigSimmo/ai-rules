import { test } from 'node:test';
import assert from 'node:assert/strict';
import { guardDecision } from './cloud-origin-shell-guard.mjs';

const issueId = '1d8d34cd-3510-40ca-a6b7-622bcd6be3cf';
function decision(method, input, host = 'claude') {
  return guardDecision({tool_name:'mcp__paperclip__paperclip' + method, tool_input:input},
    {host, env:{PC_TASK_ORIGIN:'hermes-cloud'}}).decision;
}
test('Claude can list the Hub and read the two review documents', () => {
  assert.equal(decision('ListDocuments', {issueId}), 'allow');
  for (const key of ['controls','overview']) assert.equal(decision('GetDocument', {issueId,key}), 'allow');
});
test('Other issues, keys, fields, hosts and mutations stay outside the exception', () => {
  for (const id of [undefined, 'other', issueId + '/other', [issueId]]) {
    assert.equal(decision('ListDocuments', {issueId:id}), 'deny');
    assert.equal(decision('GetDocument', {issueId:id,key:'overview'}), 'deny');
  }
  const read = {issueId,key:'controls'};
  for (const input of [{issueId}, {...read,key:'exceptions'}, {...read,other:true}])
    assert.equal(decision('GetDocument', input), 'deny');
  for (const method of ['ListDocuments','UpsertIssueDocument','GetDocumentExtra','DeleteDocument'])
    assert.equal(decision(method,read), 'deny');
  assert.equal(decision('GetDocument', read, 'hermes'), 'deny');
});
