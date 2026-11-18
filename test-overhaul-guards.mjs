import { spawnSync } from 'node:child_process';
import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';
// The hook next to this test file, so a checkout or copy tests its own hook (same file in ai-rules).
const hook = fileURLToPath(new URL('./run-ward-shell-hook.mjs', import.meta.url));
const cases = [
  ['git worktree remove D:/Worktrees/wf-x', 'allow'],
  ['git worktree prune', 'allow'],
  ['git worktree remove --force D:/Worktrees/wf-x', 'deny'],
  ['rm -rf D:/Worktrees/wf-x', 'deny'],
  ['rm -rf C:/Users/joshs/Backups/x', 'deny'],
  ['rm notes/ward-summary.txt', 'allow'],
  ['rm -rf node_modules', 'allow'],
  ['git push origin feature/x', 'allow'],
  ['git push origin main', 'deny'],
  ['git push -u origin HEAD:master', 'deny'],
  ['git push --force-with-lease origin feat', 'deny'],
  ['git -C D:/Repos/x push origin +feat', 'deny'],
  ['cd x && git push origin main', 'deny'],
  ['git push origin feature/main-fix', 'allow'],
  ["echo '- **Every repo:** `git push` to `main`/`master`'", 'allow'],
  ['git commit -m "never push to main"', 'allow'],
  ['python - <<EOF\n- Every repo: `git push` to `main`\nEOF', 'allow'],
];
let bad = 0;
for (const [command, want] of cases) {
  const r = spawnSync(process.execPath, [hook, 'guard', 'claude'], {
    input: JSON.stringify({ tool_name: 'Bash', tool_input: { command }, cwd: 'D:/Repos/Caring-contacts' }), encoding: 'utf8' });
  assert.equal(r.status, 0, r.error?.message ?? r.stderr);
  const got = /"permissionDecision":"deny"/.test(r.stdout) ? 'deny' : 'allow';
  if (got !== want) bad++;
  console.log(`${got === want ? 'ok  ' : 'FAIL'} ${got.padEnd(5)} ${command}`);
}
process.exit(bad ? 1 : 0);
