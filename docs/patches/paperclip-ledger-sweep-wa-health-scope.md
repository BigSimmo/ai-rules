# PC Hermes ledger sweep: narrow WA Health label exception (draft, 12 Dec 2026)

Status: **draft, not installed.** Follow the [Agent contract](../../AGENT-CONTRACT.md#rules) for PR review and any later live installation.

## What blocked JOSA-317

- **Guard:** `C:\Users\joshs\.paperclip\adapters\paperclip-run-helper.mjs`, function `hasSensitiveContent`.
  - Pattern `WA_HEALTH_PATTERNS` → `wa_health_label` (line 443): `/\b(?:wa\s+health|healthwa)\b/i`.
  - It blocks because the text also matched `WA_MAIL_OR_PATIENT_SIGNAL_RE` (the word "patient").
- **Called from:** `run-hermes-local.mjs` line 201, `hasSensitiveContent(prompt)`, before the run is dispatched.
- **Text on the board:** `[hermes-local] Dispatch blocked by safety guard (wa_health_label).` (JOSA-317, 02:31 UTC).
- **Words in the task that tripped it:** "Never copy patient, clinical or WA Health content anywhere".

## The change

1. **New file in ai-rules:** `paperclip-ledger-sweep-scope.mjs`, with tests in `test-paperclip-ledger-sweep-scope.mjs`. It lets a `wa_health_label` hit through only when all of these hold:
   - the task text carries `[scope: notion-ledger-status-owner-dedupe]`;
  - there is no mail signal: no health.wa.gov.au address, no message headers, no send/reply-all/forward, and no standalone mail, email, inbox, mailbox or Outlook word (even inside "never read mail");
   - there is no patient-record signal: no DOB, clinical or progress notes, referral, discharge summary, diagnosis or medication list;
   - "patient", "clinical", UMRN/MRN, Medicare and IHI appear only inside an exclusion rule.
2. **PC adapter patch (unversioned files, applied by hand after merge):**
   - `paperclip-run-helper.mjs`: `hasSensitiveContent` gains an optional `ledgerSweepCheck`. It applies only to `wa_health_label`, and only after the hard patterns have passed. Diff below.
   - `run-hermes-local.mjs` line 201: pass the check, loaded from ai-rules. If it can't be loaded, the guard stays strict:
     ```js
     let ledgerSweepCheck = null;
     try {
       ({ waHealthLedgerSweepAllowed: ledgerSweepCheck } = await import(
         pathToFileURL("C:/Users/joshs/ai-rules/paperclip-ledger-sweep-scope.mjs").href));
     } catch { /* strict */ }
     const guard = hasSensitiveContent(prompt, { ledgerSweepCheck });
     ```
   - No other agent's wrapper changes. The output check (`run-hermes-local.mjs` line 331) stays strict, so a summary that mentions WA Health is still redacted on the board.
3. **Re-word JOSA-317..319 after install:** start each with the scope tag, and say "status, owner and dedupe fields only".

## What stays as it was

- Token, UMRN/MRN, Medicare and IHI patterns with numbers always block. They are checked first and never relaxed.
- `wa_health_domain` (health.wa.gov.au) always blocks.
- WA Health mail stays draft-only: any mail signal refuses the exception.
- Every task without the tag behaves exactly as before.

## Tests

- `node --test test-paperclip-ledger-sweep-scope.mjs`: 6 pass.
- Adapter simulation against a patched copy of the live helper (not installed): 6 pass. It checked that:
  - the old JOSA-317 text is still blocked;
  - the tagged sweep passes;
  - tagged mail is blocked;
  - a UMRN with a number is blocked;
  - the domain is blocked;
  - behaviour is unchanged without the option.

## Rollback

- **PC:** restore the two adapter backups taken before install:
  - `Backups\claude-work\paperclip-e2e-20261212\guard\paperclip-run-helper.before-ledger-scope.mjs`
  - `Backups\claude-work\paperclip-e2e-20261212\guard\run-hermes-local.before-ledger-scope.mjs`

  Or delete the `ledgerSweepCheck` lines: with no check passed, the guard is strict again.
- **ai-rules:** revert this PR. If the module is missing, the adapter's dynamic import fails and the guard stays strict.

## Adapter diff (paperclip-run-helper.mjs)

```diff
@@ -454,7 +454,7 @@
  * a guarded label (wa_health_label) mentioned only inside an exclusion rule ("no WA Health mail")
  * does not count as a hit; every other mention still does. Without it the search is strict, as before.
  */
-export function hasSensitiveContent(text, { labelCheck = null } = {}) {
+export function hasSensitiveContent(text, { labelCheck = null, ledgerSweepCheck = null } = {}) {
   const input = String(text ?? "");
   const hits = (pat) => {
     if (typeof labelCheck !== "function") return pat.regex.test(input);
@@ -472,6 +472,11 @@
   for (const pat of WA_HEALTH_PATTERNS) {
     if (hits(pat)) {
       if (WA_MAIL_OR_PATIENT_SIGNAL_RE.test(input) || !WA_GOVERNANCE_CONTEXT_RE.test(input)) {
+        // ai-rules paperclip-ledger-sweep-scope.mjs: the one narrow exception (Notion ledger sweep,
+        // status/owner/dedupe only, no mail or patient-record signal). Hard patterns were checked above.
+        if (pat.name === "wa_health_label" && typeof ledgerSweepCheck === "function") {
+          try { if (ledgerSweepCheck(input)?.allowed === true) continue; } catch { /* strict */ }
+        }
         return { blocked: true, reason: pat.name };
       }
     }
```
