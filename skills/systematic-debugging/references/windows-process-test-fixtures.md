# Windows native-process test fixtures

Use when subprocess identity or Windows Job membership assertions fail before the code under test has produced a result.

- Distinguish the `Popen.pid` of a Windows virtual-environment launcher from the actual interpreter's `os.getpid()`. Record synthetic worker identities and parent/leaf relationships before attributing an identity mismatch to the implementation; use the matching base interpreter for fixtures requiring direct process identity.
- Measure membership and accounting from retained Job handles before asserting that two Python workers imply exactly two OS processes. Console-host helpers can be additional legitimate Job members. For a fixture intentionally restricted to two workers, the adjacent base `pythonw.exe` can avoid console helpers. A GUI-worker pass does not validate console-host-inclusive or deployed console behavior; retain that separate acceptance gate.
- If image-name evidence is necessary, query only the fixture's exact Job members with read-only process handles and revalidate each handle's membership in the retained Job before reading a basename. Never replace this with global process inventories or PID-based termination.
- Preserve a reviewed original and failures; make a task-owned corrected copy. Verify its exact diff. Correct worker setup, not assertions, error handling, cleanup proof, deadlines or ownership checks merely to obtain a pass.
- Independently contain every worker tree in a retained safety Job, bound its lifetime and test duration, and verify that independent accounting reaches zero. An injected accounting/diagnostic exception is not proof of a genuine Windows access-denied condition.
- Bind results to the corrected fixture, exact candidate, interpreter and logs. Check protected source/state hashes remain unchanged, and require independent review of a changed fixture before relying on it for installation acceptance.
