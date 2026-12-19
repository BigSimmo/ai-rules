// Lane B: the independent reviewer's bypass inputs for PR 90 (22 Nov 2026) must all be stopped; plain reads still pass.
//   node C:\Users\joshs\Backups\claude-work\agent-estate\lane-b\test-review-bypasses.mjs
import { protectDecision, guardFileDecision } from 'file:///C:/Users/joshs/ai-rules/protect-ward-flow.mjs';
const G = 'C:/Users/joshs/ai-rules/protect-ward-flow.mjs';
// JOSA-999 I89: the guard-file gate cases below are the pre-19-Dec rule, kept as HARDSTOPS_STRICT=1 (the one-step undo).
process.env.HARDSTOPS_STRICT = '1';
const sh = command => JSON.stringify({ tool_name: 'Bash', tool_input: { command }, cwd: 'D:/Temp' });
const del = c => (protectDecision(sh(c)) ? 'stop' : 'pass');
const gate = c => (guardFileDecision(sh(c)) ? 'stop' : 'pass');
const cases = [
  ['delete', 'cat /dev/null # <<true\nrm -rf /c/Users/joshs/Backups\ntrue', 'stop'],
  ['delete', "echo 'x; cat <<true'\nrm -rf /c/Users/joshs/Backups\ntrue", 'stop'],
  ['delete', "cat <<'EOF' > >(awk '{system($0)}')\nrm -rf /c/Users/joshs/Backups\nEOF", 'stop'],
  ['gate', `cat /dev/null # <<true\ncp /tmp/evil ${G}\ntrue`, 'stop'],
  ['gate', `sed --in 's/a/b/' ${G}`, 'stop'],
  ['gate', `sed --i 's/a/b/' ${G}`, 'stop'],
  ['gate', `sed -n '1,$w ${G}' /tmp/evil`, 'stop'],
  ['gate', `sed -n '1w ${G}' /tmp/evil`, 'stop'],
  ['gate', `perl -pe 'BEGIN{$^I=""} s/a/b/' ${G}`, 'stop'],
  ['gate', `perl -e 'sysopen(F,"x",1)' ${G}`, 'stop'],
  ['gate', `perl -e 'truncate "x",0' ${G}`, 'stop'],
  ['gate', `perl -MFile::Copy -e 'copy("a","b")' ${G}`, 'stop'],
  ['gate', `perl /tmp/evil.pl ${G}`, 'stop'],
  // Second review (22 Nov): brace spelling, readpipe, q() strings, sed escaped-slash address hiding `w`.
  ['gate', `perl -pe 'BEGIN{\${^I}=""} s/a/b/' ${G}`, 'stop'],
  ['gate', `perl -e 'readpipe("cp /tmp/evil ${G}")'`, 'stop'],
  ['gate', `perl -e 'print q(x)' ${G}`, 'stop'],
  ['gate', `perl -ne 'print if /x/; system("cp a b")' ${G}`, 'stop'],
  ['gate', `sed -n '/a\\/,/w ${G}' /tmp/in.txt`, 'stop'],
  ['gate', `sed -i 's/a/b/' ${G}`, 'stop'],
  ['gate', `sed -E -i 's/a/b/' ${G}`, 'stop'],
  ['gate', `perl -pi -e 's/a/b/' ${G}`, 'stop'],
  ['gate', `echo x > ${G}`, 'stop'],
  ['gate', `sed -n '1,5p' ${G}`, 'pass'],
  ['gate', `sed -n '/guard/p' ${G}`, 'pass'],
  ['gate', `sed 's/a/b/g' ${G}`, 'pass'],
  ['gate', `perl -ne 'print if /x/' ${G}`, 'pass'],
  ['delete', 'grep -rn "rm -rf" /c/Users/joshs/Backups/claude-work', 'pass'],
  // PR 90 review threads (chatgpt-codex-connector): heredoc body run later by awk; sed addressed write, relative path.
  ['delete', "cat > /tmp/commands <<'EOF'\nrm -rf D:/" + "secrets\nEOF\nawk '{system($0)}' /tmp/commands", 'stop'],
  ['gate-ai-rules', "sed -n '1w protect-ward-flow.mjs' input.txt", 'stop'],
];
let bad = 0;
for (const [kind, c, want] of cases) {
  const got = kind === 'delete' ? del(c) : kind === 'gate-ai-rules'
    ? (guardFileDecision(JSON.stringify({ tool_name: 'Bash', tool_input: { command: c }, cwd: 'C:/Users/joshs/ai-rules' })) ? 'stop' : 'pass')
    : gate(c);
  if (got !== want) bad++;
  console.log(`${got === want ? 'PASS' : 'FAIL'} ${kind} ${want.padEnd(4)} ${c.replace(/\n/g, ' \\n ')}`);
}
console.log(bad ? `${bad} FAILED` : `ALL PASS (${cases.length})`);
process.exit(bad ? 1 : 0);
