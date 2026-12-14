/**
 * Names-only file index for search_everywhere (Josh, 14 Dec 2026: "OneDrive kept but fast", PC files the same).
 *
 * A background pass walks each indexed folder every 10 minutes (name_index_refresh_ms) and writes the file names and
 * paths, never contents, to one JSON file per source under %LOCALAPPDATA%\search-everywhere\. A search then reads that
 * list from memory, so it answers in milliseconds instead of starting PowerShell and Windows Search (11 to 20 s on a
 * busy PC, 13 Dec 2026).
 *
 * Safety: excluded paths (secrets, clinical folders, PsychSift copies) are never written to the index, and core drops
 * them again on every search. Build folders (node_modules, .git and the like) and hidden folders are skipped. A pass
 * stops at name_index_max_entries or name_index_max_walk_ms, whichever is first, and yields between folders so the PC
 * is not held up. Each root gets an equal share of that budget. Only one process builds a given index at a time (a lock
 * file), and a process skips its own pass when the file on disk is already fresh, so they share one walk.
 */
import { existsSync, mkdirSync, statSync, openSync, closeSync, unlinkSync } from 'node:fs';
import { opendir, readFile, rename, stat, writeFile } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { EXCLUSIONS, isExcludedPath } from './core.mjs';

const SKIP_DIRS = new Set((EXCLUSIONS.name_index_skip_dirs || []).map(s => s.toLowerCase()));
const REFRESH_MS = EXCLUSIONS.name_index_refresh_ms || 600_000;
// An index older than this is still used (stale names beat a 20 s search) but a rebuild is started.
const MAX_AGE_MS = EXCLUSIONS.name_index_max_age_ms || 3 * 3_600_000;

export function defaultIndexDir() {
  return path.join(process.env.LOCALAPPDATA || path.join(os.homedir(), 'AppData', 'Local'), 'search-everywhere');
}

const tick = () => new Promise(r => setImmediate(r));

/**
 * Walks roots for file names only. Returns { files: [[name, fullPath]], complete, entries }. Never opens a file. Each
 * root gets an equal share of the entry and time budget, so one huge folder cannot starve the others.
 */
export async function walkNames(roots, { maxEntries = EXCLUSIONS.name_index_max_entries || 400_000, maxWalkMs = EXCLUSIONS.name_index_max_walk_ms || 120_000 } = {}) {
  const files = [];
  let entries = 0;
  let complete = true;
  const share = Math.max(1, roots.length);
  for (const root of roots) {
    const stop = Date.now() + maxWalkMs / share;
    const cap = entries + Math.floor(maxEntries / share);
    const stack = [root];
    while (stack.length) {
      if (entries >= cap || Date.now() > stop) { complete = false; break; }
      const dir = stack.pop();
      if (isExcludedPath(dir)) continue;
      let handle;
      try { handle = await opendir(dir); } catch { continue; }
      try {
        for await (const e of handle) {
          entries += 1;
          // Budgets are checked per entry too, so one huge flat folder cannot run past them.
          if (entries > cap || (entries % 1000 === 0 && Date.now() > stop)) { complete = false; stack.length = 0; break; }
          if (e.name.startsWith('.') || e.name.startsWith('~$')) continue;
          const full = path.join(dir, e.name);
          if (e.isDirectory()) {
            if (!SKIP_DIRS.has(e.name.toLowerCase())) stack.push(full);
          } else if (e.isFile() && !isExcludedPath(full)) {
            files.push([e.name, full]);
          }
        }
      } catch { /* folder vanished or access denied part way: keep what was read */ }
      await tick();
    }
  }
  return { files, complete, entries };
}

/**
 * One names-only index for one source. roots: folders to walk. Call search() from the adapter; it starts the
 * background refresher on first use.
 */
export function makeNameIndex(source, roots, { dir = defaultIndexDir(), refreshMs = REFRESH_MS, walk = walkNames, now = () => Date.now() } = {}) {
  const file = path.join(dir, `name-index-${source}.json`);
  const lock = `${file}.lock`;
  let mem = null; // { builtAt, files, mtimeMs }
  let building = null;
  let timer = null;

  // Reads the index file only when it changed since the last read.
  async function load() {
    try {
      const st = await stat(file);
      if (mem && mem.mtimeMs === st.mtimeMs) return mem;
      const data = JSON.parse(await readFile(file, 'utf8'));
      if (!data || !Array.isArray(data.files)) return mem;
      mem = { builtAt: Number(data.built_at) || st.mtimeMs, files: data.files, complete: data.complete !== false, mtimeMs: st.mtimeMs };
    } catch { /* no index yet */ }
    return mem;
  }

  function takeLock() {
    try {
      mkdirSync(dir, { recursive: true });
      // A lock left by a crashed build is ignored after 15 minutes.
      if (existsSync(lock) && now() - statSync(lock).mtimeMs > 15 * 60_000) unlinkSync(lock);
      closeSync(openSync(lock, 'wx'));
      return true;
    } catch { return false; }
  }

  // Rebuilds only when the file on disk is older than refreshMs, so several processes share one walk per 10 minutes.
  async function rebuild({ force = false } = {}) {
    if (building) return building;
    building = (async () => {
      const cur = await load();
      if (!force && cur && now() - cur.builtAt < refreshMs) return cur;
      if (!takeLock()) return cur;
      try {
        const live = roots.filter(r => existsSync(r));
        const { files, complete, entries } = await walk(live);
        const tmp = `${file}.${process.pid}.tmp`;
        await writeFile(tmp, JSON.stringify({ source, built_at: now(), complete, entries, roots: live.length, files }));
        await rename(tmp, file);
        return load();
      } finally {
        try { unlinkSync(lock); } catch {}
      }
    })().finally(() => { building = null; });
    return building;
  }

  function start() {
    if (timer) return;
    timer = setInterval(() => { rebuild().catch(() => {}); }, refreshMs);
    timer.unref?.();
  }

  /**
   * Returns matching { title, path, date? } items, or null when no usable index exists yet (caller falls back). A
   * name or a folder in the path may match; names that match every word come first, then shorter names.
   */
  async function search({ query, limit }) {
    start();
    const idx = await load();
    const age = idx ? now() - idx.builtAt : Infinity;
    if (!idx || age > refreshMs) rebuild().catch(() => {});
    if (!idx || age > MAX_AGE_MS) return null;
    const terms = String(query).toLowerCase().split(/\s+/).filter(Boolean);
    if (!terms.length) return [];
    const hits = [];
    for (const [name, full] of idx.files) {
      const lower = name.toLowerCase();
      if (terms.every(t => lower.includes(t))) hits.push({ title: name, path: full, rank: 0 });
      else if (terms.every(t => full.toLowerCase().includes(t))) hits.push({ title: name, path: full, rank: 1 });
      if (hits.length >= 2000) break;
    }
    hits.sort((a, b) => a.rank - b.rank || a.title.length - b.title.length);
    const top = hits.slice(0, limit).map(({ title, path: p }) => ({ title, path: p }));
    // Dates come from a stat of the few hits only (a stat never downloads a OneDrive placeholder).
    await Promise.all(top.map(async h => { try { h.date = new Date((await stat(h.path)).mtimeMs).toISOString(); } catch {} }));
    return top;
  }

  return { search, rebuild, load, file, stop: () => { clearInterval(timer); timer = null; } };
}
