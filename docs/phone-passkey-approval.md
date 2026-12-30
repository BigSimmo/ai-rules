# Verifying a private phone approval

This optional verifier is inactive unless the owner provisions a trusted public credential and the protected intake releases an individual decision. The administrator and Outlook credentials are separate. This change does not create credentials, turn on sending, change routine admin automation, grant an agent approval authority or authorize irreversible commands.

## Release contract

Use an independently administered HTTPS origin with a fresh owner session. Only a protected private intake may enrol a device, using an independent one-use, session-bound grant. Require a new WebAuthn user-verified assertion for each action. Never rely on an email header, a generic chat acknowledgement or an agent-supplied key. Do not describe this as biometric-only.

The Windows installer must validate ownership and access controls on every parent, refuse reparse points, preserve the existing signer map, and validate the public credential out of band. Only administrators may install or replace a pin. Only the separate intake identity may create release markers. Agents and executors must have no write, delete, ownership or ACL-change access to this trust state. Do not enable the route if those permissions, origin administration, or reviewer isolation are uncertain.

Alongside the existing owner key map for the relevant executor:

- The mail pin is `passkey-mail-v1.json` and the administrator pin is `passkey-admin-v1.json`. Each contains purpose (mail or admin), rp (bare host), id (credential identifier) and spki (DER public key). Binary fields are unpadded base64url. Register ES256 only.
- Each pin has a matching `passkey-mail-releases` or `passkey-admin-releases` directory. The file named by the one-use receipt ID contains only the 32 raw bytes of `SHA256(canonical_unsigned_record || 0x00 || decoded_signature_envelope)`, where `||` concatenates bytes. Require exclusive creation and flush before handoff.
- For existing v2 typed records with the corresponding reserved key ID, use a 32-byte random base64url ID, a matching phone message reference, an exact single step/target and question, hard-line risk, exact typed send or run, and a SHA-256 of the authenticated preview. Expiry must be at most 120 seconds after the user typed the confirmation. The signature is standard base64 of the UTF-8 JSON assertion envelope. Its id, client, auth and signature fields use unpadded base64url.
- The challenge is base64url of SHA-256 over the ASCII string `pc-passkey-v1`, one zero byte and the canonical unsigned record. Register and authenticate using a maintained WebAuthn library. The guards additionally check the signed client data and 37-byte authenticator data independently. No extensions, iframe or cross-origin ceremony. Flags require presence and verification, with valid backup eligibility and state. The intake checks counters and reserves the target before release.

All original target, privacy, policy, ownership, command and replay checks still apply. Retain the sole Outlook profile and ledger. An uncertain result requires reconciliation with the original executor. Do not clear a reservation or resubmit. To disable, stop intake and withdraw the relevant pin into protected backup storage. Keep old keys, releases and ledgers intact. Test with synthetic data before any activation.

Run `python -m unittest test_mail_passkey test_mail_approval test_mail_intake test_approval_record`, `node --test scripts/admin-broker/test-passkey.mjs` and `node scripts/admin-broker/test-owner-record.mjs`.
