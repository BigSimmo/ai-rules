// Pure setup-test contracts. No file reads, hooks, provider calls or memory writes.
import {createHash} from 'node:crypto';
const CLIENTS=['claude','codex','antigravity','agents','cursor'];
// Reviewed six-line explanation only, not a general Markdown-section exemption.
const CODEX_OVERLAY_SHA256='2c2888121fa2c72fdf064d5a3a8653ac0deb1ccd280c2f9bd4432638e593dd4e';
export function modelRoutingIsAdvisory(hooks) {
  return Array.isArray(hooks)&&hooks.every(hook=>typeof hook?.command==='string'&&!/require-subagent-model/.test(hook.command));
}
function sharedBody(copy) {
  if(copy.client!=='codex')return copy.body;
  const matches=[...copy.body.matchAll(/\n## Installed Codex integration \(7 November 2026\)\n\n[^\n]+\n\n## Workflow policy\n/g)];
  if(matches.length===0)return copy.body;
  if(matches.length!==1)return null;
  const [match]=matches;
  if(createHash('sha256').update(match[0]).digest('hex')!==CODEX_OVERLAY_SHA256)return null;
  return copy.body.slice(0,match.index)+copy.body.slice(match.index+match[0].length);
}
export function sharedMemoryWorkflowsAgree(copies) {
  if(!Array.isArray(copies)||copies.length!==CLIENTS.length)return false;
  const names=copies.map(copy=>copy?.client);
  if(new Set(names).size!==CLIENTS.length||!CLIENTS.every(name=>names.includes(name)))return false;
  if(copies.some(copy=>typeof copy.body!=='string'||!copy.body.trim()))return false;
  const shared=copies.map(sharedBody);
  return !shared.includes(null)&&new Set(shared).size===1;
}
