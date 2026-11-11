// Synthetic shared policies plus the one reviewed explanatory overlay; no host hooks run.
import assert from 'node:assert/strict';
import test from 'node:test';
import {readFileSync} from 'node:fs';
import {sharedMemoryWorkflowsAgree,modelRoutingIsAdvisory} from './setup-suite-test-helpers.mjs';
const overlay=readFileSync(new URL('./fixtures/setup-suite/codex-reviewed-overlay.md',import.meta.url),'utf8');
const policy='# Synthetic workflow\n\nOne writer only.\n';
const copies=()=>['claude','codex','antigravity','agents','cursor'].map(client=>({client,body:policy}));
const withOverlay=()=>copies().map(copy=>copy.client==='codex'?{...copy,body:policy+overlay}:copy);
test('advisory model routing does not require a model-selection hook',()=>{
 assert.equal(modelRoutingIsAdvisory([]),true);
 assert.equal(modelRoutingIsAdvisory([{command:'node synthetic-guard.mjs'}]),true);
});
test('a mandatory model gate cannot pass the advisory-registration assertion',()=>{
 assert.equal(modelRoutingIsAdvisory([{command:'node run-ward-shell-hook.mjs require-subagent-model claude'}]),false);
});
test('identical shared workflow needs no explanatory overlay',()=>assert.equal(sharedMemoryWorkflowsAgree(copies()),true));
test('only the reviewed Codex overlay is excluded from shared-policy comparison',()=>assert.equal(sharedMemoryWorkflowsAgree(withOverlay()),true));
test('changed shared policy cannot hide behind the reviewed overlay',()=>{
 const values=withOverlay();values[1].body=values[1].body.replace('One writer only.','Another writer.');
 assert.equal(sharedMemoryWorkflowsAgree(values),false);
});
test('an altered explanatory paragraph is not a reviewed overlay',()=>{
 const values=withOverlay();values[1].body=values[1].body.replace('sole automatic writer','additional automatic writer');
 assert.equal(sharedMemoryWorkflowsAgree(values),false);
});
test('an unexpected Codex section remains visible to exact comparison',()=>{
 const values=withOverlay();values[1].body+='\n## Unexpected section\nDifferent policy.\n';
 assert.equal(sharedMemoryWorkflowsAgree(values),false);
});
test('duplicate recognized overlays are rejected',()=>{
 const values=withOverlay();values[1].body+=overlay;
 assert.equal(sharedMemoryWorkflowsAgree(values),false);
});
test('the Codex overlay is not stripped from another client',()=>{
 const values=copies();values[0].body+=overlay;
 assert.equal(sharedMemoryWorkflowsAgree(values),false);
});
test('missing, duplicate and empty copies cannot agree',()=>{
 assert.equal(sharedMemoryWorkflowsAgree(copies().slice(1)),false);
 const duplicate=copies();duplicate[0].client='codex';assert.equal(sharedMemoryWorkflowsAgree(duplicate),false);
 const empty=copies().map(copy=>({...copy,body:''}));assert.equal(sharedMemoryWorkflowsAgree(empty),false);
});
