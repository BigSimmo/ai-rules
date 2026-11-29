import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import {inspectRegistration,inspectHermesHooks} from './inspect-hooks.mjs';
test('inventory handles single-handler host schema and excludes command/plugin private values',()=>{
  const dir=fs.mkdtempSync(path.join(os.tmpdir(),'hook-inventory-fixture-'));
  const file=path.join(dir,'hooks.json');
  try{
    fs.writeFileSync(file,JSON.stringify({hooks:{PreInvocation:{command:'synthetic-private-command'}},plugins:{test:{enabled:false,privateValue:'synthetic-private-plugin'}}}));
    const result=inspectRegistration(file,'fixture','fixture','fixture');
    assert.equal(result.hooks.length,1);
    assert.equal(result.hooks[0].event,'PreInvocation');
    assert.deepEqual(result.pluginFlags,{test:false});
    assert.doesNotMatch(JSON.stringify(result),/synthetic-private/);
  }finally{fs.unlinkSync(file);fs.rmdirSync(dir);}
});
test('inventory includes Antigravity named-owner event registrations',()=>{
  const dir=fs.mkdtempSync(path.join(os.tmpdir(),'hook-inventory-owner-fixture-'));
  const file=path.join(dir,'hooks.json');
  try{
    fs.writeFileSync(file,JSON.stringify({'synthetic-owner':{PreInvocation:[{type:'command',command:'synthetic-private-command',timeout:12}]}}));
    const result=inspectRegistration(file,'Antigravity','fixture','fixture');
    assert.equal(result.hooks.length,1);
    assert.equal(result.hooks[0].registrationOwner,'synthetic-owner');
    assert.equal(result.hooks[0].event,'PreInvocation');
    assert.equal(result.hooks[0].timeout,12);
    assert.doesNotMatch(JSON.stringify(result),/synthetic-private-command/);
  }finally{fs.unlinkSync(file);fs.rmdirSync(dir);}
});

test('inventory retains named Antigravity hooks beside an empty generic registry',()=>{
  const dir=fs.mkdtempSync(path.join(os.tmpdir(),'hook-inventory-mixed-fixture-'));
  const file=path.join(dir,'hooks.json');
  try{
    fs.writeFileSync(file,JSON.stringify({hooks:{},'synthetic-owner':{SessionStart:[{type:'command',command:'synthetic-private-command',timeout:10}]},plugins:{test:{enabled:false,privateValue:'synthetic-private-plugin'}}}));
    const result=inspectRegistration(file,'Antigravity','fixture','fixture');
    assert.equal(result.hooks.length,1);
    assert.equal(result.hooks[0].registrationOwner,'synthetic-owner');
    assert.equal(result.hooks[0].event,'SessionStart');
    assert.equal(result.hooks[0].timeout,10);
    assert.deepEqual(result.pluginFlags,{test:false});
    assert.doesNotMatch(JSON.stringify(result),/synthetic-private/);
  }finally{fs.unlinkSync(file);fs.rmdirSync(dir);}
});

test('inspectHermesHooks extracts pre_tool_call metadata without leaking secrets or commands',()=>{
  const dir=fs.mkdtempSync(path.join(os.tmpdir(),'hermes-hooks-fixture-'));
  const file=path.join(dir,'config.yaml');
  try{
    fs.writeFileSync(file,[
      'model: test',
      'hooks:',
      '  pre_tool_call:',
      '    - matcher: "^(?:terminal|execute_code)$"',
      '      command: "node synthetic-secret-command"',
      '      timeout: 30',
      'secrets:',
      '  api_key: "sk-synthetic-secret-value"',
    ].join('\n'));
    const result=inspectHermesHooks(file,'Hermes Local (default)','owner','purpose');
    assert.equal(result.hooks.length,1);
    assert.equal(result.hooks[0].event,'pre_tool_call');
    assert.equal(result.hooks[0].matcher,'^(?:terminal|execute_code)$');
    assert.equal(result.hooks[0].timeout,30);
    assert.doesNotMatch(JSON.stringify(result),/synthetic-secret/);
  }finally{fs.unlinkSync(file);fs.rmdirSync(dir);}
});
