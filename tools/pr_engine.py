#!/usr/bin/env python3
"""Zero-dependency Python 3.10+ GitHub PR autopilot engine (Windows + Linux Cloud).

Subcommands (all support --json):
  sweep            Parallel scan across active BigSimmo/* repos.
  diagnose         Single-call PR X-ray (metadata, Option 1A gate, CI logs, threads, merge-tree).
  workspace        Create/reuse isolated worktree with BigSimmo identity & fork quarantine.
  sync-conflict    Merge origin/<base> into PR branch (never force-push) & inspect/guard markers.
  resolve-threads  Atomic reply-first, resolve-second via GraphQL + unresolved verification.
  rerun-flakes     Rerun failed GitHub Actions jobs with optional bounded wait.
  dependabot-batch Group open Dependabot PRs by failing check and error signature.
  land             Enforce Option 1A, dynamic merge method, merge/auto-merge, verify & cleanup.
  cloud-run        Invoke cloud-coder (-Size max -Mode shell / coding-runner-max) for heavy runs.
"""

from __future__ import annotations

import argparse
import errno
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time
from typing import Any, Callable, Iterable, Sequence
import urllib.error
import urllib.parse
import urllib.request

# ---------------------------------------------------------------------------
# Constants & Exit Codes
# ---------------------------------------------------------------------------

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_OWNER_GATE = 2
EXIT_CONFLICT = 3
EXIT_FORK_BLOCKED = 4

DEFAULT_REPOS: tuple[str, ...] = (
    "BigSimmo/ai-rules",
    "BigSimmo/PsychSift",
    "BigSimmo/Ward-Flow",
    "BigSimmo/caring-contacts",
    "BigSimmo/Communication",
    "BigSimmo/Medications",
    "BigSimmo/edge-platform",
    "BigSimmo/hermes-agent",
    "BigSimmo/agent-estate",
)

DEFAULT_CLOUD_ENV_PATH = Path("/opt/data/.env")
DEFAULT_CLOUD_GH_PATH = Path("/opt/data/bin/gh")
DEFAULT_GCLOUD_PROJECT = "gen-lang-client-0689052844"
DEFAULT_GCLOUD_REGION = "us-west1"
DEFAULT_CLOUD_JOB = "coding-runner-max"

FAILING_CONCLUSIONS = {
    "FAILURE",
    "TIMED_OUT",
    "STARTUP_FAILURE",
    "ACTION_REQUIRED",
    "CANCELLED",
}
FAILING_STATES = {"FAILURE", "ERROR"}
PENDING_STATUSES = {"QUEUED", "IN_PROGRESS", "WAITING", "PENDING", "REQUESTED"}
PENDING_STATES = {"PENDING", "EXPECTED"}

AGGREGATE_CHECK_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^pr\s+required$", re.IGNORECASE),
    re.compile(r"^ward\s*flow\s+required$", re.IGNORECASE),
    re.compile(r"\brequired$", re.IGNORECASE),
    re.compile(r"^all\s+checks$", re.IGNORECASE),
)

TRANSIENT_FLAKE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("network_timeout", re.compile(r"\b(ETIMEDOUT|ECONNRESET|EAI_AGAIN|ECONNREFUSED|Connection timed out|tls handshake timeout|context deadline exceeded)\b", re.IGNORECASE)),
    ("socket_hang_up", re.compile(r"socket hang up|Temporary failure in name resolution", re.IGNORECASE)),
    ("http_5xx", re.compile(r"\b(502 Bad Gateway|503 Service Unavailable|504 Gateway Timeout|HTTP 50[234])\b", re.IGNORECASE)),
    ("rate_limit", re.compile(r"\b(API rate limit exceeded|secondary rate limit|Too Many Requests|429)\b", re.IGNORECASE)),
    ("runner_lost", re.compile(r"(lost communication with the server|The runner has received a shutdown signal|runner.*shutting down)", re.IGNORECASE)),
    ("artifact_download", re.compile(r"Unable to download artifact|Error: Failed to download action", re.IGNORECASE)),
)

OWNER_GATE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?:^|/)supabase/migrations/.*\.sql$", re.IGNORECASE),
    re.compile(r"^hooks-src/", re.IGNORECASE),
    re.compile(r"^\.github/workflows/", re.IGNORECASE),
    re.compile(r"(?:^|/)hardstops\.[^/]+$", re.IGNORECASE),
    re.compile(
        r"(?:^|/)(?:ward-host-hooks|protect-ward-flow|run-ward-shell-hook|shared-guard-adapter|"
        r"mail-guard|hermes-mail-guard-adapter|memory-guard|browser-secret-guard|"
        r"agentvault-mcp|precompact-capsule|paperclip-router|patient-filter|ward-boundary|"
        r"ward-provider-read-adapter|estop)\.mjs$",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:^|/)(?:guard-gmail-send|supermemory_hook|patient_filter|emergency_stop_holds|"
        r"check-rules-approval|file_tools_write_guards)\.py$",
        re.IGNORECASE,
    ),
    re.compile(r"(?:^|/)(?:guard-tripwire|stop-all-agents|Set-YoloMode)\.ps1$", re.IGNORECASE),
    re.compile(r"(?:^|/)(?:supermemory|guards|sensitive-patterns|yolo-mode|permissions-matrix)\.json$", re.IGNORECASE),
    re.compile(r"(?:^|/)PERMISSIONS\.md$", re.IGNORECASE),
    re.compile(r"(?:^|/)(?:pre-commit|pre-push|rules-approval-signers|CODEOWNERS)$", re.IGNORECASE),
    re.compile(r"(?:^|/)(?:rules-approval|rules-approval-review-notify)\.yml$", re.IGNORECASE),
    re.compile(
        r"^(?:\.gemini/settings\.json|\.gemini/config/hooks\.json|\.codex/browser/config\.toml|"
        r"\.codex/hooks\.json|\.claude/settings\.json|\.github/codeowners)$",
        re.IGNORECASE,
    ),
)

TOKEN_REDACT_RE = re.compile(
    r"\b(?:gh[pousr]_[A-Za-z0-9_]{8,}|github_pat_[A-Za-z0-9_]{8,})\b"
)
ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
REPO_SLUG_RE = re.compile(r"[A-Za-z0-9-]+/(?!\.{1,2}$)[A-Za-z0-9_.-]+")
RUN_URL_RE = re.compile(r"/actions/runs/(\d+)(?:/jobs?/(\d+))?")
CONFLICT_MARKER_LINE_RE = re.compile(r"^(<{7}(?:\s.*)?|={7}|>{7}(?:\s.*)?)$")

DEPENDABOT_LOGINS = {"dependabot[bot]", "app/dependabot", "dependabot"}


class PrEngineError(RuntimeError):
    """Structured error raised by pr_engine operations."""

    def __init__(self, message: str, exit_code: int = EXIT_ERROR, code: str = "PR_ENGINE_ERROR", data: dict[str, Any] | None = None):
        super().__init__(message)
        self.exit_code = exit_code
        self.code = code
        self.data = data or {}


# ---------------------------------------------------------------------------
# Helpers: Redaction, Path/Repo Normalization, Option 1A
# ---------------------------------------------------------------------------


def redact_secrets(text: str, extra_secrets: Sequence[str] = ()) -> str:
    """Scrub any known tokens or GitHub token shapes from output/error strings."""
    if not text:
        return text
    cleaned = TOKEN_REDACT_RE.sub("[REDACTED]", text)
    for secret in extra_secrets:
        if secret and len(secret) >= 6:
            cleaned = cleaned.replace(secret, "[REDACTED]")
    return cleaned


def normalize_repo(repo_arg: str) -> str:
    """Normalize repo slug to 'owner/repo'."""
    value = repo_arg.strip()
    if not value:
        raise PrEngineError("Repository name cannot be empty.")
    if "/" in value:
        parts = [p.strip() for p in value.split("/")]
        if len(parts) != 2 or not all(parts):
            raise PrEngineError(f"Repository must be OWNER/REPO, got: {repo_arg!r}")
        return f"{parts[0]}/{parts[1]}"
    for known in DEFAULT_REPOS:
        if known.split("/", 1)[1].lower() == value.lower():
            return known
    return f"BigSimmo/{value}"


def split_repo(repo_arg: str) -> tuple[str, str]:
    slug = normalize_repo(repo_arg)
    owner, name = slug.split("/", 1)
    return owner, name


def parse_repos_arg(repos_arg: str) -> list[str]:
    if not repos_arg or repos_arg.strip().lower() == "all":
        return list(DEFAULT_REPOS)
    seen: set[str] = set()
    result: list[str] = []
    for raw in repos_arg.split(","):
        item = raw.strip()
        if not item:
            continue
        slug = normalize_repo(item)
        key = slug.lower()
        if key not in seen:
            seen.add(key)
            result.append(slug)
    if not result:
        raise PrEngineError("No repositories specified in --repos.")
    return result


def normalize_repo_path(path: str) -> str:
    p = path.replace("\\", "/").strip()
    while p.startswith("./"):
        p = p[2:]
    return p.lstrip("/")


def is_owner_gated_file(path: str) -> bool:
    """Option 1A: True if path modifies supabase/migrations/*.sql or Lane-2 guard files."""
    norm = normalize_repo_path(path)
    if not norm:
        return False
    return any(pattern.search(norm) for pattern in OWNER_GATE_PATTERNS)


def find_owner_gated_files(paths: Iterable[str]) -> list[str]:
    return [p for p in paths if is_owner_gated_file(p)]


def is_dependabot_author(login: str | None) -> bool:
    return (login or "").strip().lower() in DEPENDABOT_LOGINS


def is_aggregate_check_name(name: str | None) -> bool:
    val = (name or "").strip()
    return any(pat.search(val) for pat in AGGREGATE_CHECK_PATTERNS)


# ---------------------------------------------------------------------------
# Auth Auto-Discovery & GitHub Client
# ---------------------------------------------------------------------------


def read_token_from_env_file(env_path: Path = DEFAULT_CLOUD_ENV_PATH) -> str | None:
    """Read GH_TOKEN or GITHUB_TOKEN from a .env file in-memory without printing."""
    try:
        if not env_path.is_file():
            return None
        content = env_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None

    found: dict[str, str] = {}
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        if key not in ("GH_TOKEN", "GITHUB_TOKEN"):
            continue
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
            val = val[1:-1]
        elif "#" in val:
            val = val.split("#", 1)[0].strip()
        if val:
            found[key] = val
    return found.get("GH_TOKEN") or found.get("GITHUB_TOKEN")


def discover_gh_bin() -> str | None:
    found = shutil.which("gh")
    if found:
        return found
    if DEFAULT_CLOUD_GH_PATH.is_file():
        return str(DEFAULT_CLOUD_GH_PATH)
    return None


class _SafeCrossHostRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Strip Authorization when redirecting away from api.github.com (e.g. Azure job logs)."""

    def redirect_request(self, req: urllib.request.Request, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> urllib.request.Request | None:
        new_req = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new_req is None:
            return None
        orig_host = urllib.parse.urlparse(req.full_url).netloc.lower()
        dest_host = urllib.parse.urlparse(newurl).netloc.lower()
        if orig_host != dest_host:
            new_req.remove_header("Authorization")
            new_req.remove_header("X-GitHub-Api-Version")
        return new_req


@dataclass
class ExecResult:
    returncode: int
    stdout: str
    stderr: str


def default_subprocess_runner(
    cmd: Sequence[str],
    *,
    cwd: Path | str | None = None,
    env: dict[str, str] | None = None,
    timeout: int = 60,
    input_text: str | None = None,
) -> ExecResult:
    proc = subprocess.run(
        list(cmd),
        cwd=str(cwd) if cwd is not None else None,
        env=env,
        stdin=subprocess.DEVNULL if input_text is None else None,
        input=input_text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )
    return ExecResult(proc.returncode, proc.stdout or "", proc.stderr or "")


def _default_http_request(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
    timeout: int = 30,
) -> tuple[int, bytes, dict[str, str]]:
    opener = urllib.request.build_opener(_SafeCrossHostRedirectHandler())
    req = urllib.request.Request(url, data=body, method=method)
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with opener.open(req, timeout=timeout) as resp:
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
            return resp.status, resp.read(), resp_headers
    except urllib.error.HTTPError as exc:
        err_body = exc.read() if exc.fp else b""
        resp_headers = {k.lower(): v for k, v in (exc.headers.items() if exc.headers else [])}
        return exc.code, err_body, resp_headers


class GitHubClient:
    """Dual-backend GitHub API client: prefers gh CLI, falls back to direct HTTPS."""

    def __init__(
        self,
        *,
        gh_bin: str | None = None,
        token: str | None = None,
        env_file: Path = DEFAULT_CLOUD_ENV_PATH,
        runner: Callable[..., ExecResult] = default_subprocess_runner,
        http_requester: Callable[..., tuple[int, bytes, dict[str, str]]] = _default_http_request,
        prefer_gh: bool = True,
        env: dict[str, str] | None = None,
    ) -> None:
        self.runner = runner
        self.http_requester = http_requester
        self._env = dict(os.environ if env is None else env)
        self._env_file = env_file
        self._gh_bin = gh_bin if gh_bin is not None else (discover_gh_bin() if prefer_gh else None)
        self._token = token or self._env.get("GH_TOKEN") or self._env.get("GITHUB_TOKEN")
        self._env_file_checked = False
        self._mode: str | None = None
        self._mode_lock = threading.Lock()
        self._user_cache: dict[str, Any] | None = None

    def _secrets(self) -> list[str]:
        secrets: list[str] = []
        if self._token:
            secrets.append(self._token)
        for k in ("GH_TOKEN", "GITHUB_TOKEN"):
            val = self._env.get(k)
            if val:
                secrets.append(val)
        return secrets

    def redact(self, text: str) -> str:
        return redact_secrets(text, self._secrets())

    def _ensure_token_from_env_file(self) -> str | None:
        if not self._token and not self._env_file_checked:
            self._env_file_checked = True
            if self._env_file and (os.name != "nt" or self._env_file.is_file()):
                self._token = read_token_from_env_file(self._env_file)
        return self._token

    def resolve_mode(self, *, for_pr: tuple[str, int] | None = None) -> str:
        with self._mode_lock:
            if self._mode is not None and (for_pr is None or not self._gh_bin):
                return self._mode

            gh_available = bool(self._gh_bin)
            if self._gh_bin:
                if for_pr is None and (self._env.get("GH_TOKEN") or self._env.get("GITHUB_TOKEN")):
                    self._mode = "gh"
                    return self._mode
                try:
                    if for_pr is not None:
                        slug, number = for_pr
                        if not REPO_SLUG_RE.fullmatch(slug) or number < 1:
                            raise PrEngineError("A valid OWNER/REPO and positive PR number are required.")
                        res = self._run_gh(["api", "-X", "GET", f"/repos/{slug}/pulls/{number}", "--jq", ".number"])
                        gh_ready = res.returncode == 0 and res.stdout.strip() == str(number)
                        # Native gh's no-session result can use the existing HTTPS configuration.
                        gh_available = not (
                            res.returncode == 4
                            and " ".join(res.stderr.split()).startswith("To get started with GitHub CLI, please run: gh auth login")
                        )
                    else:
                        res = self._run_gh(["auth", "status"], timeout=15)
                        combined = (res.stdout + "\n" + res.stderr).lower()
                        gh_ready = res.returncode == 0 or (
                            "active account: true" in combined
                            and "not logged in" not in combined
                            and not self._ensure_token_from_env_file()
                        )
                    if gh_ready:
                        self._mode = "gh"
                        return self._mode
                except subprocess.TimeoutExpired:
                    if for_pr is None and not self._ensure_token_from_env_file():
                        self._mode = "gh"
                        return self._mode
                except OSError as exc:
                    gh_available = not isinstance(exc, FileNotFoundError) and exc.errno != errno.ENOEXEC

            if for_pr is not None and gh_available:
                slug, number = for_pr
                raise PrEngineError(f"GitHub CLI could not verify read access to {slug} PR #{number}.")

            if self._ensure_token_from_env_file():
                self._mode = "https"
                return self._mode

            if self._gh_bin:
                raise PrEngineError(
                    "GitHub authentication unavailable: `gh auth status` failed and no GH_TOKEN/GITHUB_TOKEN found."
                )
            raise PrEngineError(
                "GitHub authentication unavailable: `gh` CLI not found and no GH_TOKEN/GITHUB_TOKEN found."
            )

    @property
    def mode(self) -> str:
        return self.resolve_mode()

    def git_auth_env(self) -> dict[str, str]:
        """Environment dict for git subprocesses with non-interactive auth (never in argv)."""
        env = dict(self._env)
        env["GIT_TERMINAL_PROMPT"] = "0"
        env["GIT_OPTIONAL_LOCKS"] = "0"
        token = self._token or self._ensure_token_from_env_file()
        if token and not env.get("GH_TOKEN"):
            env["GH_TOKEN"] = token
        if token and self.mode == "https":
            # Pass basic auth via GIT_CONFIG_* env vars so token never hits argv or disk.
            import base64

            basic = base64.b64encode(f"x-access-token:{token}".encode("utf-8")).decode("ascii")
            count = int(env.get("GIT_CONFIG_COUNT", "0") or "0")
            env["GIT_CONFIG_COUNT"] = str(count + 1)
            env[f"GIT_CONFIG_KEY_{count}"] = "http.https://github.com/.extraheader"
            env[f"GIT_CONFIG_VALUE_{count}"] = f"Authorization: Basic {basic}"
        return env

    def _run_gh(self, args: Sequence[str], *, input_text: str | None = None, timeout: int = 45) -> ExecResult:
        if not self._gh_bin:
            raise PrEngineError("gh CLI binary not available.")
        res = self.runner([self._gh_bin, *args], env=self._env, timeout=timeout, input_text=input_text)
        return res

    def rest(
        self,
        method: str,
        path: str,
        *,
        payload: dict[str, Any] | None = None,
        accept: str = "application/vnd.github+json",
        raw_text: bool = False,
        timeout: int = 45,
    ) -> Any:
        clean_path = path if path.startswith("/") else f"/{path}"
        if self.mode == "gh":
            cmd = ["api", "-X", method.upper(), clean_path, "-H", f"Accept: {accept}"]
            stdin_data = None
            if payload is not None:
                cmd.extend(["--input", "-"])
                stdin_data = json.dumps(payload)
            res = self._run_gh(cmd, input_text=stdin_data, timeout=timeout)
            if res.returncode != 0:
                msg = self.redact((res.stderr or res.stdout or "").strip())
                raise PrEngineError(f"GitHub REST {method.upper()} {clean_path} failed: {msg}")
            if raw_text:
                return self.redact(res.stdout)
            text = res.stdout.strip()
            return json.loads(text) if text else {}

        token = self._ensure_token_from_env_file()
        if not token:
            raise PrEngineError("No token available for HTTPS REST request.")
        url = f"https://api.github.com{clean_path}"
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": accept,
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "pr-engine/1.0",
        }
        body: bytes | None = None
        if payload is not None:
            body = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        status, raw_bytes, _ = self.http_requester(url, method=method.upper(), headers=headers, body=body, timeout=timeout)
        decoded = raw_bytes.decode("utf-8", errors="replace")
        if status >= 400:
            raise PrEngineError(f"GitHub REST {method.upper()} {clean_path} HTTP {status}: {self.redact(decoded[:500])}")
        if raw_text:
            return self.redact(decoded)
        stripped = decoded.strip()
        return json.loads(stripped) if stripped else {}

    def graphql(self, query: str, variables: dict[str, Any] | None = None, *, timeout: int = 45) -> dict[str, Any]:
        vars_dict = {k: v for k, v in (variables or {}).items() if v is not None}
        if self.mode == "gh":
            if query in (DIAGNOSE_PR_QUERY, PR_FILES_PAGE_QUERY, PR_THREADS_PAGE_QUERY):
                # The guarded CLI inspects inline queries. These fixed reads contain no string literals.
                command = ["api", "graphql", "-f", "query=" + " ".join(query.split())]
                for key, value in vars_dict.items():
                    if key == "number" and type(value) is int:
                        command.extend(["-F", f"{key}={value}"])
                    elif key in ("owner", "name", "cursor") and isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_./+=-]+", value):
                        command.extend(["-f", f"{key}={value}"])
                    else:
                        raise PrEngineError("Unexpected variable for the PR read query.")
                res = self._run_gh(command, timeout=timeout)
            else:
                payload_obj = {"query": query, "variables": vars_dict}
                res = self._run_gh(["api", "graphql", "--input", "-"], input_text=json.dumps(payload_obj), timeout=timeout)
            if res.returncode != 0:
                msg = self.redact((res.stderr or res.stdout or "").strip())
                raise PrEngineError(f"GitHub GraphQL failed: {msg}")
            data = json.loads(res.stdout)
        else:
            token = self._ensure_token_from_env_file()
            if not token:
                raise PrEngineError("No token available for HTTPS GraphQL request.")
            headers = {
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "Content-Type": "application/json",
                "User-Agent": "pr-engine/1.0",
            }
            body = json.dumps({"query": query, "variables": vars_dict}).encode("utf-8")
            status, raw_bytes, _ = self.http_requester(
                "https://api.github.com/graphql",
                method="POST",
                headers=headers,
                body=body,
                timeout=timeout,
            )
            decoded = raw_bytes.decode("utf-8", errors="replace")
            if status >= 400:
                raise PrEngineError(f"GitHub GraphQL HTTP {status}: {self.redact(decoded[:500])}")
            data = json.loads(decoded)

        if data.get("errors"):
            err_msgs = "; ".join(str(e.get("message") or e) for e in data["errors"])
            raise PrEngineError(f"GitHub GraphQL error: {self.redact(err_msgs)}")
        return data

    def get_user_identity(self) -> dict[str, Any]:
        if self._user_cache is not None:
            return dict(self._user_cache)
        user = self.rest("GET", "/user")
        login = str(user.get("login") or "BigSimmo")
        uid = user.get("id")
        name = str(user.get("name") or login)
        email = user.get("email")
        if not email:
            email = f"{uid}+{login}@users.noreply.github.com" if uid is not None else f"{login}@users.noreply.github.com"
        self._user_cache = {"login": login, "id": uid, "name": name, "email": str(email)}
        return dict(self._user_cache)

    def failed_job_log(self, owner: str, repo: str, run_id: int, job_id: int) -> str:
        slug = f"{owner}/{repo}"
        if not REPO_SLUG_RE.fullmatch(slug) or type(run_id) is not int or type(job_id) is not int:
            raise PrEngineError("Invalid GitHub repository or job identifier.")
        if self.mode == "gh":
            # The CLI's job reader handles logs that the raw API refuses to print.
            args = ["run", "view", str(run_id), "-R", slug, "--job", str(job_id), "--log-failed"]
            try:
                res = self._run_gh(args)
            except (OSError, subprocess.TimeoutExpired):
                raise PrEngineError(f"gh run view could not read job {job_id}.") from None
            if res.returncode != 0:
                message = clean_log_tail(self.redact(strip_log_controls(res.stderr or res.stdout)))
                raise PrEngineError(f"gh run view could not read job {job_id}: {message}")
            return self.redact(strip_log_controls(res.stdout))
        log = self.rest("GET", f"/repos/{slug}/actions/jobs/{job_id}/logs", raw_text=True, timeout=30)
        return self.redact(strip_log_controls(log))

    def rerun_failed_jobs(self, owner: str, repo: str, run_id: int) -> dict[str, Any]:
        if self.mode == "gh":
            res = self._run_gh(["run", "rerun", str(run_id), "-R", f"{owner}/{repo}", "--failed"], timeout=45)
            if res.returncode != 0:
                raise PrEngineError(f"gh run rerun {run_id} failed: {self.redact((res.stderr or res.stdout).strip())}")
            return {"run_id": run_id, "method": "gh", "status": "requested"}
        self.rest("POST", f"/repos/{owner}/{repo}/actions/runs/{run_id}/rerun-failed-jobs")
        return {"run_id": run_id, "method": "https", "status": "requested"}

    def merge_pr(
        self,
        owner: str,
        repo: str,
        pr_number: int,
        *,
        method: str,
        pr_node_id: str | None = None,
        head_sha: str | None = None,
        auto: bool = False,
    ) -> dict[str, Any]:
        if method not in ("merge", "squash", "rebase"):
            raise PrEngineError(f"Unsupported merge method: {method!r}")

        if self.mode == "gh":
            cmd = ["pr", "merge", str(pr_number), "-R", f"{owner}/{repo}", f"--{method}"]
            if head_sha:
                cmd.extend(["--match-head-commit", head_sha])
            if auto:
                cmd.append("--auto")
            res = self._run_gh(cmd, timeout=60)
            if res.returncode != 0:
                raise PrEngineError(f"gh pr merge failed: {self.redact((res.stderr or res.stdout).strip())}")
            return {"merged": not auto, "auto_merge_armed": auto, "merge_method": method, "backend": "gh"}

        if auto:
            if not pr_node_id:
                raise PrEngineError("pr_node_id is required to arm auto-merge via GraphQL.")
            gql_method = {"merge": "MERGE", "squash": "SQUASH", "rebase": "REBASE"}[method]
            mutation = """
            mutation($pullRequestId: ID!, $mergeMethod: PullRequestMergeMethod!, $expectedHeadOid: GitObjectID) {
              enablePullRequestAutoMerge(input: {
                pullRequestId: $pullRequestId,
                mergeMethod: $mergeMethod,
                expectedHeadOid: $expectedHeadOid
              }) {
                pullRequest {
                  number
                  autoMergeRequest {
                    enabledAt
                    mergeMethod
                  }
                }
              }
            }
            """
            resp = self.graphql(
                mutation,
                {
                    "pullRequestId": pr_node_id,
                    "mergeMethod": gql_method,
                    "expectedHeadOid": head_sha,
                },
            )
            pr_info = (resp.get("data") or {}).get("enablePullRequestAutoMerge", {}).get("pullRequest") or {}
            return {
                "merged": False,
                "auto_merge_armed": bool(pr_info.get("autoMergeRequest")),
                "merge_method": method,
                "backend": "https",
            }

        payload: dict[str, Any] = {"merge_method": method}
        if head_sha:
            payload["sha"] = head_sha
        resp = self.rest("PUT", f"/repos/{owner}/{repo}/pulls/{pr_number}/merge", payload=payload)
        return {
            "merged": bool(resp.get("merged", True)),
            "auto_merge_armed": False,
            "merge_method": method,
            "sha": resp.get("sha"),
            "backend": "https",
        }


# ---------------------------------------------------------------------------
# GraphQL Queries & Mutations
# ---------------------------------------------------------------------------

SWEEP_REPO_QUERY = """
query($owner: String!, $name: String!) {
  repository(owner: $owner, name: $name) {
    nameWithOwner
    mergeCommitAllowed
    squashMergeAllowed
    rebaseMergeAllowed
    autoMergeAllowed
    deleteBranchOnMerge
    defaultBranchRef { name }
    pullRequests(states: OPEN, first: 50, orderBy: {field: UPDATED_AT, direction: DESC}) {
      totalCount
      nodes {
        id
        number
        title
        url
        isDraft
        isCrossRepository
        mergeable
        mergeStateStatus
        headRefName
        headRefOid
        baseRefName
        author { login }
        autoMergeRequest { enabledAt mergeMethod }
        files(first: 100) {
          totalCount
          nodes { path }
        }
        reviewThreads(first: 100) {
          totalCount
          nodes { isResolved }
        }
        commits(last: 1) {
          nodes {
            commit {
              statusCheckRollup {
                state
                contexts(first: 100) {
                  nodes {
                    __typename
                    ... on CheckRun {
                      name
                      status
                      conclusion
                      detailsUrl
                    }
                    ... on StatusContext {
                      context
                      state
                      targetUrl
                    }
                  }
                }
              }
            }
          }
        }
      }
    }
  }
}
"""

DIAGNOSE_PR_QUERY = """
query($owner: String!, $name: String!, $number: Int!) {
  repository(owner: $owner, name: $name) {
    nameWithOwner
    mergeCommitAllowed
    squashMergeAllowed
    rebaseMergeAllowed
    autoMergeAllowed
    deleteBranchOnMerge
    pullRequest(number: $number) {
      id
      number
      title
      url
      state
      isDraft
      isCrossRepository
      mergeable
      mergeStateStatus
      headRefName
      headRefOid
      baseRefName
      headRepository { nameWithOwner }
      headRepositoryOwner { login }
      author { login }
      autoMergeRequest {
        enabledAt
        mergeMethod
        enabledBy { login }
      }
      files(first: 100) {
        totalCount
        pageInfo { hasNextPage endCursor }
        nodes { path additions deletions changeType }
      }
      reviewThreads(first: 100) {
        totalCount
        pageInfo { hasNextPage endCursor }
        nodes {
          id
          isResolved
          isOutdated
          path
          line
          startLine
          comments(first: 50) {
            nodes {
              id
              author { login }
              body
              createdAt
              url
            }
          }
        }
      }
      commits(last: 1) {
        nodes {
          commit {
            statusCheckRollup {
              state
              contexts(first: 100) {
                nodes {
                  __typename
                  ... on CheckRun {
                    name
                    status
                    conclusion
                    detailsUrl
                    startedAt
                    completedAt
                  }
                  ... on StatusContext {
                    context
                    state
                    targetUrl
                    createdAt
                  }
                }
              }
            }
          }
        }
      }
    }
  }
}
"""

PR_FILES_PAGE_QUERY = """
query($owner: String!, $name: String!, $number: Int!, $cursor: String) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      files(first: 100, after: $cursor) {
        pageInfo { hasNextPage endCursor }
        nodes { path additions deletions changeType }
      }
    }
  }
}
"""

PR_THREADS_PAGE_QUERY = """
query($owner: String!, $name: String!, $number: Int!, $cursor: String) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      reviewThreads(first: 100, after: $cursor) {
        pageInfo { hasNextPage endCursor }
        nodes {
          id
          isResolved
          isOutdated
          path
          line
          startLine
          comments(first: 50) {
            nodes {
              id
              author { login }
              body
              createdAt
              url
            }
          }
        }
      }
    }
  }
}
"""

REPLY_THREAD_MUTATION = """
mutation($threadId: ID!, $body: String!) {
  addPullRequestReviewThreadReply(input: {pullRequestReviewThreadId: $threadId, body: $body}) {
    comment {
      id
      url
      body
    }
  }
}
"""

RESOLVE_THREAD_MUTATION = """
mutation($threadId: ID!) {
  resolveReviewThread(input: {threadId: $threadId}) {
    thread {
      id
      isResolved
    }
  }
}
"""


# ---------------------------------------------------------------------------
# Repo Settings, Check Parsing, Log Tail Extraction & Flake Classification
# ---------------------------------------------------------------------------


def allowed_merge_methods_from_repo(repo_data: dict[str, Any]) -> list[str]:
    methods: list[str] = []
    if repo_data.get("squashMergeAllowed"):
        methods.append("squash")
    if repo_data.get("mergeCommitAllowed"):
        methods.append("merge")
    if repo_data.get("rebaseMergeAllowed"):
        methods.append("rebase")
    return methods


def select_merge_method(repo_data: dict[str, Any], preferred: str | None = None) -> str:
    allowed = allowed_merge_methods_from_repo(repo_data)
    if not allowed:
        raise PrEngineError("Repository allows no merge methods (merge/squash/rebase all disabled).")
    if preferred and preferred.lower() in allowed:
        return preferred.lower()
    for candidate in ("squash", "merge", "rebase"):
        if candidate in allowed:
            return candidate
    return allowed[0]


def parse_rollup_contexts(pr_node: dict[str, Any]) -> dict[str, Any]:
    """Extract failing, pending, and passing checks from statusCheckRollup."""
    commits = ((pr_node.get("commits") or {}).get("nodes")) or []
    rollup = ((commits[0].get("commit") or {}).get("statusCheckRollup")) if commits else None
    overall_state = str((rollup or {}).get("state") or "").upper()
    contexts = (((rollup or {}).get("contexts")) or {}).get("nodes") or []

    failing: list[dict[str, Any]] = []
    pending: list[dict[str, Any]] = []
    passing: list[dict[str, Any]] = []

    for ctx in contexts:
        if not isinstance(ctx, dict):
            continue
        typename = ctx.get("__typename")
        if typename == "StatusContext" or "context" in ctx:
            name = str(ctx.get("context") or "status")
            state = str(ctx.get("state") or "").upper()
            url = ctx.get("targetUrl") or ""
            item = {"name": name, "status": state, "conclusion": state, "url": url, "kind": "StatusContext"}
            if state in FAILING_STATES:
                failing.append(item)
            elif state in PENDING_STATES:
                pending.append(item)
            else:
                passing.append(item)
        else:
            name = str(ctx.get("name") or "check")
            status = str(ctx.get("status") or "").upper()
            conclusion = str(ctx.get("conclusion") or "").upper()
            url = ctx.get("detailsUrl") or ""
            item = {"name": name, "status": status, "conclusion": conclusion, "url": url, "kind": "CheckRun"}
            if conclusion in FAILING_CONCLUSIONS:
                failing.append(item)
            elif status in PENDING_STATUSES or (not conclusion and status != "COMPLETED"):
                pending.append(item)
            else:
                passing.append(item)

    if not failing and not pending and overall_state in FAILING_STATES:
        failing.append({"name": "statusCheckRollup", "status": overall_state, "conclusion": overall_state, "url": "", "kind": "Rollup"})

    return {
        "overall_state": overall_state,
        "failing": failing,
        "pending": pending,
        "passing": passing,
    }


def extract_run_id_from_url(url: str | None) -> int | None:
    if not url:
        return None
    m = RUN_URL_RE.search(url)
    return int(m.group(1)) if m else None


def strip_log_controls(text: str) -> str:
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]", "", ANSI_ESCAPE_RE.sub("", text))


def clean_log_tail(raw_log: str, *, max_lines: int = 80, max_chars: int = 4000) -> str:
    """Strip ANSI codes/timestamps and extract concise failure tail."""
    if not raw_log:
        return ""
    stripped = strip_log_controls(raw_log)
    lines = [ln.rstrip() for ln in stripped.splitlines()]
    # The CLI may prefix the same ISO timestamp with tab-separated job and step names.
    ts_re = re.compile(r"^(?:[^\t]+\t[^\t]+\t)?\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z\s?")
    norm_lines = [ts_re.sub("", ln) for ln in lines if ln.strip()]
    if not norm_lines:
        return ""

    error_re = re.compile(r"(error|fail|failed|exception|traceback|assert|fatal|timed out|conflict|exit code [1-9])", re.IGNORECASE)
    selected_idx: list[int] = []
    for idx, ln in enumerate(norm_lines):
        if error_re.search(ln):
            start = max(0, idx - 3)
            end = min(len(norm_lines), idx + 6)
            selected_idx.extend(range(start, end))

    if selected_idx:
        # Combine error windows + final tail lines, preserving order & uniqueness.
        tail_start = max(0, len(norm_lines) - 25)
        keep = sorted(set(selected_idx) | set(range(tail_start, len(norm_lines))))
        out_lines = [norm_lines[i] for i in keep[-max_lines:]]
    else:
        out_lines = norm_lines[-max_lines:]

    text = "\n".join(out_lines)
    if len(text) > max_chars:
        text = text[-max_chars:]
    return text


def classify_flake(log_text: str, job_name: str = "", failed_steps: Sequence[str] = ()) -> dict[str, Any]:
    haystack = "\n".join([job_name, *failed_steps, log_text or ""])
    matched = [label for label, pattern in TRANSIENT_FLAKE_PATTERNS if pattern.search(haystack)]
    return {"is_flake": bool(matched), "matched_patterns": matched}


def normalize_error_signature(log_text: str, check_names: Sequence[str]) -> str:
    """Compute a normalized signature so Dependabot PRs failing identically group together."""
    lines = [ln.strip() for ln in (log_text or "").splitlines() if ln.strip()]
    key_re = re.compile(
        r"(npm ERR!|ERESOLVE|ERR_PNPM|ModuleNotFoundError|ImportError|SyntaxError|TypeError|AssertionError|FAIL\b|Error:|ERROR:|fatal:)",
        re.IGNORECASE,
    )
    sig_lines = [ln for ln in lines if key_re.search(ln)][:3]
    if not sig_lines:
        sig_lines = lines[-2:]
    joined = " | ".join(sig_lines) if sig_lines else "unknown-failure"
    # Scrub volatile SHAs, PR numbers, semvers, and timestamps so batch errors align.
    joined = re.sub(r"\b[0-9a-f]{7,40}\b", "<sha>", joined, flags=re.IGNORECASE)
    joined = re.sub(r"\b\d+\.\d+\.\d+(?:-[A-Za-z0-9.]+)?\b", "<ver>", joined)
    joined = re.sub(r"\bpr-\d+\b", "pr-<n>", joined, flags=re.IGNORECASE)
    checks_part = ",".join(sorted(set(check_names))) or "ci"
    return f"{checks_part} :: {joined[:220]}"


# ---------------------------------------------------------------------------
# Local Repo / Mirror / Worktree Helpers
# ---------------------------------------------------------------------------


def default_repos_root() -> Path:
    env_override = os.environ.get("PR_ENGINE_REPOS_ROOT")
    if env_override:
        return Path(env_override)
    return Path(r"D:\Repos") if os.name == "nt" else Path("/opt/data/repos")


def default_worktree_root() -> Path:
    env_override = os.environ.get("PR_ENGINE_WORKTREE_ROOT")
    if env_override:
        return Path(env_override)
    return Path(r"D:\Worktrees") if os.name == "nt" else Path("/opt/data/pr-worktrees")


def default_mirror_root() -> Path:
    env_override = os.environ.get("PR_ENGINE_MIRROR_ROOT")
    if env_override:
        return Path(env_override)
    return Path(r"D:\Worktrees\_pr-mirrors") if os.name == "nt" else Path("/opt/data/pr-mirrors")


def pr_worktree_path(repo_name: str, pr_number: int, worktree_root: Path | None = None) -> Path:
    root = worktree_root or default_worktree_root()
    return root / f"pr-{repo_name}-{pr_number}"


def bare_mirror_path(repo_name: str, mirror_root: Path | None = None) -> Path:
    root = mirror_root or default_mirror_root()
    return root / f"{repo_name}.git"


def _git_remote_matches_repo(
    repo_dir: Path,
    owner: str,
    repo_name: str,
    runner: Callable[..., ExecResult],
) -> bool:
    if not repo_dir.exists():
        return False
    res = runner(["git", "-C", str(repo_dir), "remote", "get-url", "origin"], timeout=10)
    if res.returncode != 0:
        return False
    url = res.stdout.strip().replace("\\", "/").lower().rstrip("/")
    if url.endswith(".git"):
        url = url[:-4]
    target = f"{owner}/{repo_name}".lower()
    return url.endswith(f"/{target}") or url.endswith(f":{target}")


def find_existing_source_repo(
    owner: str,
    repo_name: str,
    *,
    repos_root: Path | None = None,
    mirror_root: Path | None = None,
    runner: Callable[..., ExecResult] = default_subprocess_runner,
) -> Path | None:
    """Find existing local clone or bare mirror without cloning anything."""
    r_root = repos_root or default_repos_root()
    m_root = mirror_root or default_mirror_root()

    candidates: list[Path] = []
    if r_root.is_dir():
        direct = r_root / repo_name
        if direct.exists():
            candidates.append(direct)
        for child in r_root.iterdir():
            if child.is_dir() and child.name.lower() == repo_name.lower() and child not in candidates:
                candidates.append(child)
        if repo_name.lower() == "psychsift" and (r_root / "Database").is_dir():
            candidates.append(r_root / "Database")

    mirror = bare_mirror_path(repo_name, m_root)
    if mirror.exists():
        candidates.append(mirror)

    for cand in candidates:
        if _git_remote_matches_repo(cand, owner, repo_name, runner):
            return cand
    return None


def ensure_source_repo(
    owner: str,
    repo_name: str,
    *,
    client: GitHubClient,
    repos_root: Path | None = None,
    mirror_root: Path | None = None,
    runner: Callable[..., ExecResult] = default_subprocess_runner,
) -> tuple[Path, bool]:
    """Return (repo_path, is_mirror), cloning a bare blobless mirror if missing."""
    existing = find_existing_source_repo(
        owner,
        repo_name,
        repos_root=repos_root,
        mirror_root=mirror_root,
        runner=runner,
    )
    if existing is not None:
        is_mirror = existing.name.endswith(".git")
        if is_mirror:
            runner(
                ["git", "-C", str(existing), "config", "remote.origin.fetch", "+refs/heads/*:refs/remotes/origin/*"],
                env=client.git_auth_env(),
                timeout=15,
            )
        return existing, is_mirror

    mirror = bare_mirror_path(repo_name, mirror_root)
    mirror.parent.mkdir(parents=True, exist_ok=True)
    remote_url = f"https://github.com/{owner}/{repo_name}.git"
    res = runner(
        ["git", "clone", "--bare", "--filter=blob:none", remote_url, str(mirror)],
        env=client.git_auth_env(),
        timeout=180,
    )
    if res.returncode != 0:
        raise PrEngineError(
            f"Failed to clone bare mirror for {owner}/{repo_name}: {client.redact((res.stderr or res.stdout).strip())}"
        )
    runner(
        ["git", "-C", str(mirror), "config", "remote.origin.fetch", "+refs/heads/*:refs/remotes/origin/*"],
        env=client.git_auth_env(),
        timeout=15,
    )
    return mirror, True


def run_dry_merge_tree(
    repo_dir: Path,
    base_ref: str,
    pr_number: int,
    *,
    base_oid: str | None = None,
    head_oid: str | None = None,
    client: GitHubClient | None = None,
    runner: Callable[..., ExecResult] = default_subprocess_runner,
) -> dict[str, Any]:
    """Run read-only `git merge-tree --write-tree` to detect conflicts without touching worktrees."""
    env = client.git_auth_env() if client else {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0"}

    # Try fetching base & PR head into FETCH_HEAD-compatible refs if needed without checking out.
    if base_oid and head_oid:
        have_base = runner(["git", "-C", str(repo_dir), "cat-file", "-e", f"{base_oid}^{{commit}}"], env=env, timeout=10).returncode == 0
        have_head = runner(["git", "-C", str(repo_dir), "cat-file", "-e", f"{head_oid}^{{commit}}"], env=env, timeout=10).returncode == 0
    else:
        have_base = False
        have_head = False

    left_ref = base_oid if have_base else ""
    right_ref = head_oid if have_head else ""

    if not (left_ref and right_ref):
        fetch_base = runner(
            ["git", "-C", str(repo_dir), "fetch", "--no-tags", "origin", base_ref],
            env=env,
            timeout=45,
        )
        if fetch_base.returncode == 0:
            rev = runner(["git", "-C", str(repo_dir), "rev-parse", "FETCH_HEAD"], env=env, timeout=10)
            if rev.returncode == 0:
                left_ref = rev.stdout.strip()
        if not left_ref:
            for cand in (f"origin/{base_ref}", base_ref):
                rev = runner(["git", "-C", str(repo_dir), "rev-parse", "--verify", f"{cand}^{{commit}}"], env=env, timeout=10)
                if rev.returncode == 0:
                    left_ref = rev.stdout.strip()
                    break

        fetch_head = runner(
            ["git", "-C", str(repo_dir), "fetch", "--no-tags", "origin", f"pull/{pr_number}/head"],
            env=env,
            timeout=45,
        )
        if fetch_head.returncode == 0:
            rev = runner(["git", "-C", str(repo_dir), "rev-parse", "FETCH_HEAD"], env=env, timeout=10)
            if rev.returncode == 0:
                right_ref = rev.stdout.strip()
        if not right_ref and head_oid:
            rev = runner(["git", "-C", str(repo_dir), "cat-file", "-e", f"{head_oid}^{{commit}}"], env=env, timeout=10)
            if rev.returncode == 0:
                right_ref = head_oid

    if not (left_ref and right_ref):
        return {"checked": False, "reason": "base_or_head_commit_unavailable"}

    mt = runner(
        ["git", "-C", str(repo_dir), "merge-tree", "--write-tree", left_ref, right_ref],
        env=env,
        timeout=30,
    )
    if mt.returncode == 0:
        tree_oid = mt.stdout.splitlines()[0].strip() if mt.stdout.strip() else ""
        return {"checked": True, "has_conflicts": False, "tree_oid": tree_oid, "conflicting_files": []}
    if mt.returncode == 1:
        conflicts: list[str] = []
        for ln in mt.stdout.splitlines():
            m = re.match(r"^CONFLICT\s*\([^)]+\):\s*Merge conflict in\s+(.+)$", ln.strip())
            if m:
                conflicts.append(m.group(1).strip())
            elif ln.startswith("CONFLICT "):
                conflicts.append(ln.strip())
        return {
            "checked": True,
            "has_conflicts": True,
            "conflicting_files": sorted(set(conflicts)),
            "raw_output": mt.stdout[:2000],
        }
    return {
        "checked": False,
        "reason": f"git merge-tree failed (exit {mt.returncode}): {(mt.stderr or mt.stdout).strip()[:300]}",
    }


def extract_conflict_hunks(workdir: Path, rel_paths: Sequence[str]) -> dict[str, list[dict[str, Any]]]:
    """Read exact <<<<<<< ... ======= ... >>>>>>> conflict hunks from conflicting files."""
    result: dict[str, list[dict[str, Any]]] = {}
    for rel in rel_paths:
        fpath = workdir / rel
        if not fpath.is_file():
            continue
        text = fpath.read_text(encoding="utf-8", errors="replace")
        lines = text.splitlines()
        hunks: list[dict[str, Any]] = []
        i = 0
        while i < len(lines):
            if lines[i].startswith("<<<<<<<"):
                start_line = i + 1
                mid_line = None
                end_line = None
                j = i + 1
                while j < len(lines):
                    if lines[j].startswith("=======") and mid_line is None:
                        mid_line = j + 1
                    elif lines[j].startswith(">>>>>>>"):
                        end_line = j + 1
                        break
                    j += 1
                if end_line is None:
                    end_line = len(lines)
                hunks.append(
                    {
                        "start_line": start_line,
                        "mid_line": mid_line,
                        "end_line": end_line,
                        "snippet": "\n".join(lines[i : min(len(lines), end_line)]),
                    }
                )
                i = end_line
            else:
                i += 1
        result[rel] = hunks
    return result


def find_conflict_markers(workdir: Path, rel_paths: Sequence[str] | None = None) -> list[dict[str, Any]]:
    """Detect any remaining <<<<<<< / ======= / >>>>>>> markers in workdir files."""
    targets: list[Path] = []
    if rel_paths is not None:
        targets = [workdir / p for p in rel_paths]
    else:
        for root, dirs, files in os.walk(workdir):
            dirs[:] = [d for d in dirs if d != ".git"]
            for fname in files:
                targets.append(Path(root) / fname)

    hits: list[dict[str, Any]] = []
    for fpath in targets:
        if not fpath.is_file():
            continue
        try:
            content = fpath.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if "<<<<<<<" not in content:
            continue
        marker_lines: list[int] = []
        for idx, line in enumerate(content.splitlines(), start=1):
            if line.startswith("<<<<<<<"):
                marker_lines.append(idx)
        if marker_lines:
            rel = str(fpath.relative_to(workdir)).replace("\\", "/")
            hits.append({"file": rel, "lines": marker_lines})
    return hits


# ---------------------------------------------------------------------------
# Classification & PR Data Fetching
# ---------------------------------------------------------------------------


def classify_pr_record(
    *,
    is_draft: bool,
    owner_gate: bool,
    mergeable: str,
    merge_state_status: str,
    failing_checks: Sequence[Any],
    pending_checks: Sequence[Any],
    unresolved_thread_count: int,
    author_login: str,
) -> tuple[list[str], str]:
    labels: list[str] = []
    if is_draft:
        labels.append("draft")
    if owner_gate:
        labels.append("owner-gate")
    if mergeable == "CONFLICTING" or merge_state_status == "DIRTY":
        labels.append("merge-conflict")
    if failing_checks:
        labels.append("failing-ci")
    if unresolved_thread_count > 0:
        labels.append("unresolved-threads")
    if merge_state_status == "BEHIND":
        labels.append("behind-main")
    if is_dependabot_author(author_login):
        labels.append("dependabot-batch")
    if pending_checks and not failing_checks:
        labels.append("pending-ci")

    blocking = {"draft", "merge-conflict", "failing-ci", "unresolved-threads", "behind-main", "pending-ci"}
    if not any(lbl in blocking for lbl in labels):
        labels.append("ready-to-merge")

    # Priority order for single-value primary classification
    for prio in (
        "draft",
        "merge-conflict",
        "failing-ci",
        "unresolved-threads",
        "behind-main",
        "pending-ci",
        "owner-gate",
        "ready-to-merge",
    ):
        if prio in labels:
            return labels, prio
    return labels, "ready-to-merge"


def fetch_pr_xray(client: GitHubClient, owner: str, repo: str, pr_number: int) -> dict[str, Any]:
    """Fetch PR metadata, paginated files, paginated review threads, and rollup checks."""
    resp = client.graphql(DIAGNOSE_PR_QUERY, {"owner": owner, "name": repo, "number": pr_number})
    repo_node = (resp.get("data") or {}).get("repository")
    if not repo_node or not repo_node.get("pullRequest"):
        raise PrEngineError(f"Pull request {owner}/{repo}#{pr_number} not found.")
    pr_node = repo_node["pullRequest"]

    # Paginate files if needed
    files_conn = pr_node.get("files") or {}
    files = list(files_conn.get("nodes") or [])
    page_info = files_conn.get("pageInfo") or {}
    while page_info.get("hasNextPage"):
        page_resp = client.graphql(
            PR_FILES_PAGE_QUERY,
            {"owner": owner, "name": repo, "number": pr_number, "cursor": page_info.get("endCursor")},
        )
        next_conn = ((page_resp.get("data") or {}).get("repository") or {}).get("pullRequest", {}).get("files") or {}
        files.extend(next_conn.get("nodes") or [])
        page_info = next_conn.get("pageInfo") or {}

    # Paginate reviewThreads if needed
    threads_conn = pr_node.get("reviewThreads") or {}
    all_threads = list(threads_conn.get("nodes") or [])
    t_page = threads_conn.get("pageInfo") or {}
    while t_page.get("hasNextPage"):
        t_resp = client.graphql(
            PR_THREADS_PAGE_QUERY,
            {"owner": owner, "name": repo, "number": pr_number, "cursor": t_page.get("endCursor")},
        )
        next_t = ((t_resp.get("data") or {}).get("repository") or {}).get("pullRequest", {}).get("reviewThreads") or {}
        all_threads.extend(next_t.get("nodes") or [])
        t_page = next_t.get("pageInfo") or {}

    return {"repo_node": repo_node, "pr_node": pr_node, "files": files, "all_threads": all_threads}


def _collect_failed_job_logs(
    client: GitHubClient,
    owner: str,
    repo: str,
    head_sha: str,
    failing_checks: Sequence[dict[str, Any]],
    *,
    max_jobs: int = 5,
) -> dict[str, Any]:
    """Fetch workflow runs & failed job log tails, expanding aggregate checks."""
    aggregate_checks = [c["name"] for c in failing_checks if is_aggregate_check_name(c.get("name"))]
    run_ids: set[int] = set()
    for chk in failing_checks:
        rid = extract_run_id_from_url(chk.get("url"))
        if rid:
            run_ids.add(rid)

    runs_for_sha: list[dict[str, Any]] = []
    if failing_checks or head_sha:
        try:
            runs_resp = client.rest("GET", f"/repos/{owner}/{repo}/actions/runs?head_sha={head_sha}&per_page=100")
            runs_for_sha = list(runs_resp.get("workflow_runs") or [])
        except PrEngineError:
            runs_for_sha = []

    for run in runs_for_sha:
        concl = str(run.get("conclusion") or "").upper()
        if concl in FAILING_CONCLUSIONS and run.get("id"):
            run_ids.add(int(run["id"]))

    failed_jobs: list[dict[str, Any]] = []
    failed_run_summaries: list[dict[str, Any]] = []
    any_flake = False

    for run_id in sorted(run_ids):
        try:
            jobs_resp = client.rest("GET", f"/repos/{owner}/{repo}/actions/runs/{run_id}/jobs?per_page=100")
            jobs = list(jobs_resp.get("jobs") or [])
        except PrEngineError as exc:
            failed_run_summaries.append({"run_id": run_id, "error": str(exc)})
            continue

        run_meta = next((r for r in runs_for_sha if r.get("id") == run_id), {})
        failed_run_summaries.append(
            {
                "run_id": run_id,
                "name": run_meta.get("name"),
                "conclusion": run_meta.get("conclusion"),
                "html_url": run_meta.get("html_url"),
            }
        )

        for job in jobs:
            j_concl = str(job.get("conclusion") or "").upper()
            if j_concl not in FAILING_CONCLUSIONS:
                continue
            job_id = job.get("id")
            job_name = str(job.get("name") or "")
            failed_steps = [
                str(s.get("name") or "")
                for s in (job.get("steps") or [])
                if str(s.get("conclusion") or "").upper() in FAILING_CONCLUSIONS
            ]
            log_tail = ""
            if job_id and len(failed_jobs) < max_jobs:
                try:
                    raw_log = client.failed_job_log(owner, repo, run_id, job_id)
                    log_tail = clean_log_tail(raw_log)
                except PrEngineError as exc:
                    log_tail = f"<log unavailable: {exc}>"

            flake_info = classify_flake(log_tail, job_name, failed_steps)
            if flake_info["is_flake"]:
                any_flake = True

            failed_jobs.append(
                {
                    "run_id": run_id,
                    "job_id": job_id,
                    "name": job_name,
                    "conclusion": j_concl,
                    "html_url": job.get("html_url"),
                    "failed_steps": failed_steps,
                    "is_aggregate_job": is_aggregate_check_name(job_name),
                    "is_flake": flake_info["is_flake"],
                    "flake_patterns": flake_info["matched_patterns"],
                    "log_tail": log_tail,
                }
            )

    return {
        "aggregate_checks": aggregate_checks,
        "failed_runs": failed_run_summaries,
        "failed_jobs": failed_jobs,
        "likely_transient_flake": any_flake,
    }


def _format_unresolved_threads(all_threads: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    unresolved: list[dict[str, Any]] = []
    for thread in all_threads:
        if thread.get("isResolved"):
            continue
        comments_raw = ((thread.get("comments") or {}).get("nodes")) or []
        comments = [
            {
                "id": c.get("id"),
                "author": (c.get("author") or {}).get("login"),
                "body": c.get("body") or "",
                "createdAt": c.get("createdAt"),
                "url": c.get("url"),
            }
            for c in comments_raw
        ]
        author = comments[0]["author"] if comments else None
        unresolved.append(
            {
                "id": thread.get("id"),
                "path": thread.get("path"),
                "line": thread.get("line"),
                "startLine": thread.get("startLine"),
                "isOutdated": bool(thread.get("isOutdated")),
                "author": author,
                "comments": comments,
            }
        )
    return unresolved


# ---------------------------------------------------------------------------
# Subcommand Implementations
# ---------------------------------------------------------------------------


def cmd_sweep(client: GitHubClient, repos_arg: str = "all") -> dict[str, Any]:
    repos = parse_repos_arg(repos_arg)
    # Resolve auth mode once before fanning out across threads.
    _ = client.mode

    def scan_one(repo_slug: str) -> dict[str, Any]:
        owner, name = split_repo(repo_slug)
        try:
            resp = client.graphql(SWEEP_REPO_QUERY, {"owner": owner, "name": name})
            repo_node = (resp.get("data") or {}).get("repository")
            if not repo_node:
                return {"repo": repo_slug, "error": "Repository not found", "prs": []}
            allowed_methods = allowed_merge_methods_from_repo(repo_node)
            allow_auto_merge = bool(repo_node.get("autoMergeAllowed"))
            prs_out: list[dict[str, Any]] = []
            for pr in ((repo_node.get("pullRequests") or {}).get("nodes")) or []:
                file_paths = [f.get("path") for f in ((pr.get("files") or {}).get("nodes")) or [] if f.get("path")]
                gated_files = find_owner_gated_files(file_paths)
                owner_gate = bool(gated_files)
                checks = parse_rollup_contexts(pr)
                threads = ((pr.get("reviewThreads") or {}).get("nodes")) or []
                unresolved_count = sum(1 for t in threads if not t.get("isResolved"))
                author_login = str((pr.get("author") or {}).get("login") or "")
                labels, primary = classify_pr_record(
                    is_draft=bool(pr.get("isDraft")),
                    owner_gate=owner_gate,
                    mergeable=str(pr.get("mergeable") or "UNKNOWN"),
                    merge_state_status=str(pr.get("mergeStateStatus") or "UNKNOWN"),
                    failing_checks=checks["failing"],
                    pending_checks=checks["pending"],
                    unresolved_thread_count=unresolved_count,
                    author_login=author_login,
                )
                prs_out.append(
                    {
                        "number": pr.get("number"),
                        "title": pr.get("title"),
                        "url": pr.get("url"),
                        "author": author_login,
                        "is_draft": bool(pr.get("isDraft")),
                        "is_cross_repository": bool(pr.get("isCrossRepository")),
                        "head_ref": pr.get("headRefName"),
                        "head_oid": pr.get("headRefOid"),
                        "base_ref": pr.get("baseRefName"),
                        "mergeable": pr.get("mergeable"),
                        "merge_state_status": pr.get("mergeStateStatus"),
                        "auto_merge_enabled": bool(pr.get("autoMergeRequest")),
                        "unresolved_thread_count": unresolved_count,
                        "owner_gate": owner_gate,
                        "owner_gated_files": gated_files,
                        "failing_checks": [c["name"] for c in checks["failing"]],
                        "pending_checks": [c["name"] for c in checks["pending"]],
                        "labels": labels,
                        "classification": primary,
                    }
                )
            return {
                "repo": repo_node.get("nameWithOwner") or repo_slug,
                "allowed_merge_methods": allowed_methods,
                "allow_auto_merge": allow_auto_merge,
                "delete_branch_on_merge": bool(repo_node.get("deleteBranchOnMerge")),
                "default_branch": (repo_node.get("defaultBranchRef") or {}).get("name") or "main",
                "open_pr_count": len(prs_out),
                "prs": prs_out,
            }
        except Exception as exc:
            return {"repo": repo_slug, "error": client.redact(str(exc)), "prs": []}

    results_by_repo: dict[str, dict[str, Any]] = {}
    max_workers = min(8, max(1, len(repos)))
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        fut_map = {pool.submit(scan_one, r): r for r in repos}
        for fut in as_completed(fut_map):
            slug = fut_map[fut]
            results_by_repo[slug] = fut.result()

    ordered_results = [results_by_repo[r] for r in repos]
    counts_by_label: dict[str, int] = {}
    total_open = 0
    actionable = 0
    errors: list[dict[str, str]] = []
    for item in ordered_results:
        if item.get("error"):
            errors.append({"repo": item["repo"], "error": item["error"]})
        for pr in item.get("prs", []):
            total_open += 1
            for lbl in pr.get("labels", []):
                counts_by_label[lbl] = counts_by_label.get(lbl, 0) + 1
            if pr.get("classification") not in ("draft", "pending-ci"):
                actionable += 1

    return {
        "repos": ordered_results,
        "summary": {
            "total_repos": len(ordered_results),
            "total_open_prs": total_open,
            "actionable_count": actionable,
            "counts_by_label": counts_by_label,
            "errors": errors,
        },
    }


def cmd_diagnose(
    client: GitHubClient,
    repo_arg: str,
    pr_number: int,
    *,
    repos_root: Path | None = None,
    mirror_root: Path | None = None,
    runner: Callable[..., ExecResult] = default_subprocess_runner,
) -> dict[str, Any]:
    owner, repo = split_repo(repo_arg)
    xray = fetch_pr_xray(client, owner, repo, pr_number)
    repo_node = xray["repo_node"]
    pr_node = xray["pr_node"]
    files = xray["files"]
    all_threads = xray["all_threads"]

    file_paths = [str(f.get("path") or "") for f in files if f.get("path")]
    gated_files = find_owner_gated_files(file_paths)
    checks = parse_rollup_contexts(pr_node)
    unresolved_threads = _format_unresolved_threads(all_threads)
    head_oid = str(pr_node.get("headRefOid") or "")

    ci_details = (
        _collect_failed_job_logs(client, owner, repo, head_oid, checks["failing"])
        if checks["failing"]
        else {"aggregate_checks": [], "failed_runs": [], "failed_jobs": [], "likely_transient_flake": False}
    )

    local_repo = find_existing_source_repo(
        owner,
        repo,
        repos_root=repos_root,
        mirror_root=mirror_root,
        runner=runner,
    )
    if local_repo is not None:
        conflict_check = run_dry_merge_tree(
            local_repo,
            str(pr_node.get("baseRefName") or "main"),
            pr_number,
            base_oid=None,
            head_oid=head_oid,
            client=client,
            runner=runner,
        )
        conflict_check["repo_source"] = str(local_repo)
    else:
        conflict_check = {"checked": False, "reason": "no_local_repo_or_mirror"}

    labels, primary = classify_pr_record(
        is_draft=bool(pr_node.get("isDraft")),
        owner_gate=bool(gated_files),
        mergeable=str(pr_node.get("mergeable") or "UNKNOWN"),
        merge_state_status=str(pr_node.get("mergeStateStatus") or "UNKNOWN"),
        failing_checks=checks["failing"],
        pending_checks=checks["pending"],
        unresolved_thread_count=len(unresolved_threads),
        author_login=str((pr_node.get("author") or {}).get("login") or ""),
    )

    return {
        "repo": repo_node.get("nameWithOwner") or f"{owner}/{repo}",
        "number": pr_node.get("number"),
        "title": pr_node.get("title"),
        "url": pr_node.get("url"),
        "state": pr_node.get("state"),
        "isDraft": bool(pr_node.get("isDraft")),
        "headRefOid": head_oid,
        "headRefName": pr_node.get("headRefName"),
        "baseRefName": pr_node.get("baseRefName"),
        "mergeable": pr_node.get("mergeable"),
        "mergeStateStatus": pr_node.get("mergeStateStatus"),
        "autoMergeRequest": pr_node.get("autoMergeRequest"),
        "isCrossRepository": bool(pr_node.get("isCrossRepository")),
        "headRepository": (pr_node.get("headRepository") or {}).get("nameWithOwner"),
        "headRepositoryOwner": (pr_node.get("headRepositoryOwner") or {}).get("login"),
        "author": (pr_node.get("author") or {}).get("login"),
        "allowed_merge_methods": allowed_merge_methods_from_repo(repo_node),
        "allow_auto_merge": bool(repo_node.get("autoMergeAllowed")),
        "delete_branch_on_merge": bool(repo_node.get("deleteBranchOnMerge")),
        "owner_gate": bool(gated_files),
        "owner_gated_files": gated_files,
        "changed_files": files,
        "checks": checks,
        "failed_ci": ci_details,
        "unresolved_threads": unresolved_threads,
        "unresolved_thread_count": len(unresolved_threads),
        "conflict_check": conflict_check,
        "labels": labels,
        "classification": primary,
    }


def _branch_checked_out_elsewhere(
    source_repo: Path,
    branch_name: str,
    target_worktree: Path,
    runner: Callable[..., ExecResult],
) -> bool:
    res = runner(["git", "-C", str(source_repo), "worktree", "list", "--porcelain"], timeout=15)
    if res.returncode != 0:
        return False
    current_wt: Path | None = None
    for raw_ln in res.stdout.splitlines():
        ln = raw_ln.strip()
        if ln.startswith("worktree "):
            current_wt = Path(ln[len("worktree "):].strip())
        elif ln.startswith("branch refs/heads/"):
            bname = ln[len("branch refs/heads/"):].strip()
            if bname == branch_name and current_wt is not None:
                try:
                    if current_wt.resolve() != target_worktree.resolve():
                        return True
                except OSError:
                    if str(current_wt) != str(target_worktree):
                        return True
    return False


def cmd_workspace(
    client: GitHubClient,
    repo_arg: str,
    pr_number: int,
    *,
    allow_fork_read_only: bool = False,
    repos_root: Path | None = None,
    worktree_root: Path | None = None,
    mirror_root: Path | None = None,
    runner: Callable[..., ExecResult] = default_subprocess_runner,
) -> dict[str, Any]:
    owner, repo = split_repo(repo_arg)
    xray = fetch_pr_xray(client, owner, repo, pr_number)
    pr_node = xray["pr_node"]

    is_cross_repo = bool(pr_node.get("isCrossRepository"))
    head_ref = str(pr_node.get("headRefName") or "")
    base_ref = str(pr_node.get("baseRefName") or "main")
    head_repo = (pr_node.get("headRepository") or {}).get("nameWithOwner") or "unknown-fork"

    if is_cross_repo and not allow_fork_read_only:
        raise PrEngineError(
            f"FORK_QUARANTINED: PR {owner}/{repo}#{pr_number} comes from untrusted cross-repository fork ({head_repo}). "
            "Refusing checkout; pass --allow-fork-read-only for detached read-only inspection.",
            exit_code=EXIT_FORK_BLOCKED,
            code="FORK_QUARANTINED",
            data={"repo": f"{owner}/{repo}", "pr": pr_number, "head_repository": head_repo},
        )

    source_repo, is_mirror = ensure_source_repo(
        owner,
        repo,
        client=client,
        repos_root=repos_root,
        mirror_root=mirror_root,
        runner=runner,
    )
    git_env = client.git_auth_env()

    fetch_args = [
        "git",
        "-C",
        str(source_repo),
        "fetch",
        "--prune",
        "origin",
        f"+refs/heads/{base_ref}:refs/remotes/origin/{base_ref}",
    ]
    if is_cross_repo:
        fetch_args.append(f"pull/{pr_number}/head")
    else:
        fetch_args.append(f"+refs/heads/{head_ref}:refs/remotes/origin/{head_ref}")

    fetch_res = runner(fetch_args, env=git_env, timeout=120)
    if fetch_res.returncode != 0:
        raise PrEngineError(
            f"git fetch failed for {owner}/{repo}#{pr_number}: {client.redact((fetch_res.stderr or fetch_res.stdout).strip())}"
        )

    wt_path = pr_worktree_path(repo, pr_number, worktree_root)
    wt_path.parent.mkdir(parents=True, exist_ok=True)
    reused = wt_path.exists()
    detached = False

    if not reused:
        if is_cross_repo:
            rev = runner(["git", "-C", str(source_repo), "rev-parse", "FETCH_HEAD"], env=git_env, timeout=10)
            target_sha = rev.stdout.strip()
            wt_res = runner(
                ["git", "-C", str(source_repo), "worktree", "add", "--detach", str(wt_path), target_sha],
                env=git_env,
                timeout=60,
            )
            detached = True
        else:
            occupied = _branch_checked_out_elsewhere(source_repo, head_ref, wt_path, runner)
            local_branch = f"pr-{pr_number}-{head_ref}" if occupied else head_ref
            wt_res = runner(
                [
                    "git",
                    "-C",
                    str(source_repo),
                    "worktree",
                    "add",
                    "-B",
                    local_branch,
                    str(wt_path),
                    f"origin/{head_ref}",
                ],
                env=git_env,
                timeout=60,
            )
        if wt_res.returncode != 0:
            raise PrEngineError(
                f"git worktree add failed: {client.redact((wt_res.stderr or wt_res.stdout).strip())}"
            )
    else:
        status_res = runner(["git", "-C", str(wt_path), "status", "--porcelain"], env=git_env, timeout=15)
        if status_res.returncode != 0:
            raise PrEngineError(f"Existing directory {wt_path} is not a valid git worktree.")
        if not status_res.stdout.strip():
            if is_cross_repo:
                runner(["git", "-C", str(wt_path), "checkout", "--detach", "FETCH_HEAD"], env=git_env, timeout=30)
                detached = True
            else:
                ahead_res = runner(
                    ["git", "-C", str(wt_path), "rev-list", "--count", f"origin/{head_ref}..HEAD"],
                    env=git_env,
                    timeout=10,
                )
                ahead_count = int(ahead_res.stdout.strip() or "0") if ahead_res.returncode == 0 and ahead_res.stdout.strip().isdigit() else 0
                if ahead_count == 0:
                    runner(["git", "-C", str(wt_path), "reset", "--hard", f"origin/{head_ref}"], env=git_env, timeout=30)

    # Set repo-local BigSimmo git identity
    identity = client.get_user_identity()
    runner(["git", "-C", str(wt_path), "config", "user.name", identity["name"]], env=git_env, timeout=10)
    runner(["git", "-C", str(wt_path), "config", "user.email", identity["email"]], env=git_env, timeout=10)

    head_sha_res = runner(["git", "-C", str(wt_path), "rev-parse", "HEAD"], env=git_env, timeout=10)
    return {
        "repo": f"{owner}/{repo}",
        "pr": pr_number,
        "workdir": str(wt_path),
        "source_repo": str(source_repo),
        "is_mirror": is_mirror,
        "reused": reused,
        "read_only_fork": is_cross_repo,
        "detached": detached,
        "head_ref": head_ref,
        "base_ref": base_ref,
        "head_sha": head_sha_res.stdout.strip(),
        "git_identity": {"name": identity["name"], "email": identity["email"]},
    }


def cmd_sync_conflict(
    client: GitHubClient,
    repo_arg: str,
    pr_number: int,
    *,
    workdir: Path | None = None,
    worktree_root: Path | None = None,
    commit_resolved: bool = False,
    runner: Callable[..., ExecResult] = default_subprocess_runner,
) -> dict[str, Any]:
    owner, repo = split_repo(repo_arg)
    xray = fetch_pr_xray(client, owner, repo, pr_number)
    pr_node = xray["pr_node"]
    base_ref = str(pr_node.get("baseRefName") or "main")
    head_ref = str(pr_node.get("headRefName") or "")

    target_dir = workdir or pr_worktree_path(repo, pr_number, worktree_root)
    if not target_dir.exists():
        raise PrEngineError(f"Workdir does not exist: {target_dir}. Run `workspace` first or pass --workdir.")

    git_env = client.git_auth_env()

    if commit_resolved:
        # Guard against committing any unresolved <<<<<<< conflict markers.
        tracked_res = runner(["git", "-C", str(target_dir), "diff", "--name-only"], env=git_env, timeout=15)
        unmerged_res = runner(["git", "-C", str(target_dir), "diff", "--name-only", "--diff-filter=U"], env=git_env, timeout=15)
        check_files = sorted(
            {ln.strip() for ln in (tracked_res.stdout + "\n" + unmerged_res.stdout).splitlines() if ln.strip()}
        )
        markers = find_conflict_markers(target_dir, check_files if check_files else None)
        if markers:
            raise PrEngineError(
                f"CONFLICT_MARKERS_REMAIN: refusing commit because `<<<<<<<` markers remain in: "
                + ", ".join(m["file"] for m in markers),
                exit_code=EXIT_CONFLICT,
                code="CONFLICT_MARKERS_REMAIN",
                data={"markers": markers},
            )
        add_res = runner(["git", "-C", str(target_dir), "add", "-A"], env=git_env, timeout=20)
        if add_res.returncode != 0:
            raise PrEngineError(f"git add failed: {add_res.stderr.strip()}")
        commit_res = runner(
            ["git", "-C", str(target_dir), "commit", "--no-edit"],
            env=git_env,
            timeout=30,
        )
        if commit_res.returncode != 0:
            raise PrEngineError(f"git commit failed: {(commit_res.stderr or commit_res.stdout).strip()}")
        sha_res = runner(["git", "-C", str(target_dir), "rev-parse", "HEAD"], env=git_env, timeout=10)
        return {
            "repo": f"{owner}/{repo}",
            "pr": pr_number,
            "workdir": str(target_dir),
            "status": "merged_committed",
            "base_ref": base_ref,
            "head_ref": head_ref,
            "commit": sha_res.stdout.strip(),
            "force_push": False,
        }

    status_res = runner(["git", "-C", str(target_dir), "status", "--porcelain"], env=git_env, timeout=15)
    if status_res.stdout.strip():
        raise PrEngineError(f"Workdir {target_dir} has uncommitted changes; clean or resolve before sync-conflict.")

    fetch_res = runner(["git", "-C", str(target_dir), "fetch", "origin", base_ref], env=git_env, timeout=60)
    if fetch_res.returncode != 0:
        raise PrEngineError(
            f"git fetch origin {base_ref} failed: {client.redact((fetch_res.stderr or fetch_res.stdout).strip())}"
        )

    merge_res = runner(
        ["git", "-C", str(target_dir), "merge", "--no-edit", f"origin/{base_ref}"],
        env=git_env,
        timeout=60,
    )
    if merge_res.returncode == 0:
        sha_res = runner(["git", "-C", str(target_dir), "rev-parse", "HEAD"], env=git_env, timeout=10)
        return {
            "repo": f"{owner}/{repo}",
            "pr": pr_number,
            "workdir": str(target_dir),
            "status": "merged_clean",
            "base_ref": base_ref,
            "head_ref": head_ref,
            "commit": sha_res.stdout.strip(),
            "conflicting_files": [],
            "hunks": {},
            "force_push": False,
        }

    unmerged = runner(["git", "-C", str(target_dir), "diff", "--name-only", "--diff-filter=U"], env=git_env, timeout=15)
    conflicting_files = [ln.strip() for ln in unmerged.stdout.splitlines() if ln.strip()]
    hunks = extract_conflict_hunks(target_dir, conflicting_files)
    markers = find_conflict_markers(target_dir, conflicting_files)

    raise PrEngineError(
        f"Merge conflict syncing origin/{base_ref} into {head_ref}: {', '.join(conflicting_files) or 'unknown files'}",
        exit_code=EXIT_CONFLICT,
        code="MERGE_CONFLICT",
        data={
            "repo": f"{owner}/{repo}",
            "pr": pr_number,
            "workdir": str(target_dir),
            "status": "conflict",
            "base_ref": base_ref,
            "head_ref": head_ref,
            "conflicting_files": conflicting_files,
            "hunks": hunks,
            "markers": markers,
            "force_push": False,
        },
    )


def _load_thread_plan(plan_arg: str) -> list[dict[str, Any]]:
    raw_text: str
    if plan_arg == "-":
        raw_text = sys.stdin.read()
    else:
        p = Path(plan_arg)
        raw_text = p.read_text(encoding="utf-8") if p.is_file() else plan_arg

    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise PrEngineError(f"Invalid --plan JSON: {exc}") from exc

    if isinstance(parsed, dict) and "threads" in parsed:
        items = parsed["threads"]
    elif isinstance(parsed, list):
        items = parsed
    else:
        raise PrEngineError("Thread resolution plan must be a JSON array or {'threads': [...]} object.")

    normalized: list[dict[str, Any]] = []
    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            raise PrEngineError(f"Plan item #{idx} must be a JSON object.")
        tid = str(item.get("id") or item.get("thread_id") or "").strip()
        status = str(item.get("status") or item.get("action") or "fixed").strip().lower()
        msg = str(item.get("message") or item.get("reply") or item.get("body") or "").strip()
        sha = str(item.get("sha") or "").strip()
        if not tid:
            raise PrEngineError(f"Plan item #{idx} missing thread id.")
        if status not in ("fixed", "addressed"):
            raise PrEngineError(f"Plan item {tid} has invalid status {status!r}; expected 'fixed' or 'addressed'.")
        if not msg:
            raise PrEngineError(f"Plan item {tid} missing message.")
        if status == "fixed":
            if msg.lower().startswith("[fixed]"):
                body = msg
            else:
                body = f"[fixed] {msg} ({sha})" if sha else f"[fixed] {msg}"
        else:
            body = msg if msg.lower().startswith("[addressed]") else f"[addressed] {msg}"
        normalized.append({"id": tid, "status": status, "body": body})
    return normalized


def cmd_resolve_threads(client: GitHubClient, repo_arg: str, pr_number: int, plan_arg: str) -> dict[str, Any]:
    owner, repo = split_repo(repo_arg)
    items = _load_thread_plan(plan_arg)

    results: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []

    for item in items:
        tid = item["id"]
        body = item["body"]
        # Step 1: Reply FIRST
        try:
            reply_resp = client.graphql(REPLY_THREAD_MUTATION, {"threadId": tid, "body": body})
            comment = ((reply_resp.get("data") or {}).get("addPullRequestReviewThreadReply") or {}).get("comment")
            if not comment or not comment.get("id"):
                raise PrEngineError(f"Reply mutation returned no comment for thread {tid}")
        except Exception as exc:
            errors.append({"id": tid, "stage": "reply", "error": client.redact(str(exc))})
            continue

        # Step 2: Resolve SECOND (only if reply succeeded!)
        try:
            res_resp = client.graphql(RESOLVE_THREAD_MUTATION, {"threadId": tid})
            thread = ((res_resp.get("data") or {}).get("resolveReviewThread") or {}).get("thread") or {}
            results.append(
                {
                    "id": tid,
                    "replied": True,
                    "comment_id": comment.get("id"),
                    "resolved": bool(thread.get("isResolved")),
                    "body": body,
                }
            )
        except Exception as exc:
            errors.append({"id": tid, "stage": "resolve", "replied": True, "error": client.redact(str(exc))})

    # Step 3: Re-query GraphQL to verify unresolved_count == 0
    xray = fetch_pr_xray(client, owner, repo, pr_number)
    remaining = _format_unresolved_threads(xray["all_threads"])

    out = {
        "repo": f"{owner}/{repo}",
        "pr": pr_number,
        "processed": results,
        "errors": errors,
        "unresolved_count": len(remaining),
        "remaining_open_threads": remaining,
    }
    if errors:
        raise PrEngineError(
            f"One or more threads failed during reply/resolve ({len(errors)} errors).",
            exit_code=EXIT_ERROR,
            code="THREAD_RESOLUTION_ERROR",
            data=out,
        )
    return out


def cmd_rerun_flakes(
    client: GitHubClient,
    repo_arg: str,
    pr_number: int,
    *,
    wait: bool = False,
    timeout: int = 900,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    owner, repo = split_repo(repo_arg)
    xray = fetch_pr_xray(client, owner, repo, pr_number)
    head_oid = str(xray["pr_node"].get("headRefOid") or "")
    runs_resp = client.rest("GET", f"/repos/{owner}/{repo}/actions/runs?head_sha={head_oid}&per_page=100")
    runs = list(runs_resp.get("workflow_runs") or [])

    # Only the newest run of each workflow. Re-running one that a newer run replaced makes the two cancel each other and
    # leaves a red check on a commit that had passed.
    newest: dict[tuple[str, str], dict[str, Any]] = {}
    for r in runs:
        key = (str(r.get("workflow_id") or r.get("name") or r.get("id")), str(r.get("event") or ""))
        if key not in newest or int(r.get("id") or 0) > int(newest[key].get("id") or 0):
            newest[key] = r
    target_runs = [
        r for r in newest.values() if str(r.get("conclusion") or "").upper() in FAILING_CONCLUSIONS and r.get("id")
    ]
    rerun_results: list[dict[str, Any]] = []
    for r in target_runs:
        rid = int(r["id"])
        res = client.rerun_failed_jobs(owner, repo, rid)
        res["name"] = r.get("name")
        rerun_results.append(res)

    final_runs: list[dict[str, Any]] = []
    timed_out = False
    if wait and target_runs:
        deadline = time.monotonic() + max(1, timeout)
        delay = 5.0
        target_ids = {int(r["id"]) for r in target_runs}
        while True:
            sleep_fn(min(delay, max(0.1, deadline - time.monotonic())))
            poll_resp = client.rest("GET", f"/repos/{owner}/{repo}/actions/runs?head_sha={head_oid}&per_page=100")
            current_runs = [r for r in (poll_resp.get("workflow_runs") or []) if r.get("id") in target_ids]
            all_done = all(str(r.get("status") or "").lower() == "completed" for r in current_runs)
            final_runs = [
                {
                    "run_id": r.get("id"),
                    "name": r.get("name"),
                    "status": r.get("status"),
                    "conclusion": r.get("conclusion"),
                    "html_url": r.get("html_url"),
                }
                for r in current_runs
            ]
            if all_done:
                break
            if time.monotonic() >= deadline:
                timed_out = True
                break
            delay = min(30.0, delay * 1.5)

    return {
        "repo": f"{owner}/{repo}",
        "pr": pr_number,
        "head_sha": head_oid,
        "rerun_count": len(rerun_results),
        "reruns": rerun_results,
        "waited": wait,
        "timed_out": timed_out,
        "final_runs": final_runs,
    }


def cmd_dependabot_batch(client: GitHubClient, repo_arg: str) -> dict[str, Any]:
    owner, repo = split_repo(repo_arg)
    resp = client.graphql(SWEEP_REPO_QUERY, {"owner": owner, "name": repo})
    repo_node = (resp.get("data") or {}).get("repository")
    if not repo_node:
        raise PrEngineError(f"Repository {owner}/{repo} not found.")

    dependabot_prs = [
        pr
        for pr in ((repo_node.get("pullRequests") or {}).get("nodes")) or []
        if is_dependabot_author((pr.get("author") or {}).get("login"))
    ]

    groups_map: dict[str, dict[str, Any]] = {}
    for pr in dependabot_prs:
        checks = parse_rollup_contexts(pr)
        failing_names = [c["name"] for c in checks["failing"]]
        head_oid = str(pr.get("headRefOid") or "")
        if failing_names:
            ci = _collect_failed_job_logs(client, owner, repo, head_oid, checks["failing"], max_jobs=2)
            sample_log = "\n".join(j.get("log_tail", "") for j in ci["failed_jobs"])
            sig = normalize_error_signature(sample_log, failing_names)
            status_bucket = "failing"
        elif checks["pending"]:
            sig = "pending :: checks in progress"
            status_bucket = "pending"
        else:
            sig = "passing :: ready"
            status_bucket = "passing"

        grp = groups_map.setdefault(
            sig,
            {
                "signature": sig,
                "status": status_bucket,
                "failing_checks": sorted(set(failing_names)),
                "prs": [],
            },
        )
        grp["prs"].append(
            {
                "number": pr.get("number"),
                "title": pr.get("title"),
                "url": pr.get("url"),
                "head_ref": pr.get("headRefName"),
                "merge_state_status": pr.get("mergeStateStatus"),
            }
        )

    groups = sorted(groups_map.values(), key=lambda g: (g["status"] != "failing", -len(g["prs"]), g["signature"]))
    return {
        "repo": repo_node.get("nameWithOwner") or f"{owner}/{repo}",
        "total_dependabot_prs": len(dependabot_prs),
        "group_count": len(groups),
        "groups": groups,
    }


def _cleanup_pr_worktree(
    owner: str,
    repo: str,
    pr_number: int,
    *,
    repos_root: Path | None = None,
    worktree_root: Path | None = None,
    mirror_root: Path | None = None,
    allow_prune: bool = False,
    runner: Callable[..., ExecResult] = default_subprocess_runner,
) -> dict[str, Any]:
    wt_path = pr_worktree_path(repo, pr_number, worktree_root)
    if not wt_path.exists():
        return {"cleaned": False, "reason": "worktree_not_present", "workdir": str(wt_path)}
    source_repo = find_existing_source_repo(
        owner,
        repo,
        repos_root=repos_root,
        mirror_root=mirror_root,
        runner=runner,
    )
    if source_repo is not None:
        rem = runner(["git", "-C", str(source_repo), "worktree", "remove", str(wt_path)], timeout=30)
        d_mounted = (os.name != "nt") or Path("D:/").exists()
        if allow_prune and d_mounted:
            runner(["git", "-C", str(source_repo), "worktree", "prune"], timeout=15)
        if rem.returncode == 0 or not wt_path.exists():
            return {"cleaned": True, "workdir": str(wt_path), "source_repo": str(source_repo)}
        return {"cleaned": False, "workdir": str(wt_path), "source_repo": str(source_repo), "reason": rem.stderr.strip()}
    if not any(wt_path.iterdir()):
        wt_path.rmdir()
        return {"cleaned": True, "workdir": str(wt_path)}
    return {"cleaned": False, "workdir": str(wt_path), "reason": "non_empty_unregistered_dir"}


def cmd_land(
    client: GitHubClient,
    repo_arg: str,
    pr_number: int,
    *,
    auto: bool = False,
    wait: bool = False,
    cleanup: bool = False,
    owner_approved: bool = False,
    timeout: int = 900,
    repos_root: Path | None = None,
    worktree_root: Path | None = None,
    mirror_root: Path | None = None,
    runner: Callable[..., ExecResult] = default_subprocess_runner,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    owner, repo = split_repo(repo_arg)
    xray = fetch_pr_xray(client, owner, repo, pr_number)
    repo_node = xray["repo_node"]
    pr_node = xray["pr_node"]
    files = xray["files"]
    all_threads = xray["all_threads"]

    pr_url = str(pr_node.get("url") or f"https://github.com/{owner}/{repo}/pull/{pr_number}")
    file_paths = [str(f.get("path") or "") for f in files if f.get("path")]
    gated_files = find_owner_gated_files(file_paths)

    # Option 1A enforcement FIRST
    if gated_files and not owner_approved:
        raise PrEngineError(
            f"OWNER_GATE_REQUIRED: PR {owner}/{repo}#{pr_number} modifies Option 1A gated files "
            f"({', '.join(gated_files)}). Josh's explicit approval (--owner-approved) required. URL: {pr_url}",
            exit_code=EXIT_OWNER_GATE,
            code="OWNER_GATE_REQUIRED",
            data={"repo": f"{owner}/{repo}", "pr": pr_number, "url": pr_url, "gated_files": gated_files},
        )

    state = str(pr_node.get("state") or "").upper()
    if state == "MERGED":
        cleanup_res = (
            _cleanup_pr_worktree(owner, repo, pr_number, repos_root=repos_root, worktree_root=worktree_root, mirror_root=mirror_root, runner=runner)
            if cleanup
            else None
        )
        return {
            "repo": f"{owner}/{repo}",
            "pr": pr_number,
            "url": pr_url,
            "state": "MERGED",
            "already_merged": True,
            "cleanup": cleanup_res,
        }
    if state != "OPEN":
        raise PrEngineError(f"PR {owner}/{repo}#{pr_number} is {state}, cannot land.")

    if pr_node.get("isDraft"):
        raise PrEngineError(f"PR {owner}/{repo}#{pr_number} is a draft; mark ready before landing.")

    unresolved = _format_unresolved_threads(all_threads)
    if unresolved:
        raise PrEngineError(
            f"PR {owner}/{repo}#{pr_number} still has {len(unresolved)} unresolved review thread(s).",
            data={"unresolved_thread_ids": [t["id"] for t in unresolved]},
        )

    mergeable = str(pr_node.get("mergeable") or "UNKNOWN").upper()
    merge_state = str(pr_node.get("mergeStateStatus") or "UNKNOWN").upper()
    if mergeable == "CONFLICTING" or merge_state == "DIRTY":
        raise PrEngineError(
            f"PR {owner}/{repo}#{pr_number} has merge conflicts ({merge_state}); run sync-conflict first.",
            exit_code=EXIT_CONFLICT,
            code="MERGE_CONFLICT",
        )

    checks = parse_rollup_contexts(pr_node)
    if checks["failing"]:
        raise PrEngineError(
            f"PR {owner}/{repo}#{pr_number} has failing CI checks: {', '.join(c['name'] for c in checks['failing'])}"
        )

    existing_auto_method = ((pr_node.get("autoMergeRequest") or {}).get("mergeMethod") or "").lower() or None
    merge_method = select_merge_method(repo_node, preferred=existing_auto_method)
    allow_auto_merge = bool(repo_node.get("autoMergeAllowed"))
    head_oid = str(pr_node.get("headRefOid") or "")
    pr_node_id = str(pr_node.get("id") or "")

    can_merge_now = not checks["pending"] and merge_state in ("CLEAN", "HAS_HOOKS")

    if can_merge_now:
        merge_res = client.merge_pr(
            owner,
            repo,
            pr_number,
            method=merge_method,
            pr_node_id=pr_node_id,
            head_sha=head_oid,
            auto=False,
        )
    elif auto:
        if not allow_auto_merge:
            raise PrEngineError(
                f"Cannot arm --auto on {owner}/{repo}#{pr_number}: repository has allow_auto_merge=false "
                f"(mergeStateStatus={merge_state})."
            )
        merge_res = client.merge_pr(
            owner,
            repo,
            pr_number,
            method=merge_method,
            pr_node_id=pr_node_id,
            head_sha=head_oid,
            auto=True,
        )
    else:
        raise PrEngineError(
            f"PR {owner}/{repo}#{pr_number} is not immediately mergeable (mergeStateStatus={merge_state}, "
            f"pending={len(checks['pending'])}); pass --auto to arm auto-merge."
        )

    # Verify merged state (poll if --wait and armed auto-merge)
    verified_state = "UNKNOWN"
    timed_out = False
    if wait and not merge_res.get("merged"):
        deadline = time.monotonic() + max(1, timeout)
        delay = 5.0
        while True:
            sleep_fn(min(delay, max(0.1, deadline - time.monotonic())))
            check_xray = fetch_pr_xray(client, owner, repo, pr_number)
            cur_pr = check_xray["pr_node"]
            verified_state = str(cur_pr.get("state") or "").upper()
            cur_checks = parse_rollup_contexts(cur_pr)
            if verified_state == "MERGED":
                merge_res["merged"] = True
                break
            if verified_state != "OPEN" or cur_checks["failing"]:
                raise PrEngineError(
                    f"Auto-merge wait aborted for {owner}/{repo}#{pr_number}: state={verified_state}, "
                    f"failing={[c['name'] for c in cur_checks['failing']]}"
                )
            if time.monotonic() >= deadline:
                timed_out = True
                break
            delay = min(30.0, delay * 1.5)
    else:
        check_xray = fetch_pr_xray(client, owner, repo, pr_number)
        verified_state = str(check_xray["pr_node"].get("state") or "").upper()
        if merge_res.get("merged") and verified_state != "MERGED":
            raise PrEngineError(
                f"Merge API returned success for {owner}/{repo}#{pr_number} but PR state is {verified_state}."
            )

    cleanup_res = None
    if cleanup and verified_state == "MERGED":
        cleanup_res = _cleanup_pr_worktree(
            owner,
            repo,
            pr_number,
            repos_root=repos_root,
            worktree_root=worktree_root,
            mirror_root=mirror_root,
            runner=runner,
        )

    return {
        "repo": f"{owner}/{repo}",
        "pr": pr_number,
        "url": pr_url,
        "merge_method": merge_method,
        "allowed_merge_methods": allowed_merge_methods_from_repo(repo_node),
        "merged": verified_state == "MERGED",
        "auto_merge_armed": bool(merge_res.get("auto_merge_armed")),
        "verified_state": verified_state,
        "timed_out": timed_out,
        "owner_gate": bool(gated_files),
        "owner_approved": owner_approved,
        "cleanup": cleanup_res,
    }


def cmd_cloud_run(
    client: GitHubClient,
    repo_arg: str,
    pr_number: int,
    *,
    cmd: str,
    allow_fork_read_only: bool = False,
    dry_run: bool = False,
    runner: Callable[..., ExecResult] = default_subprocess_runner,
) -> dict[str, Any]:
    if not cmd.strip():
        raise PrEngineError("--cmd cannot be empty.")
    owner, repo = split_repo(repo_arg)
    xray = fetch_pr_xray(client, owner, repo, pr_number)
    pr_node = xray["pr_node"]
    is_cross_repo = bool(pr_node.get("isCrossRepository"))
    if is_cross_repo and not allow_fork_read_only:
        raise PrEngineError(
            f"FORK_QUARANTINED: refusing cloud-run on untrusted cross-repository fork {owner}/{repo}#{pr_number}.",
            exit_code=EXIT_FORK_BLOCKED,
            code="FORK_QUARANTINED",
        )

    head_ref = str(pr_node.get("headRefName") or "")
    base_ref = str(pr_node.get("baseRefName") or "main")
    repo_url = f"https://github.com/{owner}/{repo}.git"

    cloud_coder_bin = shutil.which("cloud-coder")
    if cloud_coder_bin:
        invoke_cmd = [
            cloud_coder_bin,
            "-Size",
            "max",
            "-Mode",
            "shell",
            "-RepoUrl",
            repo_url,
            "-WorkBranch",
            head_ref,
            "-BaseBranch",
            base_ref,
            "-Cmd",
            cmd,
            "-ReadLogs",
        ]
        backend = "cloud-coder"
    else:
        gcloud_bin = shutil.which("gcloud")
        if not gcloud_bin and not dry_run:
            raise PrEngineError("Neither `cloud-coder` nor `gcloud` was found on PATH.")
        sep = "^@^" if "@" not in cmd else "^|^"
        env_arg = f"{sep}MODE=shell{sep[1]}REPO_URL={repo_url}{sep[1]}WORK_BRANCH={head_ref}{sep[1]}BASE_BRANCH={base_ref}{sep[1]}CMD={cmd}"
        invoke_cmd = [
            gcloud_bin or "gcloud",
            "run",
            "jobs",
            "execute",
            DEFAULT_CLOUD_JOB,
            f"--region={DEFAULT_GCLOUD_REGION}",
            f"--project={DEFAULT_GCLOUD_PROJECT}",
            "--wait",
            "--quiet",
            f"--update-env-vars={env_arg}",
        ]
        backend = DEFAULT_CLOUD_JOB

    if dry_run:
        return {
            "repo": f"{owner}/{repo}",
            "pr": pr_number,
            "job": DEFAULT_CLOUD_JOB,
            "backend": backend,
            "dry_run": True,
            "command": invoke_cmd,
        }

    res = runner(invoke_cmd, timeout=1800)
    if res.returncode != 0:
        raise PrEngineError(
            f"cloud-run ({backend}) failed (exit {res.returncode}): {client.redact((res.stderr or res.stdout)[-2000:])}"
        )
    return {
        "repo": f"{owner}/{repo}",
        "pr": pr_number,
        "job": DEFAULT_CLOUD_JOB,
        "backend": backend,
        "dry_run": False,
        "returncode": res.returncode,
        "output_tail": client.redact((res.stdout or "")[-4000:]),
    }


# ---------------------------------------------------------------------------
# CLI Parsing & Human Formatting
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="Emit machine-readable JSON.")

    parser = argparse.ArgumentParser(
        prog="pr-engine",
        description="Zero-dependency GitHub PR autopilot engine (Windows + Linux Cloud).",
        parents=[common],
    )
    parser.set_defaults(json=False)
    sub = parser.add_subparsers(dest="subcommand", required=True)

    p_sweep = sub.add_parser("sweep", parents=[common], help="Parallel scan across active BigSimmo/* repos.")
    p_sweep.add_argument("--repos", default="all", help="'all' or comma-separated repo names/slugs.")

    p_diag = sub.add_parser("diagnose", parents=[common], help="Single-call PR X-ray.")
    p_diag.add_argument("repo", help="Repository (OWNER/REPO or RepoName).")
    p_diag.add_argument("pr", type=int, help="Pull request number.")

    p_ws = sub.add_parser("workspace", parents=[common], help="Create/reuse isolated PR worktree.")
    p_ws.add_argument("repo")
    p_ws.add_argument("pr", type=int)
    p_ws.add_argument("--allow-fork-read-only", action="store_true", help="Allow detached checkout of cross-repo fork.")

    p_sync = sub.add_parser("sync-conflict", parents=[common], help="Merge origin/<base> into PR branch.")
    p_sync.add_argument("repo")
    p_sync.add_argument("pr", type=int)
    p_sync.add_argument("--workdir", type=Path, default=None, help="Existing worktree directory.")
    p_sync.add_argument("--commit", action="store_true", help="Commit resolved merge after checking zero <<<<<<< markers.")

    p_res = sub.add_parser("resolve-threads", parents=[common], help="Reply-first, resolve-second via GraphQL.")
    p_res.add_argument("repo")
    p_res.add_argument("pr", type=int)
    p_res.add_argument("--plan", required=True, help="Path to plan JSON file, inline JSON, or '-' for stdin.")

    p_rerun = sub.add_parser("rerun-flakes", parents=[common], help="Rerun failed GitHub Actions jobs.")
    p_rerun.add_argument("repo")
    p_rerun.add_argument("pr", type=int)
    p_rerun.add_argument("--wait", action="store_true", help="Wait for rerun completion.")
    p_rerun.add_argument("--timeout", type=int, default=900, help="Wait timeout in seconds (default 900).")

    p_dep = sub.add_parser("dependabot-batch", parents=[common], help="Group open Dependabot PRs by failure signature.")
    p_dep.add_argument("repo")

    p_land = sub.add_parser("land", parents=[common], help="Merge or arm --auto with Option 1A + dynamic merge method.")
    p_land.add_argument("repo")
    p_land.add_argument("pr", type=int)
    p_land.add_argument("--auto", action="store_true", help="Arm auto-merge if checks pending and allowed.")
    p_land.add_argument("--wait", action="store_true", help="Wait until PR state becomes MERGED.")
    p_land.add_argument("--cleanup", action="store_true", help="Remove temp PR worktree after merge.")
    p_land.add_argument("--owner-approved", action="store_true", help="Acknowledge Josh's approval for Option 1A gated files.")
    p_land.add_argument("--timeout", type=int, default=900, help="Wait timeout in seconds.")

    p_cloud = sub.add_parser("cloud-run", parents=[common], help="Run heavy PR command in coding-runner-max.")
    p_cloud.add_argument("repo")
    p_cloud.add_argument("pr", type=int)
    p_cloud.add_argument("--cmd", required=True, help="Shell command to execute inside coding-runner-max.")
    p_cloud.add_argument("--allow-fork-read-only", action="store_true", help="Allow on cross-repo fork.")
    p_cloud.add_argument("--dry-run", action="store_true", help="Print command without executing Cloud Run.")

    return parser


def format_human_summary(subcommand: str, data: dict[str, Any]) -> str:
    if subcommand == "sweep":
        s = data.get("summary") or {}
        lines = [
            f"Sweep: {s.get('total_open_prs', 0)} open PRs across {s.get('total_repos', 0)} repos "
            f"(actionable: {s.get('actionable_count', 0)})"
        ]
        for r in data.get("repos", []):
            if r.get("error"):
                lines.append(f"  ! {r['repo']}: ERROR {r['error']}")
                continue
            if not r.get("prs"):
                continue
            methods = "/".join(r.get("allowed_merge_methods") or [])
            lines.append(f"  {r['repo']} [{methods}, auto={r.get('allow_auto_merge')}]:")
            for pr in r["prs"]:
                lines.append(f"    #{pr['number']} [{','.join(pr['labels'])}] {pr['title']}")
        return "\n".join(lines)

    if subcommand == "diagnose":
        lines = [
            f"{data['repo']}#{data['number']} ({data['classification']}): {data['title']}",
            f"  URL: {data['url']}",
            f"  Refs: {data['headRefName']} ({data['headRefOid'][:7]}) -> {data['baseRefName']} | mergeState={data['mergeStateStatus']}",
            f"  Owner gate (1A): {data['owner_gate']} {data['owner_gated_files'] if data['owner_gate'] else ''}",
            f"  Unresolved threads: {data['unresolved_thread_count']} | Failing checks: {len(data['checks']['failing'])}",
        ]
        for j in (data.get("failed_ci") or {}).get("failed_jobs", []):
            lines.append(f"  Job [{j['conclusion']}] {j['name']} (flake={j['is_flake']}): {j.get('html_url') or ''}")
        return "\n".join(lines)

    return json.dumps(data, indent=2, ensure_ascii=False)


def main(argv: Sequence[str] | None = None, *, client: GitHubClient | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass
    parser = build_parser()
    args = parser.parse_args(argv)
    gh_client = client or GitHubClient()
    as_json = bool(getattr(args, "json", False))

    try:
        if args.subcommand == "sweep":
            result = cmd_sweep(gh_client, args.repos)
        elif args.subcommand == "diagnose":
            gh_client.resolve_mode(for_pr=(normalize_repo(args.repo), args.pr))
            result = cmd_diagnose(gh_client, args.repo, args.pr)
        elif args.subcommand == "workspace":
            result = cmd_workspace(gh_client, args.repo, args.pr, allow_fork_read_only=args.allow_fork_read_only)
        elif args.subcommand == "sync-conflict":
            result = cmd_sync_conflict(gh_client, args.repo, args.pr, workdir=args.workdir, commit_resolved=args.commit)
        elif args.subcommand == "resolve-threads":
            result = cmd_resolve_threads(gh_client, args.repo, args.pr, args.plan)
        elif args.subcommand == "rerun-flakes":
            result = cmd_rerun_flakes(gh_client, args.repo, args.pr, wait=args.wait, timeout=args.timeout)
        elif args.subcommand == "dependabot-batch":
            result = cmd_dependabot_batch(gh_client, args.repo)
        elif args.subcommand == "land":
            result = cmd_land(
                gh_client,
                args.repo,
                args.pr,
                auto=args.auto,
                wait=args.wait,
                cleanup=args.cleanup,
                owner_approved=args.owner_approved,
                timeout=args.timeout,
            )
        elif args.subcommand == "cloud-run":
            result = cmd_cloud_run(
                gh_client,
                args.repo,
                args.pr,
                cmd=args.cmd,
                allow_fork_read_only=args.allow_fork_read_only,
                dry_run=args.dry_run,
            )
        else:
            parser.error(f"Unknown subcommand: {args.subcommand}")
            return EXIT_ERROR

        if as_json:
            print(json.dumps(result, indent=2, ensure_ascii=False))
        else:
            print(format_human_summary(args.subcommand, result))
        return EXIT_OK

    except PrEngineError as exc:
        err_payload = {"error": gh_client.redact(str(exc)), "code": exc.code, **exc.data}
        if as_json:
            print(json.dumps(err_payload, indent=2, ensure_ascii=False))
        else:
            print(f"ERROR [{exc.code}]: {gh_client.redact(str(exc))}", file=sys.stderr)
        return exc.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
