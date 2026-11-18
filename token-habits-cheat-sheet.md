# Token habits — Josh's cheat sheet (updated 4 October 2026)

For you, not loaded by any AI tool.

## Starting
- One topic per chat. New unrelated job: new chat. Same job tomorrow: resume the same chat.
- Name the file, screen or behaviour when you can ("the bed board drawer won't close on phone").
  Specific asks mean fewer files read.
- Say the end stage up front: "draft only", "fix and commit", "just tell me".
- Pick the model at the start: Sonnet for everyday work, Opus for hard judgement or debugging.
  Change it only when the task really needs it (context reuse and billing depend on the model, client and cache; no fixed switching cost is established).

## During
- Unrelated side question: `/btw <question>` (stays out of the chat history).
- Went off track? Press Esc twice (`/rewind`) instead of arguing it back over many messages.
- Corrected the same thing twice and it's still wrong: ask it to step back and reassess. If old
  context is the problem, ask for a checkpoint, then `/clear` and restate the task cleanly.

## Long sessions
- At a natural pause: `/compact focus on <what matters next>`. Mid-task is fine if the chat is
  getting very long; ask for a checkpoint first.
- After changing rules or CLAUDE.md, start a new chat; open chats keep the old rules.

## Checking
- Claude Code: `/context` shows what's taking space; `/usage` shows cost and cache hit rate.
- Codex: `/status` shows context use.

## Don't
- Switch models mid-task without a reason: context reuse and cost vary by model, client and cache. Check available usage telemetry; savings are unmeasured.
- Paste whole logs: paste the error line.
- Ask "is it done yet?": it tells you when it finishes.
