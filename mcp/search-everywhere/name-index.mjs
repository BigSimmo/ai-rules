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
 * runs for at most name_index_max_walk_ms and yields between folders so the PC is not held up; an unfinished walk is
 * saved (name-index-<source>.partial.json) and carried on 30 seconds later until it ends, so big folders are covered
 * in full over a few passes. A walk stops for good at name_index_max_entries. Each root gets an equal share of both
 * budgets. Only one process builds a given index at a time (a lock file), and a process skips its own pass when the
 * file on disk is already fresh, so they share one walk.
 */
import { existsSync, mkdirSync, statSync, openSync, closeSync, unlinkSync } from 'node:fs';
import { readdir, readFile, rename, stat, writeFile } from 'node:fs/promises';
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
 * Walks roots for file names only. Never opens a file. Returns { files: [[name, fullPath]], complete, capped, entries,
 * pending, rootEntries }.
 *
 * Each root gets an equal share of the time budget of this pass and of the entry cap of the whole walk, so one huge
 * folder cannot starve the others. A pass that runs out of time returns the folders it has not read yet in pending;
 * pass that back as resume and the next pass carries on where this one stopped (14 Dec 2026: a single 2-minute pass
 * read only about a third of OneDrive on the busy PC, and always the same third). capped means a root hit the entry
 * cap: the walk is over and the index is knowingly incomplete.
 */
export async function walkNames(roots, { maxEntries = EXCLUSIONS.name_index_max_entries || 400_000, maxWalkMs = EXCLUSIONS.name_index_max_walk_ms || 120_000, resume = null } = {}) {
  const files = [];
  const rootCap = Math.floor(maxEntries / Math.max(1, roots.length));
  const stacks = roots.map(r => (resume && Array.isArray(resume.pending?.[r]) ? resume.pending[r].filter(d => !isExcludedPath(d)) : [r]));
  const rootEntries = roots.map(r => Number(resume?.rootEntries?.[r]) || 0);
  let capped = Boolean(resume?.capped);
  const share = Math.max(1, stacks.filter(s => s.length).length);
  for (let i = 0; i < roots.length; i += 1) {
    const stack = stacks[i];
    const stop = Date.now() + maxWalkMs / share;
    while (stack.length) {
      // Out of time: the folders left in stack are handed back as pending for the next pass.
      if (Date.now() > stop) break;
      const dir = stack.pop();
      if (isExcludedPath(dir)) continue;
      let list;
      // One directory read per folder (readdir): faster than iterating opendir on OneDrive (14 Dec 2026).
      try { list = await readdir(dir, { withFileTypes: true }); } catch { continue; }
      for (const e of list) {
        rootEntries[i] += 1;
        if (rootEntries[i] > rootCap) { capped = true; stack.length = 0; break; }
        if (e.name.startsWith('.') || e.name.startsWith('~$')) continue;
        const full = path.join(dir, e.name);
        if (e.isDirectory()) {
          // Excluded folders are never queued, so they can't reach a saved checkpoint (Codex review, PR 424).
          if (!SKIP_DIRS.has(e.name.toLowerCase()) && !isExcludedPath(full)) stack.push(full);
        } else if (e.isFile() && !isExcludedPath(full)) {
          files.push([e.name, full]);
        }
      }
      await tick();
    }
  }
  const done = stacks.every(s => !s.length);
  return {
    files,
    complete: done && !capped,
    capped,
    entries: rootEntries.reduce((a, b) => a + b, 0),
    pending: done ? null : Object.fromEntries(roots.map((r, i) => [r, stacks[i]])),
    rootEntries: Object.fromEntries(roots.map((r, i) => [r, rootEntries[i]])),
  };
}

// The index file stores each folder once and each file as [name, folder number], so paths are not repeated: about a
// third of the size, in memory too (the Codex hub runs with a 96 MB heap). Older files with [name, fullPath] still load.
function pack(files) {
  const dirs = [];
  const at = new Map();
  const out = files.map(([name, full]) => {
    const d = path.dirname(full);
    let n = at.get(d);
    if (n === undefined) { n = dirs.length; dirs.push(d); at.set(d, n); }
    return [name, n];
  });
  return { dirs, files: out };
}

/**
 * One names-only index for one source. roots: folders to walk. Call search() from the adapter; it starts the
 * background refresher on first use.
 */
export function makeNameIndex(source, roots, { dir = defaultIndexDir(), refreshMs = REFRESH_MS, continueMs = 30_000, walk = walkNames, now = () => Date.now() } = {}) {
  const file = path.join(dir, `name-index-${source}.json`);
  const partialFile = path.join(dir, `name-index-${source}.partial.json`);
  const lock = `${file}.lock`;
  let mem = null; // { builtAt, dirs, files, complete, mtimeMs }
  let building = null;
  let timer = null;
  let follow = null;

  // Reads the index file only when it changed since the last read.
  async function load() {
    try {
      const st = await stat(file);
      if (mem && mem.mtimeMs === st.mtimeMs) return mem;
      const data = JSON.parse(await readFile(file, 'utf8'));
      if (!data || !Array.isArray(data.files)) return mem;
      mem = { builtAt: Number(data.built_at) || st.mtimeMs, dirs: Array.isArray(data.dirs) ? data.dirs : null, files: data.files, complete: data.complete !== false, mtimeMs: st.mtimeMs };
    } catch { /* no index yet */ }
    return mem;
  }

  async function readPartial(live) {
    try {
      const p = JSON.parse(await readFile(partialFile, 'utf8'));
      const same = p && p.pending && JSON.stringify(Object.keys(p.pending).sort()) === JSON.stringify([...live].sort());
      // A walk left unfinished for longer than the trust window is started again, not carried on.
      if (!same || now() - Number(p.started_at) > MAX_AGE_MS || !Array.isArray(p.files) || !Array.isArray(p.dirs)) return null;
      // Files read by earlier passes are checked again, in case the exclusion list changed in between.
      p.files = p.files.map(([name, d]) => [name, path.join(p.dirs[d], name)]).filter(([, full]) => !isExcludedPath(full));
      return p;
    } catch { return null; }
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

  async function writeJson(target, obj) {
    const tmp = `${target}.${process.pid}.tmp`;
    await writeFile(tmp, JSON.stringify(obj));
    await rename(tmp, target);
  }

  // Rebuilds only when the file on disk is older than refreshMs, so several processes share one walk per 10 minutes.
  // An unfinished walk (a .partial.json file) is carried on by the next pass, 30 seconds later, whatever the age.
  async function rebuild({ force = false } = {}) {
    if (building) return building;
    building = (async () => {
      const cur = await load();
      if (!force && cur && now() - cur.builtAt < refreshMs && !existsSync(partialFile)) return cur;
      if (!takeLock()) return cur;
      let more = false;
      try {
        // Another process may have finished a walk while this one waited: check again under the lock.
        const again = await load();
        if (!force && again && now() - again.builtAt < refreshMs && !existsSync(partialFile)) return again;
        // An unfinished walk waits continueMs between passes, whoever asks (Codex review, PR 424).
        if (!force && existsSync(partialFile) && !partialDue()) return again;
        const live = roots.filter(r => existsSync(r));
        const resume = force ? null : await readPartial(live);
        const r = await walk(live, resume ? { resume } : undefined);
        const files = resume ? resume.files.concat(r.files) : r.files;
        if (r.pending) {
          more = true;
          const packed = pack(files);
          await writeJson(partialFile, { source, started_at: resume ? resume.started_at : now(), capped: r.capped, pending: r.pending, rootEntries: r.rootEntries, ...packed });
          // Until the first full walk ends, what has been read so far is better than nothing. A finished index
          // already on disk keeps answering until the new walk ends.
          if (!cur || !cur.complete) await writeJson(file, { source, built_at: now(), complete: false, entries: r.entries, roots: live.length, ...packed });
        } else {
          await writeJson(file, { source, built_at: now(), complete: Boolean(r.complete), entries: r.entries, roots: live.length, ...pack(files) });
          try { unlinkSync(partialFile); } catch {}
        }
        return load();
      } finally {
        try { unlinkSync(lock); } catch {}
        if (more && timer && !follow) {
          follow = setTimeout(() => { follow = null; rebuild().catch(() => {}); }, continueMs);
          follow.unref?.();
        }
      }
    })().finally(() => { building = null; });
    return building;
  }

  // An unfinished walk is due again only continueMs after its last pass, so searches cannot run passes back to back.
  function partialDue() {
    // File times are wall-clock times, so this compares with the real clock.
    try { return Date.now() - statSync(partialFile).mtimeMs >= continueMs; } catch { return false; }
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
    if (!idx || age > refreshMs || partialDue()) rebuild().catch(() => {});
    if (!idx || age > MAX_AGE_MS) return null;
    const terms = String(query).toLowerCase().split(/\s+/).filter(Boolean);
    if (!terms.length) return [];
    const { dirs } = idx;
    const fullOf = dirs ? ([name, d]) => path.join(dirs[d], name) : ([, full]) => full;
    // Folder names are lower-cased once per search, not once per file.
    const dirLower = dirs ? dirs.map(d => d.toLowerCase()) : null;
    const hits = [];
    for (const entry of idx.files) {
      const lower = entry[0].toLowerCase();
      if (terms.every(t => lower.includes(t))) hits.push({ title: entry[0], path: fullOf(entry), rank: 0 });
      else {
        const where = dirLower ? dirLower[entry[1]] : String(entry[1]).toLowerCase();
        if (terms.every(t => lower.includes(t) || where.includes(t))) hits.push({ title: entry[0], path: fullOf(entry), rank: 1 });
      }
      if (hits.length >= 2000) break;
    }
    hits.sort((a, b) => a.rank - b.rank || a.title.length - b.title.length);
    const top = hits.slice(0, limit).map(({ title, path: p }) => ({ title, path: p }));
    // Dates come from a stat of the few hits only (a stat never downloads a OneDrive placeholder).
    await Promise.all(top.map(async h => { try { h.date = new Date((await stat(h.path)).mtimeMs).toISOString(); } catch {} }));
    return top;
  }

  return {
    search, rebuild, load, file,
    stop: () => { clearInterval(timer); timer = null; clearTimeout(follow); follow = null; },
  };
}
