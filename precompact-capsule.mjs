#!/usr/bin/env node
// C4 Lightweight Read-Only PreCompact State-Snapshot Hook (Claude Code & Codex).
// Reads git branch/dirty file count/active task markers from cwd and emits a
// <1,500-char sanitized state capsule. ZERO disk writes, ZERO Supermemory writes,
// ZERO secrets, ZERO PHI.
import { execFileSync } from 'node:child_process';
import { existsSync, readFileSync, statSync } from 'node:fs';
import { basename, join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';

const MAX_CAPSULE_CHARS = 1480;
const MAX_TASK_FILE_BYTES = 32768;
const TASK_MARKER_FILES = ['task_plan.md', 'progress.md', 'findings.md', 'TODO.md'];

const SECRET_RE = [
  /\b(?:sk|pk|rk)_(?:live|test|proj)_[A-Za-z0-9_-]{8,}\b/g,
  /\bsk-[A-Za-z0-9_-]{16,}\b/g,
  /\bops_[A-Za-z0-9_-]{16,}\b/g,
  /\bsb_secret_[A-Za-z0-9_-]{12,}\b/g,
  /\b(?:gh[pousr]_|github_pat_|glpat-|hf_|npm_|pypi-|pcp_)[A-Za-z0-9_-]{8,}\b/g,
  /\bBearer\s+[A-Za-z0-9._-]{12,}\b/gi,
  /\beyJ[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{8,}\b/g,
  /(?:--?(?:password|passwd|token|api[-_]?key|secret)\s*[= ]\s*)\S+/gi,
];

const PHI_RE = [
  /\b(?:UMRN|MRN|URN|IHI)\s*(?:no\.?|number)?\s*[:#-]?\s*[A-Z]?\d{5,}\b/gi,
  /\bmedicare(?:\s*(?:no|num|number|#|id))?\s*[:#-]?\s*\d{4}\s?\d{5}\s?\d{1,2}\b/gi,
  /\b(?:DOB|D\.O\.B\.?|Date\s+of\s+Birth)\s*[:#-]?\s*\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}\b/gi,
  /[A-Za-z0-9._%+-]+@health\.wa\.gov\.au\b/gi,
  /\b(?:patient|pt|client)\s*(?:name)?\s*[:#-]\s*[A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2}/gi,
];

const SENSITIVE_PATH_RE = /(?:^|[\\/])(?:\.env(?:\.[^\\/]*)?|secrets?|credentials?|\.pem|\.key|id_rsa|healthwa|patient)/i;

export function sanitizeText(input) {
  let out = String(input || '');
  for (const rx of SECRET_RE) out = out.replace(rx, '[REDACTED]');
  for (const rx of PHI_RE) out = out.replace(rx, '[PHI_REDACTED]');
  return out.replace(/[\r\n\t]+/g, ' ').replace(/\s{2,}/g, ' ').trim();
}

function runGit(cwd, args) {
  try {
    return execFileSync('git', ['-C', cwd, ...args], {
      encoding: 'utf8',
      timeout: 1500,
      windowsHide: true,
      stdio: ['ignore', 'pipe', 'ignore'],
    }).trimEnd();
  } catch {
    return null;
  }
}

function parseBranchHeader(line) {
  if (!line || !line.startsWith('## ')) return 'detached';
  const hdr = line.slice(3).trim();
  if (!hdr || hdr === 'HEAD (no branch)') return 'detached';
  if (hdr.startsWith('No commits yet on ')) return hdr.slice('No commits yet on '.length).trim() || 'detached';
  if (hdr.startsWith('Initial commit on ')) return hdr.slice('Initial commit on '.length).trim() || 'detached';
  return hdr.split('...')[0].replace(/\s+\[(?:ahead|behind|gone).*$/, '').trim() || 'detached';
}

function readGitSnapshot(cwd) {
  const statusOut = runGit(cwd, ['status', '--porcelain=v1', '--branch']);
  if (statusOut === null) return null;

  const lines = statusOut.split(/\r?\n/).filter(Boolean);
  const hasHeader = lines[0]?.startsWith('## ');
  const branch = hasHeader ? parseBranchHeader(lines[0]) : 'detached';
  const rows = hasHeader ? lines.slice(1) : lines;
  const sampleFiles = [];
  for (const row of rows) {
    if (sampleFiles.length >= 6) break;
    const rawPath = row.slice(3).trim();
    if (!rawPath) continue;
    if (SENSITIVE_PATH_RE.test(rawPath)) {
      sampleFiles.push('[sensitive-path]');
    } else {
      sampleFiles.push(sanitizeText(rawPath).slice(0, 72));
    }
  }
  return {
    repo: SENSITIVE_PATH_RE.test(cwd) ? '[redacted-path]' : sanitizeText(basename(cwd)) || 'unknown',
    branch: sanitizeText(branch),
    dirtyCount: rows.length,
    sampleFiles,
  };
}

function readTaskMarkers(cwd) {
  const markers = [];
  for (const fname of TASK_MARKER_FILES) {
    const fp = join(cwd, fname);
    try {
      if (!existsSync(fp)) continue;
      const st = statSync(fp);
      if (!st.isFile() || st.size > MAX_TASK_FILE_BYTES) continue;
      const raw = readFileSync(fp, 'utf8');
      const openTodos = [];
      const headings = [];
      for (const ln of raw.split(/\r?\n/)) {
        const t = ln.trim();
        if (/^-\s*\[\s*\]\s+/.test(t) && openTodos.length < 3) {
          openTodos.push(sanitizeText(t.replace(/^-\s*\[\s*\]\s+/, '')).slice(0, 90));
        } else if (/^#{1,2}\s+/.test(t) && headings.length < 2) {
          headings.push(sanitizeText(t.replace(/^#{1,2}\s+/, '')).slice(0, 70));
        }
      }
      const bits = openTodos.length ? `open: ${openTodos.join('; ')}` : headings.join(' / ');
      if (bits) markers.push(`${fname}: ${bits}`);
    } catch {
      // Read-only best effort
    }
  }
  return markers;
}

export function buildCapsule(payload = {}) {
  const rawCwd = typeof payload?.cwd === 'string' && payload.cwd.trim() ? payload.cwd.trim() : process.cwd();
  const cwd = resolve(rawCwd);
  const trigger = sanitizeText(payload?.trigger || payload?.reason || 'auto').slice(0, 32);
  const lines = [
    '<precompact-state-capsule>',
    `Preserve exact working state across compaction (read-only snapshot; trigger=${trigger}):`,
  ];

  const git = readGitSnapshot(cwd);
  if (git) {
    lines.push(`- Repo: ${git.repo} | Branch: ${git.branch} | Dirty files: ${git.dirtyCount}`);
    if (git.sampleFiles.length) {
      lines.push(`- Changed sample: ${git.sampleFiles.join(', ')}`);
    }
  } else {
    lines.push(`- Workspace: ${SENSITIVE_PATH_RE.test(cwd) ? '[redacted-path]' : sanitizeText(basename(cwd)) || 'unknown'} (non-git)`);
  }

  const markers = readTaskMarkers(cwd);
  for (const m of markers) {
    lines.push(`- Task marker ${m}`);
  }

  lines.push('- Reminder: keep verified file paths, open blockers, and next concrete step in compacted summary; never store secrets or PHI.');
  lines.push('</precompact-state-capsule>');

  let text = lines.join('\n');
  if (text.length > MAX_CAPSULE_CHARS) {
    const suffix = '\n</precompact-state-capsule>';
    text = text.slice(0, MAX_CAPSULE_CHARS - suffix.length - 3) + '...' + suffix;
  }
  return text;
}

export function preCompactOutput(raw) {
  let payload = {};
  if (typeof raw === 'string' && raw.trim() && Buffer.byteLength(raw) <= 131072) {
    try {
      const parsed = JSON.parse(raw);
      if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) payload = parsed;
    } catch {
      payload = {};
    }
  }
  const capsule = buildCapsule(payload);
  return {
    hookSpecificOutput: {
      hookEventName: 'PreCompact',
      additionalContext: capsule,
    },
  };
}

if (process.argv[1] && import.meta.url.toLowerCase() === pathToFileURL(process.argv[1]).href.toLowerCase()) {
  try {
    const raw = readFileSync(0, 'utf8');
    const out = preCompactOutput(raw);
    if (out) process.stdout.write(JSON.stringify(out) + '\n');
  } catch {
    // Never block compaction on advisory snapshot failure.
  }
}
