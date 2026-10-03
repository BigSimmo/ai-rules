from pathlib import Path
import hashlib, json

backup = Path(__file__).resolve().parent
before = json.loads((backup / 'before.json').read_text())
root = Path('C:/Users/joshs/ai-rules')
home = Path('C:/Users/joshs')

for item in before['files']:
    assert hashlib.sha256(Path(item['path']).read_bytes()).hexdigest() == item['sha256'], 'Concurrent change: ' + item['path']

def replace_once(text, old, new):
    assert text.count(old) == 1, 'Expected one exact match: ' + old[:70]
    return text.replace(old, new, 1)

def write_preserved(path, text):
    raw = path.read_bytes()
    newline = '\r\n' if b'\r\n' in raw else '\n'
    path.write_bytes(text.replace('\r\n', '\n').replace('\n', newline).encode('utf-8'))

master_path = root / 'global-rules.md'
master = master_path.read_text(encoding='utf-8')
master = replace_once(master,
    'The editable source is `C:/Users/joshs/ai-rules/global-rules.md`; follow its `README.md` to change rules. Open only relevant headings in `working-rules.md` when their detail could affect the task;',
    'The editable source is `C:/Users/joshs/ai-rules/global-rules.md`; the source map and maintenance route are in `C:/Users/joshs/ai-rules/README.md`. Open only relevant headings in `C:/Users/joshs/ai-rules/working-rules.md` when their detail could affect the task;')
master = replace_once(master,
    'and set model and effort at the start rather than switching mid-task (section7 context economy).',
    'and choose adequate model and effort settings at the start, avoiding unnecessary mid-task switches (section7 context economy).')
master = replace_once(master,
    '- **Set model and effort at the start.** A mid-task model switch rebuilds the prompt cache, and on some models an effort change does too. Escalate by sending the hard part to a separately tiered subagent. Existing escalation rules and required reasoning floors stand; when the main task genuinely changes, switch or start a fresh chat.',
    '- **Choose settings for the task.** Prefer stable model and effort settings, but adjust when capability, required reasoning or task evidence warrants it. Cache effects depend on the model, client and change; do not claim every effort change breaks cache. Delegate escalation only when permitted and its total benefit justifies child context and coordination. Required reasoning and review floors stand; cache preservation never makes delegation mandatory. When the objective genuinely changes, follow section2 routing.')
master = replace_once(master,
    '- **Fresh context at real boundaries.** An unrelated task gets a fresh chat or clear; the same objective continues (section2 routing). Compact long sessions at a natural break with a focus note. After two failed corrections on the same point, checkpoint, clear and restate the task. Write the rule16 checkpoint and state any uncommitted work before any clear or compaction; never clear mid-diagnosis.',
    '- **Fresh context when justified.** An unrelated objective gets a fresh chat; the same objective continues (section2 routing). Prefer manual compaction at a natural break, but permit it within a long task when context pressure warrants it. Write the rule16 checkpoint and state any uncommitted work before deliberate clearing or manual compaction; keep it current for automatic compaction. After two failed corrections, reassess the cause, evidence and method. Reset context only when it is contributing to failure, preserving diagnostic evidence first. Compaction can reduce total input cost despite losing some cache reuse.')
master = replace_once(master,
    '- **Scripts and hooks do deterministic work silently.** They print only what the model must act on; failures and blocks still print clearly. New hooks need Josh\'s approval.',
    '- **Keep deterministic output concise.** Scripts and hooks print only what the model must act on, including decisive verification summaries when needed. Preserve exit status, failures and blocks; silence is not proof of success. New hooks need Josh\'s approval.')
master = replace_once(master,
    '- **Wait without polling.** Background long runs with a completion notification; no sleep-and-check loops. Poll external state only at the rate it changes, within any stricter project limits.',
    '- **Use supported completion waits.** Prefer host-supported notifications or blocking waits for long runs. When unavailable, use bounded, spaced checks suited to the expected change rate and stricter project limits. Avoid rapid sleep-and-check loops, preserve required progress updates, and do not create a watcher or monitoring service without authority.')
write_preserved(master_path, master)

allocation_path = root / 'codex-subagent-allocation.md'
allocation = allocation_path.read_text(encoding='utf-8')
allocation = replace_once(allocation,
    'Keep the prompt cache warm. Do not change model or reasoning effort mid-chat: OpenAI lists both,\nwith tool-set changes and compaction, as prompt-cache breakers. Escalate by spawning a\ndifferently set subagent. Compact only at a task boundary after the checkpoint is written;\n`/status` shows context use. Filter long command output to the decisive lines before it enters\nthe conversation.',
    'Prefer stable prompt prefixes and adequate task settings. Avoid unnecessary model/effort\nswitches; cache effects depend on the model and client. OpenAI documents supported API effort\nupdates that preserve the earlier prefix; this is not proof that a Codex setting change does so.\nEscalate through a differently set child only when delegation is permitted and worthwhile;\notherwise use the supported task-appropriate route. Preserve required reasoning/review floors.\nPrefer manual compaction at a natural break, but allow it during a long task when needed.\nCheckpoint owned work and evidence first; keep the checkpoint current for automatic compaction.\n`/status` shows context use, not measured cache savings or total task cost.\n\nFor Codex `functions.exec`, select needed fields, counts and decisive lines before calling\n`text()`; avoid printing entire result objects or tool inventories. Keep pass/fail evidence,\nexit status and enough real diagnostics to establish the cause; retain full logs when needed.\nUse bounded briefs/forks when explicit routing is needed and supported; full-history forks\ninherit settings in the current collaboration tool. Do not reset after a fixed failure count: diagnose\nfirst. Measure comparable accepted tasks, including child work, retries, elapsed time and checks,\nusing available telemetry. Context bytes, cache reuse, billed cost and latency are distinct.\n\nSources checked 3 October 2026: [OpenAI prompt caching](https://developers.openai.com/api/docs/guides/prompt-caching),\n[Codex subagents](https://learn.chatgpt.com/docs/agent-configuration/subagents) and\n[configuration reference](https://learn.chatgpt.com/docs/config-file/config-reference).')
write_preserved(allocation_path, allocation)

claude_path = home / '.claude/CLAUDE.md'
claude = claude_path.read_text(encoding='utf-8')
claude = replace_once(claude,
    '- **Ward Flow:** "commit as you go" and "fold home" below are Josh\'s standing request, so local\n  commits and folds into the ward line need no further asking. Pushing, pull requests and anything\n  reaching `origin/main` still do.',
    '- **Ward Flow:** follow the current project\'s local commit and integration rules. The former\n  Database fold-home procedure is historical and grants no current integration authority.\n  Pushing, pull requests and anything reaching `origin/main` need applicable user authority.')
claude = replace_once(claude,
    '- Choose model and effort at session start; escalate through a tiered subagent, not a mid-task\n  `/model` switch (each switch rebuilds the prompt cache).',
    '- Choose adequate settings at session start; avoid unnecessary switches. Adjust when task\n  evidence or required reasoning warrants it; delegate escalation only when permitted and useful.')
claude = replace_once(claude,
    '- Hooks and scripts you write print nothing on success.\n- Write the checkpoint before `/clear` or `/compact`. CLAUDE.md edits apply only after `/clear`,\n  `/compact` or a new session.',
    '- Keep deterministic output concise; preserve required verification summaries, failures and blocks.\n- Checkpoint before deliberate clearing or manual compaction; keep it current for automatic\n  compaction. Prefer natural breaks, but allow compaction within a long task when needed.\n- Verify startup instruction changes in a fresh session; do not assume existing chats hot-reload.')
write_preserved(claude_path, claude)

readme_path = root / 'README.md'
readme = readme_path.read_text(encoding='utf-8')
assert '## Token-economy review follow-up - 3 October 2026' not in readme
readme += '\n\n## Token-economy review follow-up - 3 October 2026\n\n'
readme += ('Josh approved the Codex review corrections: task-based model/effort adjustment, permitted useful delegation, '
           'compaction when needed with continuity preserved, diagnosis before context resets, supported completion waits '
           'and concise verification output. Shared core now uses absolute source-map/detail paths. Claude\'s outside-block '
           'notes retain its native import and current project authority while removing the contradictory Database fold-home grant. '
           'Codex allocation section5 adds bounded function output and honest total-task measurement. '
           'Backup/evidence: `archive/backup-token-economy-review-20261003T154754Z`. '
           'No configuration, permission, hook, scheduler, implementation skill or product-repository edits are authorised by this amendment. '
           'The existing generated Gemini rules-reference block is updated through the maintained sync.\n')
readme += ('\nFor local Claude Code, `.claude/CLAUDE.md` imports `core.md`; the long master and detailed reference are not '
           'automatically imported in full. Verify the actual session home/environment and loaded memory files in a fresh '
           'session before diagnosing a missing rule. Ordinary Chat, Cowork, WSL and remote/cloud environments have distinct '
           'access/loading routes. File equality and offline prompt rendering do not prove compliance, desktop hot reload, '
           'cache savings or remote activation. The private Library mirror and manual GUI/chat deliveries remain pending.\n')
write_preserved(readme_path, readme)

crosswalk_path = root / 'rule-crosswalk-2026-10-01.csv'
crosswalk = crosswalk_path.read_text(encoding='utf-8')
assert 'TE06-20261003' not in crosswalk
crosswalk += ('TE06-20261003,Absolute shared source map,clarified,core introduction and README,Canonical master and relevant detail use explicit paths; no full-master startup import.\n'
              'TE07-20261003,Absolute model-effort and delegation rule,qualified,core rule6; detail section7; Codex allocation section5; Claude Context economy,Stable defaults preferred; supported task-based changes and required floors retained; delegation only when permitted and useful.\n'
              'TE08-20261003,Task-boundary-only compaction and fixed-failure reset,qualified,detail section7; Codex allocation section5; Claude Context economy,Permit needed compaction during long tasks; preserve checkpoint and diagnostic evidence; automatic compaction may occur; reassess failures before reset.\n'
              'TE09-20261003,Absolute no-polling and silent-success wording,qualified,detail section7 and Claude Context economy,Use supported waits or bounded checks; preserve decisive verification summaries and exit status; no new watcher authority.\n'
              'TE10-20261003,Contradictory global Claude Ward fold-home grant,corrected,Claude outside-block Ward note,Existing dedicated-repository scope wins; retired Database fold procedure grants no current integration authority; protected-work safeguards retained.\n'
              'TE11-20261003,Codex function output and measurement,clarified,Codex allocation section5,Select decisive fields before text; bounded briefs preserve routing and review independence; no measured savings or blanket config changes.\n')
write_preserved(crosswalk_path, crosswalk)
print(json.dumps({'edited_sources': ['global-rules.md','codex-subagent-allocation.md','README.md','rule-crosswalk-2026-10-01.csv',str(claude_path)], 'backup':str(backup)}))
