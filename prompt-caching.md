# Prompt caching for every agent (Josh, 23 Dec 2026)

On-demand reference for `working-rules.md` §2a "Prompt caching". Open it when you build, change or review anything that sends prompts to a model: an agent, a harness, a cron job, a bot, a script or a provider setting.

Josh asked (23 Dec 2026) that every agent gets the benefit of prompt caching "across any model at any time". A cached read costs 2.5 to 50% of normal input, depending on the provider and model, and it comes back faster. It only works when the start of the prompt is byte-for-byte the same as an earlier request. These rules keep it that way. They never outrank a safety, privacy or review rule.

## The rules (every provider, every model)

1. **Stable first, changing last.** Build every request in this order: tool definitions, then the system or developer instructions, then the conversation, then the new turn. Anything that changes per request goes at the end, never in the tool list or the system prompt. That covers the time or date, request or run IDs, random IDs, retrieved search or memory results, per-user names and status lines. A date is fine only if it is fixed for the whole session (for example "conversation started on").
2. **Same bytes every time.** Serialise JSON with sorted keys and fixed separators. Sort tool lists by name. Never build a prompt by iterating a set or an unordered map. Keep whitespace and line endings fixed.
3. **Keep the conversation's settings still.** Within one conversation, do not change the model, the tool list, the system prompt, reasoning effort or thinking settings unless the task needs it. Each change throws away the cache. Where the provider has an in-conversation way to change these, use it (see the per-provider notes).
4. **Append, never rewrite.** Add new turns to the end. Do not edit, reorder or delete earlier turns, and do not inject a reminder and then remove it next turn. Compaction or summarising resets the cache, so do it rarely and at natural pauses (§2a "Long sessions").
5. **One conversation, one cache key.** Where the provider takes a routing key (OpenAI `prompt_cache_key`, OpenRouter `session_id` or `x-session-id`, xAI `x-grok-conv-id`), send one stable value per conversation or per recurring job. Derive it from the conversation, never from the request or the clock, so cron fires of one job share it and unrelated chats do not.
6. **Side calls reuse the parent's prefix.** A summary, sub-agent, reviewer or retry that should hit the parent's cache must copy the parent's model, tools and system prompt exactly and add its own text at the end. An independent reviewer keeps its own context and never inherits the author's conversation.
7. **Don't pay for caches nobody reads.** A one-shot request with no follow-up should not carry a paid cache write marker (Anthropic writes cost more than normal input). Short prompts below the provider's minimum never cache, so don't pad them.
8. **Measure before you claim.** Check the provider's cached-token field (below) on two back-to-back requests. If reads stay at zero, diff the two request bodies and find the first byte that differs. Report savings as unknown unless measured (§2a "Honesty").

## Per provider (checked against each provider's docs on 23 Dec 2026)

### Anthropic (Claude, direct or through Bedrock, Vertex, Foundry or OpenRouter)
- Caching is opt-in. Mark it with `cache_control: {"type": "ephemeral"}` on a content block (at most 4 per request), or one top-level `cache_control` for automatic placement on the growing conversation. Bedrock `bedrock-runtime` has no top-level automatic caching, so use block markers there.
- Good layout for agent loops: one marker on the last block of the fixed system prompt, plus automatic (or a rolling marker) at the end of the conversation.
- Lifetime: 5 minutes by default (writes 1.25x), or `"ttl": "1h"` (writes 2x). Use 1 hour only when a person may pause 5 to 60 minutes between turns. Machine-paced loops stay on 5 minutes. Longer TTL markers must come before shorter ones.
- Reads: 0.1x on most models, 0.05x on Opus 5.6 and 5.5 and Sonnet 5.6 and 5.5, 0.025x on Fable 5.2 and 5.1.
- Minimum cacheable prefix: 512 tokens on Opus 5.x, Sonnet 5.5 and 5.6, Haiku 5.5 and Fable. Older models need 1,024 to 4,096.
- Change instructions mid-conversation with a `{"role": "system"}` message appended to `messages` (supported on current models) instead of editing the top-level `system`.
- Check: `usage.cache_read_input_tokens` and `usage.cache_creation_input_tokens`.
- Claude Code caches on its own. Use `/usage` to see the hit rate.

### OpenAI (API, Codex, ChatGPT backend)
- Caching is automatic. No marker needed. The minimum is 1,024 tokens on GPT-5.6 and later. For earlier models OpenAI says it varies with request settings.
- GPT-5.6 and later: optional explicit breakpoints (up to 4). Lifetime through `prompt_cache_options.ttl`: `"30m"` (default) or `"12h"`. Writes cost 1.25x (30 minutes) or 2.5x (12 hours), reads 0.1x (0.05x on several GPT-6.x models).
- Earlier models: `prompt_cache_retention` `in_memory` or `24h` (GPT-5.5 and GPT-5.5 Pro accept only `24h`), no write charge.
- `prompt_cache_key`: send one stable key per conversation (rule 5). Keep each key under about 15 requests a minute, or spread busy traffic across several fixed keys.
- **GPT-6.2 and later on the Responses API:** top-level `instructions` are placed after `input` and billed at the full uncached rate on every request. Put reusable instructions in the first `developer` message at the start of `input` instead, and keep `instructions` for one-off guidance.
- Change reasoning effort on GPT-6 and later by appending a `configuration_update` input item. Leave the top-level `reasoning.effort` as it was.
- Check: `usage.input_tokens_details.cached_tokens` (Responses) or `usage.prompt_tokens_details.cached_tokens` (Chat Completions), and `cache_write_tokens` where shown.

### Google Gemini
- Implicit caching is on by default for Gemini 2.5 and later. Minimum 2,048 tokens on Gemini 2.5, 4,096 on Gemini 4 Argon and the current Gemini 3.x models (3.1 Pro, 3.6 Flash, 3.8 Flash). Put large shared content first and send similar requests close together.
- Gemini 4 agent loops: the previous request is reused only when the new request adds at least about 2,050 tokens, so batch small tool results where you can.
- Explicit caching (`cachedContent`, paid storage, default lifetime 1 hour) exists on Gemini 2.5 and 3 only. Gemini 4 Argon and later do not support it.
- Check: `usage_metadata.cached_content_token_count`.

### OpenRouter
- Passes each provider's caching through. Anthropic, Gemini explicit and Qwen need `cache_control` markers. OpenAI, Grok, Moonshot, DeepSeek and Gemini implicit cache automatically.
- Send a stable `session_id` (body) or `x-session-id` (header) per conversation. Without one, OpenRouter falls back to `prompt_cache_key`, then to a hash of the first messages. It keeps the same provider for the session so the cache stays warm. The session ends after 60 minutes with no requests, and each successful request resets that timer. A manual `provider.order` overrides this.
- `openrouter/auto` may pick a different model on a later turn, which loses the cache. Prefer a fixed model for long chats.
- Check: `usage.prompt_tokens_details.cached_tokens`, `cache_write_tokens` and `cache_discount`.

### Others
- xAI (Grok): automatic. Send one per conversation: `prompt_cache_key` in the body or the `x-grok-conv-id` header. They do the same job, and the key wins if both are sent.
- DeepSeek, Moonshot: automatic.
- MiniMax: caching is automatic on both its own API and its Anthropic-compatible `/anthropic` endpoint, with no markers needed and only a cache-read price listed (M3 included, checked 23 Dec 2026). The docs don't say whether existing `cache_control` markers are honoured or ignored, so leave any that are already there.

## Where the agents stand (23 Dec 2026 check)

| Agent | Models it uses | Caching |
| --- | --- | --- |
| Hermes (Local and Cloud) | Claude, OpenAI Codex, OpenRouter, MiniMax and others | Built in for every route: 4 Claude markers with a fixed-prefix split, content-addressed `prompt_cache_key`, xAI and OpenRouter session keys, auto lifetime (1 hour for chats, 5 minutes for machine runs). One gap: GPT-6.2+ on `api.openai.com` sends the system prompt as top-level `instructions` (unused while the API lane is off). Fix in hermes-agent PR 22. |
| OpenClaw (PC and Cloud) | OpenAI GPT-6.x through the Codex subscription, `openrouter/auto` fallback | Codex caches automatically. Uses `contextPruning.mode: cache-ttl`. |
| Claude Code (incl. Paperclip Claude runs, Telegram relay routines) | Claude | Caches on its own. |
| Codex (incl. Paperclip Codex runs) | OpenAI | Caches on its own. |
| Edge voice | Workers AI | Not applicable. |

Sources: [Anthropic prompt caching](https://platform.claude.com/docs/en/build-with-claude/prompt-caching), [OpenAI prompt caching](https://developers.openai.com/api/docs/guides/prompt-caching), [Gemini context caching](https://ai.google.dev/gemini-api/docs/generate-content/caching), [OpenRouter prompt caching](https://openrouter.ai/docs/guides/best-practices/prompt-caching). Provider rules change: check the live page before relying on a number.
