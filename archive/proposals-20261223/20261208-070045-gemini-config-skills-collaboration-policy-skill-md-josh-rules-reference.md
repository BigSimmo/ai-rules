# Rules proposal from .gemini/config/skills/collaboration-policy/SKILL.md

- Detected: 08 Dec 2026 07:00 (PC clock)
- Block: josh-rules-reference (source `working-rules.md`)
- Edit id: d572ffea-gemini-config-skills-collaboration-policy-skill-md-josh-rules-reference
- Source version: 17421f5d; edited copy: d572ffea
- Status: captured for owner review.

Review: in the weekly rules batch (Josh approves each change).

```diff
--- working-rules.md (source)
+++ .gemini/config/skills/collaboration-policy/SKILL.md (agent edit)
@@ -48,6 +48,10 @@
 
 **Phone access to local services.** When an approved private preview, tool or other self-hosted service is slow or unreachable on Josh’s phone, default to an authenticated Cloudflare HTTPS route where supported. Use owner-only Cloudflare Access for browser previews and the approved connector authentication for MCP endpoints. Verify the entry page or connector, its dependent links, and the unauthenticated deny response before sharing. Use Tailscale Serve as the private fallback. Ward Flow previews use synthetic data.
 
+<!-- BEGIN:phone-login-links -->
+**PC-local links on Josh's phone.** Never send a bare `http://localhost:PORT/...` or `127.0.0.1` link. Convert it with `phonelink "<url>"` on the PC (prints `https://<browser-host>/p/PORT/...`, owner-only Cloudflare Access, port open 60 min). For OAuth sign-ins that return to localhost, send the normal sign-in link and tell Josh to paste the final can't-connect localhost address at https://<browser-host>/cb. Hermes Local rewrites links automatically. A localhost link from Hermes Cloud points at the cloud machine, not this PC — run those sign-ins on the PC via the PC bridge. Details: `C:\Users\joshs\Tools\PhoneLoginLinks\README.md`.
+<!-- END:phone-login-links -->
+
 **MCP authorization.** Start from the intended client’s official connector dashboard with its registered HTTPS callback, or use its official device-code flow. For Cloud Hermes, use its dedicated dashboard and name the intended connector. For a desktop-only callback, finish in the browser on the machine running the client or use the approved private browser takeover. Josh completes consent. Keep OAuth codes and PKCE material in the provider flow and follow any separately approved fallback for that connector.
 
 ### Telegram Desktop
```
