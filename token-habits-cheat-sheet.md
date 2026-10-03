# Token habits — Josh's cheat sheet (3 October 2026)

For you, not loaded by any AI tool.

## Starting
- One topic per chat. New unrelated job: new chat. Same job tomorrow: resume the same chat.
- Name the file, screen or behaviour when you can ("the bed board drawer won't close on phone").
  Specific asks mean fewer files read.
- Say the end stage up front: "draft only", "fix and commit", "just tell me".
- Pick the model at the start: Sonnet for everyday work, Opus for hard judgement or debugging.

## During
- Unrelated side question: `/btw <question>` (stays out of the chat history).
- Went off track? Press Esc twice (`/rewind`) instead of arguing it back over many messages.
- Corrected the same thing twice and it's still wrong: ask for a checkpoint, then `/clear` and
  restate the task in one clean message.

## Long sessions
- At a natural pause: `/compact focus on <what matters next>`. Not mid-debugging.
- After changing rules or CLAUDE.md, start a new chat; open chats keep the old rules.

## Checking
- Claude Code: `/context` shows what's taking space; `/usage` shows cost and cache hit rate.
- Codex: `/status` shows context use.

## Don't
- Switch models mid-task: it re-reads the whole chat at full price.
- Paste whole logs: paste the error line.
- Ask "is it done yet?": it tells you when it finishes.
