# Public PR content check

_Last updated: 2026-12-24 by Claude. Last checked: 2027-01-01 by Claude._

`Public PR check` is a standalone GitHub Actions workflow for pull requests to
`main`. It only warns: it never blocks a pull request. Its job/check name is `public-pr-content`. It runs on open, reopen,
update and edit without path filters. It uses read-only repository access and
no repository secrets, caches, artifacts, or PR comments. The pinned checkout
materializes only the base SHA. The checker anonymously fetches the numbered PR
head from the base repository, verifies the event head SHA (a moved ref ends
that run with a warning), and reads Git objects without checking out or running contributor
code. Both the scanner and patient policy come from the trusted base.

## Scope and limits

- Scans the net changes from the Git merge base to the PR head: proposed paths,
  all content of new files, and only the ADDED lines of edited files, so
  pre-existing content (for example loopback IPs or private host names already
  on `main`) cannot cause a warning. A rename scans its destination as a new file.
  Pure deletions and unchanged files are not scanned.
- Synthetic test fixtures are exempt from content checks: files under
  `fixtures/`, `tests/`, `test/` or `__tests__/` directories, and files whose
  name has a `test` word (for example `test_x.py`, `x.test.js`). Private-key
  headers, path-name checks and opaque-file/size checks still apply to them.
  Everything else keeps the full patient-data check.
- Flags private-key headers, common key/token formats, credential assignments
  and URL user information; non-global IP literals and common internal host
  conventions; and findings from the existing patient store/send filter. It
  does not query providers or DNS, and only the fixture paths above are exempt from content checks.
- Reports changed symlinks, submodules, common opaque file types, LFS pointers,
  embedded base64 data URLs, undecodable or binary-looking content, and size
  limits (1 MiB per file, 16 MiB in aggregate, 1,000 changed entries). Failed
  Git operations or an unavailable patient policy are reported as incomplete. Submit genuinely
  public, reviewable text instead of moving an opaque payload to another suffix.
- Prints only a result and fixed categories, never matched values, paths, line
  text, or Git errors from the scan. Diagnose in an authorized local checkout
  without pasting suspect data into a ticket or job log.

This is a heuristic backstop, not a de-identification tool or a publication
approval. It can miss patient data, credentials, and private hosts, including
unfamiliar formats and encoded content. It does not audit intermediate commits,
PR metadata, or existing history. A public push or opened PR can expose data
**before** the check runs. Never submit real secrets or patient information;
review locally before publication. If a leak is suspected, use the appropriate
incident process rather than relying on deletion in a subsequent commit.

## Verify, require, and undo

Offline with Git and Python 3.11 or newer, from the repository root:

```sh
python -IB scripts/test_public_pr_check.py
python -IB scripts/public_pr_check.py "$(git rev-parse origin/main)" "$(git rev-parse HEAD)"
```

The second command reads committed Git objects, not staged or unstaged files.
Run it only using a trusted scanner and policy. Exit `0` means no finding,
`1` means a category was found, and `2` means incomplete.

The workflow is a warning only and must not be made a required check. It always finishes green and adds a
warning to the run when the checker finds something or cannot finish. A finding of only
private host names or private IPs raises no warning, because ordinary documents trip that rule too often.
`public-content.yml` checks only the `joshsimpson.me` names, so other private hosts and IPs are not reported. It uses `pull_request`, because GitHub blocks
`pull_request_target` on public repositories by default. A pull request can therefore change this workflow file for
its own run, but the scanner and policy still come from the base commit and there are no secrets to reach.

Undo: revert the commit that introduced the behaviour through normal review.
