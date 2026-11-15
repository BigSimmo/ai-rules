// Offline test for the draft exception: git and checkout identity are mocked; nothing runs on the network.
import { mergedBranchCleanupAllowed as allow } from './ward-merged-branch-cleanup.mjs';

const MAIN = 'a'.repeat(40), MERGED = 'b'.repeat(40), OPEN = 'c'.repeat(40);
const run = (dir, args) => {
  if (args[0] === 'rev-parse') return MAIN + '\n';
  if (args[0] === 'ls-remote') return args.slice(2).map(r => { const b = r.slice(11); return b === 'gone' ? null : `${b.startsWith('open') ? OPEN : MERGED}\t${r}`; }).filter(Boolean).join('\n');
  if (args[0] === 'merge-base') { if (args[2] !== MERGED) throw new Error('not ancestor'); return ''; }
  throw new Error('unexpected git call');
};
const identity = d => ({ dedicated: /Ward-Flow$/i.test(d.replace(/["']/g, '')) });
const opts = { environment: {}, identity, run };
const W = 'D:/Repos/Ward-Flow';
const c = (command, tool = 'Bash', cwd = W) => allow({ tool_name: tool, tool_input: { command }, cwd }, opts);
const cases = [
  [true, 'git fetch origin'], [true, 'git fetch --prune origin main'], [true, `git -C ${W} ls-remote origin refs/heads/feat/x`],
  [true, 'git push origin --delete feat/merged-1 feat/merged-2'],
  [true, 'git fetch origin && git push origin --delete feat/x; git push origin --delete gone'],
  [true, 'git -C "D:\\Repos\\Ward-Flow" push origin --delete feat/x', 'PowerShell'],
  [false, 'git push origin --delete open/unmerged'], [false, 'git push origin --delete main'], [false, 'git push origin --delete live'],
  [false, 'git push origin --delete feat/x main'], [false, 'git push --force origin --delete feat/x'], [false, 'git push origin :feat/x'],
  [false, 'git push origin feat/x'], [false, 'git push upstream --delete feat/x'], [false, 'git push origin --delete +feat/x'],
  [false, 'git push origin --delete feat/x', 'Bash', 'D:/Repos/PsychSift'], [false, 'git -C D:/Repos/Database push origin --delete feat/x'],
  [false, 'git push origin --delete $B'], [false, 'git push origin --delete feat/x; r' + 'm -rf D:/Repos/Ward-Flow'],
  [false, 'git fetch origin +refs/heads/*:refs/remotes/origin/*'], [false, 'GIT_DIR=x git fetch origin'],
  [false, 'git -c core.sshCommand=x fetch origin'], [false, 'git pull origin main'],
  [false, 'git push origin --delete feat/x > out.txt'], [false, 'git fetch origin', 'Edit'],
  [false, 'cd /d/Repos/Ward-Flow && git fetch origin'],
];
let bad = 0;
for (const [want, cmd, tool, cwd] of cases) {
  const got = c(cmd, tool, cwd);
  if (got !== want) bad++;
  console.log(`${got === want ? 'ok  ' : 'FAIL'} ${String(got).padEnd(5)} ${cmd}${cwd ? ' @' + cwd : ''}`);
}
const env = allow({ tool_name: 'Bash', tool_input: { command: 'git fetch origin' }, cwd: W }, { ...opts, environment: { GIT_DIR: 'x' } });
if (env !== false) bad++;
console.log(`${env === false ? 'ok  ' : 'FAIL'} env GIT_DIR selector refused`);
process.exit(bad ? 1 : 0);
