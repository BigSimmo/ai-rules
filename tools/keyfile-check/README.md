# Keyfile check

A weekly check for loose key files: private keys, `.env` files, credential exports and similar sitting in
Downloads, Desktop, Documents or the Recycle Bin.

- **What it does:** lists file names that look like secrets (`*.pem`, `*.key`, `*.ppk`, `*.p12`, `*.pfx`, `*.jks`,
  `*.kdbx`, `id_rsa*`, `id_ed25519*`, `id_ecdsa*`, `.env*`, `*.env`, `*credentials*.json`, `*service-account*.json`,
  `*secret*`, `*token*.txt`, `*apikey*`, `*api_key*`, `*password*.txt`). `*.sqlite` and `*.db` count only inside a
  folder named like `restore` or `drill` (a restore-drill database copy).
- **What it never does:** open or read the contents of any of your files. It only looks at names, sizes and dates.
  The one exception is the Recycle Bin's own `$I` bookkeeping file, which holds the original file name.
- **Skipped folders:** `.git`, `node_modules`, and any folder whose name contains `clinical`, `patient` or `Health WA`
  (it does not go inside them).
- **Skipped false positives:** exact benign guard/test scripts and templates (`browser-secret-guard.mjs`,
  `check-client-bundle-secrets.mjs`, `client-bundle-secret-redaction.test.ts`, `vendored-filter-prose-secrets.test.ts`,
  `cloud-secrets.map.example`, `fetch-cloud-secrets.sh`, `.env.example`) plus exact benign path suffixes
  (`certifi/cacert.pem`, `registry/data-map/secrets-and-keys.json`, `registry/automations/pc-hermes-secrets-refresh.json`,
  `vitest/.vitest-secret-token`, `fixtures/mcp-config-audit/secrets.{json,toml,yaml}`). Real `client_secret*`, `.pem`,
  `.key`, `id_rsa*`, `.env` and arbitrary `*secret*` files are never skipped.
- **Output:** one line per file (path, size, modified date, matched pattern), or `--json`. Exit code 0 if none
  found, 3 if some were found.
- **Alert:** with `--paperclip`, one task `Loose key files found: N` in Josh Agents / Agent Ops, listing paths only
  (same Paperclip settings and Hermes Local key as the leak alarm). Nothing is posted when nothing is found.
  If Paperclip can't be reached, an `ALERT-*.txt` (paths only) is written to `%USERPROFILE%\Tools\keyfile-check`
  (`--alert-dir` to change it) and the exit code is 4. File names containing clinical, patient or Health WA words
  are never listed; only their count is shown.
- **Install or update:** `powershell -NoProfile -ExecutionPolicy Bypass -File tools\keyfile-check\install.ps1`
  (scheduled task "Josh keyfile check": Mondays 13:10; no admin).
- **Check by hand:** `python -I keyfile_check.py`. Use `--root DIR` (repeatable) to look somewhere else.
- **Tests:** `python3 -I -B tools/keyfile-check/test_keyfile_check.py`
- **Remove:** `Unregister-ScheduledTask -TaskName 'Josh keyfile check' -Confirm:$false`.
