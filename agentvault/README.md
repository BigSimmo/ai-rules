# agentvault: blind use of the two agent vaults (Codex)

`agentvault-mcp.mjs` is a small stdio MCP server (Node, no dependencies, server version `1.0.0`) that lets an
agent that cannot ask Josh (Codex) use the two agent vaults without ever seeing a secret. Josh decided on
3 Dec 2026 to build it instead of opening the desktop-app 1Password MCP to Codex. The `1password` and
`onepassword` MCP names stay denied for Codex.

## What it allows

| Tool | What it does |
| --- | --- |
| `check` | Confirms a service-account token, the pinned `op` version, and which agent vaults are live. Lists ignored `OP_*` variable **names**. |
| `list` | Item metadata (ID, title, category, tags, updated time, URLs without query or fragment) in `Agent API Keys` and/or `Agent Browser Logins`. |
| `find_login` | `Agent Browser Logins` items whose URL matches a non-sensitive site. Metadata only; the fill goes through Hermes `browser_vault_fill` or Josh. |
| `run` | Runs one shell command (`powershell` on Windows, passed as `-EncodedCommand` so quoting cannot change it; `bash` elsewhere) with `Agent API Keys` items injected as env vars (`{"OPENAI_API_KEY": "OpenAI key"}` or `{"K": {"item": "...", "field": "..."}}`). |

## What it forbids

- **Any vault but the two pinned ones.** Each is pinned by ID **and** exact name (`7tagrg6hpcwf2ul6laiuv74egi`
  `Agent API Keys`, `fgp4sytzn7gzj7ssc5q66wna4e` `Agent Browser Logins`). Selectors are exact: no case folding,
  no Unicode normalisation, no `op://` references. A renamed pinned vault is refused, and another vault using a pinned name
  (exactly, or NFKC-equivalent such as full-width letters) is reported and never used; access is by pinned ID only. If the token can see a `Personal`/`Private` vault, every tool refuses.
- **Anything but the service account.** No token, a token that is not `ops_…`, or `op whoami` not reporting
  `SERVICE_ACCOUNT` means refusal. Every `op` call gets a fresh environment: only the token,
  `OP_LOAD_DESKTOP_APP_SETTINGS=false`, `OP_BIOMETRIC_UNLOCK_ENABLED=false`, `OP_CACHE=false` and a private
  empty `OP_CONFIG_DIR`/`HOME`. `OP_ACCOUNT`, `OP_SESSION_*` and `OP_CONNECT_*` never reach `op`. The `op`
  binary must be pinned by absolute path (`AGENTVAULT_OP_PATH`); it is never looked up on `PATH`.
- **Secret values in output.** No tool returns a value. `run` redacts the injected values (raw, base64,
  base64url, hex, URL-encoded, JSON-escaped, UTF-16 base64) and anything token-shaped from the child's output.
  Values shorter than 8 characters are not injected. Errors never echo `op` stdout and are token-scrubbed.
- **Token leakage to the child.** `run` strips every `OP_*` and `AGENTVAULT_*` variable (any case) and
  `BASH_ENV` from the child, then sets only the injected names plus the two desktop-off switches. Injected names
  may not be `OP_*`, `PATH`, loader or shell variables.
- **Browser logins in `run`.** Only `Agent API Keys` items are injectable.
- **Writes.** No item is created, edited or deleted. There is no tool for it.
- **Caller text on the `op` command line.** Vaults and items are resolved to `op`'s own 26-character IDs
  before any `op item get`.
- **Hammering 1Password.** whoami, vault and item lists are cached for 60 s. "Too many requests" starts a
  cooldown (30 s, doubling to 10 min) during which no `op` call is made.

## Hooks

`browser-secret-guard.mjs` names `agentvault` as the one sanctioned vault server (`SANCTIONED_VAULT_SERVER`).
The 1Password always-ask check runs first, so any name that also contains `1password`/`onepassword`
(`mcp__agentvault_1password__x`) is still denied, and `canAsk:false` for Codex is unchanged. The sensitive-site
and port-9222 checks always run on agentvault arguments. `mcp__agentvault__run` is an execution tool in
`protect-ward-flow.mjs` and a shell adapter in `ward-host-hooks.mjs`, so its `command` gets the same deletion,
guard-file, mail, op-secret and publication checks as a normal shell call. `agentvault-mcp.mjs` is a guard
file.

## Residual risks

- `run` executes a command with a real secret in its environment. A command can still exfiltrate the value in a
  form the redactor does not know (encryption, a network upload, a file write). The hooks inspect the command
  line, not what a script it runs does.
- The token lives in Windows Credential Manager (Generic credential `agentvault/OP_SERVICE_ACCOUNT_TOKEN`, this
  user and PC only, DPAPI-protected) and `launch-agentvault.mjs` reads it at start-up into agentvault's own
  environment. It is no longer a user environment variable, so Codex shells and other processes do not inherit it.
  Any process running as Josh can still read the credential through the Windows API; this removes ambient
  exposure, not same-user access. `run` children never receive it.
- Sessions that were already open when the token moved keep the old environment (and a running server copy) until
  they restart.
- The vault scope is ultimately the service account's own grant in 1Password. agentvault's allowlist is a
  second fence, not the first.

## Credential Manager (Windows)

- `credman-token.ps1 -Action Status|Store|Remove` manages the credential and never prints the value
  (`Store -FromUserEnv` copies the current user variable in; plain `Store` prompts with a hidden input).
  `-Action Read` is for the launcher only.
- Undo: `powershell -File agentvault\credman-token.ps1 -Action Remove`, then set the user variable again
  (`setx` or System Properties) and point the Codex `args` back at `agentvault-mcp.mjs` with
  `env_vars = ["OP_SERVICE_ACCOUNT_TOKEN"]`.
- Without a Credential Manager entry the launcher falls back to an inherited `OP_SERVICE_ACCOUNT_TOKEN`.

## Tests

`node --test agentvault/test-agentvault-mcp.mjs` (mock `op`, POSIX) and
`node --test agentvault/test-agentvault-guard.mjs` (hooks) and
`node --test agentvault/test-agentvault-launcher.mjs` (Credential Manager launcher, injected reader). No real `op` call is made by either.

## Registration

`codex-config.toml` is the Codex block. Nothing is installed by this repository; the live registration waits
for Josh's approval at the PR's exact SHA.
