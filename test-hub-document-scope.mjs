import { test } from 'node:test';
import assert from 'node:assert/strict';
import { guardDecision } from './cloud-origin-shell-guard.mjs';
// Josh, 19 Dec 2026 (guard strip): the cloud-only refusals checked here are the HARDSTOPS_STRICT=1 undo, passed in each env below.

const issueId = '1d8d34cd-3510-40ca-a6b7-622bcd6be3cf';
function decision(method, input, host = 'claude') {
  return guardDecision({tool_name:'mcp__paperclip__paperclip' + method, tool_input:input},
    {host, env:{PC_TASK_ORIGIN:'hermes-cloud',HARDSTOPS_STRICT:'1'}}).decision;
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

function wrapped(args, host = 'antigravity', name = 'call_mcp_tool') {
  return guardDecision({toolCall:{name,args}}, {host,env:{PC_TASK_ORIGIN:'hermes-cloud',HARDSTOPS_STRICT:'1'}}).decision;
}
const call = {ServerName:'paperclip',ToolName:'paperclipGetDocument',Arguments:{issueId,key:'overview'}};
test('Antigravity can list the Hub and read only its review pair', () => {
  assert.equal(wrapped({...call,ToolName:'paperclipListDocuments',Arguments:{issueId}}),'allow');
  for (const key of ['controls','overview']) assert.equal(wrapped({...call,Arguments:{issueId,key}}),'allow');
});
test('Antigravity rejects wrong routes, mutations, ambiguous fields and wrong documents', () => {
  for (const Arguments of [null,{},JSON.stringify(call.Arguments),{issueId,key:'other'},
    {issueId:'other',key:'overview'},{...call.Arguments,extra:1}])
    assert.equal(wrapped({...call,Arguments}),'deny');
  for (const ToolName of ['paperclipListDocuments','paperclipUpsertIssueDocument','paperclipDeleteDocument',
    'paperclipGetIssue',['paperclipGetDocument']]) assert.equal(wrapped({...call,ToolName}),'deny');
  assert.equal(wrapped({...call,ServerName:'other'}),'deny');
  assert.equal(wrapped({...call,serverName:'other'}),'deny');
  assert.equal(wrapped(call,'claude'),'deny');
  assert.equal(wrapped(call,'antigravity','run_command'),'deny');
  assert.equal(decision('GetDocument',call.Arguments,'antigravity'),'deny');
});
