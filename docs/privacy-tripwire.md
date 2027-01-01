# Privacy tripwire

_Last updated: 2026-12-20 by Claude. Last checked: 2027-01-01 by Claude._

`node scripts/privacy-tripwire.mjs <path...>` scans files and folders (recursively, skipping `.git`, `node_modules`, any `fixtures` or `tests` folder below a path you pass (a file you name directly is always scanned), binaries and files over 2 MB) and checks each line with the shared core patient filter (`checkCoreContent` in `patient-filter.mjs`): a patient name next to a UMRN-shaped id, secrets and tokens, card, bank, tax file, Medicare and passport numbers. It prints only `path:line reason_id` for each finding, never the matched text or any part of the line, and exits 1 when something is found, 0 when clean and 2 on a usage or read error. It is read-only. A bare UMRN is not reported, and because the check is per line a name and an id on different lines are not seen together. Test: `node --test scripts/test-privacy-tripwire.mjs`.
