# Dot ↔ Paperclip reconnect runbook

Use this when Dot says "UNAUTHORIZED: This app connection requires reauthentication", or ChatGPT > Settings > Plugins > Paperclip Dot shows "Authentication update required".

Josh does **one** step: reconnect in ChatGPT and paste a pairing code. Agents do everything else.

## Why it happens

- Dot's ChatGPT plugin (Paperclip Dot, `https://paperclip-mcp.joshsimpson.me/mcp/runner`) asks Paperclip only for the `paperclip:agent` scope.
- Paperclip issues a refresh token only when `offline_access` is granted. Without one, the 4-hour access token expires and ChatGPT shows "Authentication update required". Confirmed 14 Dec 2026: grant scopes `["paperclip:agent"]`, access-only token.
- Fix: `/opt/paperclip/patches/ensure-dot-agent-refresh-patch.mjs` on the Paperclip VM (marker `PAPERCLIP_DOT_AGENT_REFRESH_PATCH_V1`) gives Dot's agent grant a refresh token. It applies at every Paperclip start (ExecStartPre). Check that it's installed before assuming a reconnect is needed.
- Reconnecting requires a **pairing code** on the "Connect ChatGPT to Paperclip" page (`paperclip-mcp.joshsimpson.me/dot-connect/...`). The code is single-use, lasts 15 minutes, and must be made under Josh's own Paperclip account. It goes on that page, never in Dot's chat.

## Agent steps

1. **Confirm it's really signed out.** Read-only, on the VM. SSH through IAP with `gcloud compute ssh paperclip-cloud --project gen-lang-client-0689052844 --zone australia-southeast1-a --tunnel-through-iap`. To pass a multi-line script from Git Bash, base64 it and run `echo <b64> | base64 -d | bash`. Run:
   - `sudo journalctl -u paperclip --since -6h -o cat | grep '"url":"/mcp/runner'`. If there's no `POST /mcp/runner/oauth/token 200` since the last expiry, it's signed out.
   - Note: `grep -c` with zero matches exits 1, which makes plink fail. Append `; true`.
2. **Make the pairing code just before Josh is ready.** In the built-in browser, which is signed in to `paperclip-mcp.joshsimpson.me` as Josh, run on any Paperclip page:
   ```js
   const u='/api/companies/9ce3e1b6-321c-44a2-9d62-f9a2956dbf01/agents/9237e699-fa45-4fe1-97db-5ca0d5aec812/dot-binding';
   const cur=(await fetch(u).then(r=>r.json())).binding;
   const r=await fetch(u,{method:'POST',headers:{'Content-Type':'application/json'},
     body:JSON.stringify(cur&&cur.status==='pairing'?{replaceBindingId:cur.id}:{})});
   const j=await r.json(); window.__pc=j.pairingCode; j.expiresAt   // read window.__pc separately
   ```
   This replaces an expired pending pairing. Don't press "Revoke" after making a code, because that cancels it.
3. **Send Josh the code and these steps, in one message with the expiry time:**
   1. ChatGPT > Settings > Plugins > Paperclip Dot > **Reconnect**.
   2. On "Connect ChatGPT to Paperclip", sign in to Paperclip if asked, paste the code, and tap **Allow agent connection**.
   3. Reply "done".
4. **Verify.** Look for `POST /mcp/runner/oauth/token 200` in the VM log. `GET .../dot-binding` should show `status: connected`.
5. **Event subscription.** Dot accepts instructions only from Josh, so give Josh this text to send to Dot: "Josh here. Please subscribe to paperclip.dot.mailbox_updated for your current Paperclip binding and confirm the event test passes." When it works, the binding shows `subscriptionVerified` and `readyAt`.

## Pitfalls seen 13–14 Dec 2026

- Several reconnects stopped at `/oauth/authorize 303`, the pairing-code page, because no code was at hand. A code made too early expires, since it lasts only 15 minutes.
- Dot refuses instructions relayed by other agents. That is correct behaviour.
- The Settings > Plugins Reconnect popup is blocked in the agent browser pane. Josh must tap it on his own device.
