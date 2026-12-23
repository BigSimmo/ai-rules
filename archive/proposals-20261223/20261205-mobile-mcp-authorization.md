# MCP authorization from phones

- Detected 5 December 2026, Perth time.
- Proposed by Codex in response to Josh’s request to make future MCP authorizations reliable on his phone.
- Status is awaiting owner review. Proposed insertion in `global-rules.md`, §5, before Telegram Desktop.

> **Phone MCP authorization.** When Josh needs to authorize an MCP connector on a phone, give him the client’s trusted connector dashboard and start a fresh authorization with the client’s registered HTTPS callback, or use its official device-code flow when available. For Cloud Hermes use `https://insurgent-hologram-0872--dash.agents.nousresearch.com/mcp` and name the intended connector. Desktop loopback links belong in the browser on the machine running the client. For a desktop-only Windows client, use the approved private browser takeover when available so Josh can approve from his phone in that browser, or have him finish on the computer running the client. Keep OAuth codes, callback URLs carrying codes, session state and PKCE material out of chat and handoffs. Josh completes consent.

Evidence is the verified HTTPS callback and successful retrieval in `01a23bf8-e33a-7652-9532-0f3a149b41ab`. Windows Tailscale Serve was checked and reports the private `/takeover` mapping. The staged gateway catches phone requests for loopback callbacks before consent. External providers continue to control their own callbacks.
