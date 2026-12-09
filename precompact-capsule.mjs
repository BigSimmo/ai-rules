#!/usr/bin/env node
// #26 Pre-Compaction State Capsule (Claude PreCompact, Antigravity PreInvocation+Stop, Gemini PreCompress+SessionStart).
// Integrates #44 checkpoints (status/checkpoints/<key>.json) + bounded task_plan.md metadata + git snapshot.
// Mandatory store_send PHI (patient-filter.mjs) + secret scrubbing; <= 1,480 chars. ZERO Supermemory writes.
import { execFileSync } from 'node:child_process';
import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { redactPatientData } from './patient-filter.mjs';

const MAX_CAPSULE_CHARS = 1480;
const TASK_MARKER_FILES = ['task_plan.md', 'progress.md', 'findings.md', 'TODO.md'];
const HERMES_HOME = process.env.HERMES_HOME || path.join(process.env.LOCALAPPDATA || '', 'hermes');
const DEFAULT_CHECKPOINT_DIR = process.env.HERMES_CHECKPOINT_DIR || path.join(HERMES_HOME, 'status', 'checkpoints');

const SECRET_RE = [
  /\b(?:sk|pk|rk)_(?:live|test|proj)_[A-Za-z0-9_-]{8,}\b/g,
  /\bsk-[A-Za-z0-9_-]{16,}\b/g,
  /\bops_[A-Za-z0-9_-]{16,}\b/g,
  /\bsb_secret_[A-Za-z0-9_-]{12,}\b/g,
  /\b(?:gh[pousr]_|github_pat_|glpat-|hf_|npm_|pypi-|pcp_|sm_|ntn_)[A-Za-z0-9_-]{8,}\b/g,
  /\bBearer\s+[A-Za-z0-9._-]{12,}\b/gi,
  /\beyJ[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{8,}\b/g,
  /(?:--?(?:password|passwd|token|api[-_]?key|secret)\s*[= ]\s*)\S+/gi,
  /\b(?:live_?url|cdp_?url)\s*[:=]\s*\S+/gi,
];

const SENSITIVE_PATH_RE = /(?:^|[\\/])(?:\.env(?:\.[^\\/]*)?|secrets?|credentials?|\.pem|\.key|id_rsa|healthwa|patient)/i;

export function sanitizeText(input) {
  let out = String(input || '');
  for (const rx of SECRET_RE) out = out.replace(new RegExp(rx.source, rx.flags), '[REDACTED]');
  out = redactPatientData(out, { tier: 'store_send', replacement: '[PHI_REDACTED]' }).text;
  return out.replace(/[\r\n\t]+/g, ' ').replace(/\s{2,}/g, ' ').trim();
}

function normalizeWorktreeKey(cwd) {
  const norm = path.resolve(cwd).toLowerCase().replace(/\\/g, '/').replace(/\/+$/, '');
  return crypto.createHash('sha256').update(norm, 'utf8').digest('hex').slice(0, 12);
}

function readCheckpointForCwd(cwd, checkpointDir = DEFAULT_CHECKPOINT_DIR) {
  try {
    const key = normalizeWorktreeKey(cwd);
    const p = path.join(checkpointDir, `${key}.json`);
    if (fs.existsSync(p)) {
      return JSON.parse(fs.readFileSync(p, 'utf8').replace(/^\uFEFF/, ''));
    }
  } catch {}
  return null;
}

function runGit(cwd, args) {
  try {
    return execFileSync('git', ['-C', cwd, ...args], {
      encoding: 'utf8',
      timeout: 1500,
      windowsHide: true,
      env: { ...process.env, GIT_OPTIONAL_LOCKS: '0' },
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
    repo: SENSITIVE_PATH_RE.test(cwd) ? '[redacted-path]' : sanitizeText(path.basename(cwd)) || 'unknown',
    branch: sanitizeText(branch),
    dirtyCount: rows.length,
    sampleFiles,
  };
}

function readTaskMarkers(cwd) {
  const markers = [];
  for (const fname of TASK_MARKER_FILES) {
    const fp = path.join(cwd, fname);
    try {
      const st = fs.lstatSync(fp);
      if (st.isFile() && !st.isSymbolicLink()) markers.push(`${fname} (present; contents not read)`);
    } catch {}
  }
  return markers;
}

function readBoundedPlanSummary(cwd) {
  const fp = path.join(cwd, 'task_plan.md');
  try {
    const st = fs.lstatSync(fp);
    if (!st.isFile() || st.isSymbolicLink() || st.size > 65536) return null;
    const raw = fs.readFileSync(fp, 'utf8');
    const lines = raw.split(/\r?\n/);
    const goalLine = lines.find(l => /^#\s+/.test(l)) || '';
    const activeLine = lines.find(l => /\b(?:in_progress|in progress)\b|^-\s*\[\s*\/\s*\]/i.test(l)) || '';
    return {
      goal: sanitizeText(goalLine.replace(/^#+\s*/, '')).slice(0, 120),
      active: sanitizeText(activeLine).slice(0, 120),
    };
  } catch {
    return null;
  }
}

export function buildCapsule(payload = {}) {
  const rawCwd = typeof payload?.cwd === 'string' && payload.cwd.trim() ? payload.cwd.trim() : process.cwd();
  const cwd = path.resolve(rawCwd);
  const trigger = sanitizeText(payload?.trigger || payload?.reason || 'auto').slice(0, 32);
  const lines = [
    '<precompact-state-capsule>',
    `Preserve exact working state across compaction (read-only snapshot; trigger=${trigger}):`,
  ];

  const cp = readCheckpointForCwd(cwd, payload?.checkpointDir || DEFAULT_CHECKPOINT_DIR);
  if (cp) {
    lines.push(`- Checkpoint: ${sanitizeText(cp.task_ref)} | Step ${Number(cp.current_step)}/${Number(cp.total_steps)} (${sanitizeText(cp.status)})`);
    if (cp.goal) lines.push(`- Goal: ${sanitizeText(cp.goal).slice(0, 120)}`);
    if (cp.next_step) lines.push(`- Next: ${sanitizeText(cp.next_step).slice(0, 120)}`);
  }

  const git = readGitSnapshot(cwd);
  if (git) {
    lines.push(`- Repo: ${git.repo} | Branch: ${git.branch} | Dirty files: ${git.dirtyCount}`);
    if (git.sampleFiles.length) {
      lines.push(`- Changed sample: ${git.sampleFiles.join(', ')}`);
    }
  } else {
    lines.push(`- Workspace: ${SENSITIVE_PATH_RE.test(cwd) ? '[redacted-path]' : sanitizeText(path.basename(cwd)) || 'unknown'} (non-git)`);
  }

  if (!cp) {
    const plan = readBoundedPlanSummary(cwd);
    if (plan?.goal) lines.push(`- Plan goal: ${plan.goal}`);
    if (plan?.active) lines.push(`- Active step: ${plan.active}`);
  }

  const markers = readTaskMarkers(cwd);
  for (const m of markers) {
    lines.push(`- Task marker ${m}`);
  }

  lines.push('- Reminder: keep verified file paths, open blockers, and next concrete step in compacted summary; never store secrets or PHI.');
  lines.push('</precompact-state-capsule>');

  let text = sanitizeText(lines.join('\n').replace(/\n/g, ' || ')).replace(/ \|\| /g, '\n');
  if (text.length > MAX_CAPSULE_CHARS) {
    const suffix = '\n</precompact-state-capsule>';
    text = text.slice(0, MAX_CAPSULE_CHARS - suffix.length - 3) + '...' + suffix;
  }
  return text;
}

function writeAtomic(filePath, content) {
  fs.mkdirSync(path.dirname(filePath), { recursive: true });
  const tmp = `${filePath}.${process.pid}.tmp`;
  fs.writeFileSync(tmp, content, 'utf8');
  fs.renameSync(tmp, filePath);
}

export function handleHookPayload(raw, { host = 'claude', stateDir = null } = {}) {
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

  if (host === 'antigravity') {
    const artDir = stateDir || payload.artifactDirectoryPath || payload.cwd || process.cwd();
    const stateFile = path.join(artDir, 'scratch', '.hook_state.json');
    const capsuleFile = path.join(artDir, 'scratch', '.precompact-capsule.txt');
    const steps = Number(payload.initialNumSteps || 0);
    const bucket = Math.floor(steps / 40);
    let prev = { lastBucket: -1 };
    try { prev = JSON.parse(fs.readFileSync(stateFile, 'utf8')); } catch {}
    writeAtomic(capsuleFile, capsule);
    if (bucket <= Number(prev.lastBucket ?? -1) && !payload.force) {
      return {};
    }
    writeAtomic(stateFile, JSON.stringify({ lastBucket: bucket, steps, updatedAt: new Date().toISOString() }));
    return { injectSteps: [{ systemMessage: { systemMessage: capsule } }] };
  }

  if (host === 'gemini-precompress') {
    const artDir = stateDir || payload.cwd || process.cwd();
    const capsuleFile = path.join(artDir, 'scratch', '.precompact-capsule.txt');
    writeAtomic(capsuleFile, capsule);
    return { systemMessage: capsule };
  }

  if (host === 'gemini-resume') {
    const artDir = stateDir || payload.cwd || process.cwd();
    const capsuleFile = path.join(artDir, 'scratch', '.precompact-capsule.txt');
    const consumedMarker = path.join(artDir, 'scratch', '.precompact-capsule.consumed');
    if (fs.existsSync(capsuleFile) && !fs.existsSync(consumedMarker)) {
      const saved = sanitizeText(fs.readFileSync(capsuleFile, 'utf8')).slice(0, MAX_CAPSULE_CHARS);
      writeAtomic(consumedMarker, new Date().toISOString());
      return { hookSpecificOutput: { hookEventName: 'SessionStart', additionalContext: saved } };
    }
    return { hookSpecificOutput: { hookEventName: 'SessionStart', additionalContext: capsule } };
  }

  return { hookSpecificOutput: { hookEventName: 'PreCompact', additionalContext: capsule } };
}

export function preCompactOutput(raw) {
  return handleHookPayload(raw, { host: 'claude' });
}

if (process.argv[1] && import.meta.url.toLowerCase() === pathToFileURL(process.argv[1]).href.toLowerCase()) {
  try {
    const args = process.argv.slice(2);
    let host = 'claude';
    let stateDir = null;
    for (let i = 0; i < args.length; i++) {
      if (args[i] === '--host' && args[i + 1]) host = args[++i];
      else if (args[i] === '--state-dir' && args[i + 1]) stateDir = args[++i];
    }
    const raw = fs.readFileSync(0, 'utf8');
    const out = handleHookPayload(raw, { host, stateDir });
    if (out) process.stdout.write(JSON.stringify(out) + '\n');
  } catch {
    // Never block compaction on advisory snapshot failure.
  }
}
