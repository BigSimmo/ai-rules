// What a command line really runs, and where (23 Dec 2026). A guard that only reads the text of a command misses two
// things: a delete that sits inside a script file (`bash wipe.sh`, `npm run clean`, a here-document written then run),
// and a delete of "everything here" (`rm -rf *`) when "here" is the top of a drive or the home folder.
//
// This module follows the working folder step by step and reads the local scripts a command would start, inside fixed
// size, depth, count and time limits. It runs nothing and holds no delete rules of its own: every step is handed back
// as one plain line with the folder written in, and the caller's own rule decides.
//
//   findPermanentWipe(command, { shell, cwd, isPermanentWipe: (text, shell) => reason | null })
//
// The limits are counts, so the answer does not depend on how fast the computer is; the time limit is only a backstop. When
// a limit is reached the rest is handed as raw text to the caller's `unscannedWipe(text, kind)`, never dropped in silence.
//
// A script that is missing, unreadable or named by a variable gives no finding. A script this same command
// writes is read from the command itself; when its text cannot be seen (a download) it is listed in `unseen`.
import { closeSync, openSync, readSync, statSync } from 'node:fs';
import { homedir, tmpdir } from 'node:os';

export const LIMITS = Object.freeze({ scripts: 30, depth: 4, fileBytes: 256 * 1024, totalBytes: 1024 * 1024, nesting: 6, steps: 20_000, work: 3_000_000, rawBytes: 8 * 1024 * 1024, ms: 1500 });

/** Cheap first look: could this text start a script, or delete relative to a folder? It decides nothing. */
export const mayNeedContext = text => /(?:^|[^\w-])(?:bash|sh|zsh|dash|ksh|source|pwsh|powershell|cmd|call|start|python[\d.]*|py|node|deno|bun|tsx|ts-node|perl|ruby|npm|pnpm|yarn|psql|mysql|mariadb|sqlcmd|wrangler|diskpart|iex|invoke-expression|eval|rsync)(?:\.exe)?(?![\w-])|\.(?:sh|bash|ps1|psm1|bat|cmd|py|[cm]?[jt]s|pl|rb|sql)(?!\w)|(?:^|[\s;&|("'])\.{0,2}[\\/][\w.-]|(?:^|[\s;&|("'=]|\\n)(?:\.(?=\s)|rm|rmdir|rd|ri|del|erase|remove-item|find|rimraf|robocopy|format)(?![\w-])/i.test(text);

/** Up to `max` bytes of an ordinary local file, or null. Never a network share, device or pipe. */
export function readLocalFile(file, max = LIMITS.fileBytes) {
  let p = String(file), fd;
  if (/^[\\/]{2}/.test(p) || p.includes('\0')) return null;
  if (process.platform === 'win32') p = p.replace(/^\/tmp(?=\/)/, () => tmpdir()).replace(/^\/(?:mnt\/|cygdrive\/)?([a-z])(?=\/)/i, '$1:');
  try {
    if (!statSync(p).isFile()) return null;
    fd = openSync(p, 'r');
    const buffer = Buffer.alloc(max), size = readSync(fd, buffer, 0, max, 0), bytes = buffer.subarray(0, size);
    if (bytes[0] === 0xff && bytes[1] === 0xfe) return bytes.toString('utf16le').slice(1);
    return bytes.includes(0) ? null : bytes.toString('utf8').replace(/^\uFEFF/, '');
  } catch { return null; } finally { if (fd !== undefined) try { closeSync(fd); } catch {} }
}

// ---- Paths ------------------------------------------------------------------------------------------------
const fwd = value => String(value).replace(/\\+/g, '/');
const HOME_WORD = /^(?:~|\$HOME|\$env:(?:USERPROFILE|HOME)|%(?:USERPROFILE|HOME)%|\$env:HOMEDRIVE\$env:HOMEPATH|%HOMEDRIVE%%HOMEPATH%)(?=$|\/)/i;
const DRIVE_WORD = /^(?:\$env:(?:SystemDrive|HOMEDRIVE)|%(?:SystemDrive|HOMEDRIVE)%)(?=$|\/)/i;
const isAbsolute = p => /^(?:[A-Za-z]:(?:\/|$)|\/)/.test(p);
const unknownPart = p => /[$%`\u0002]/.test(p);

/** An absolute forward-slash path, or null when the folder or the value is not known. */
export function resolveFolder(value, cwd, home = homedir(), shell = 'bash') {
  let p = fwd(value).trim().replace(HOME_WORD, () => (home ? fwd(home).replace(/\/$/, '') : '$HOME')).replace(DRIVE_WORD, 'C:');
  if (!p || unknownPart(p) || /^~[a-z_]/i.test(p) || /^(?:[\w.]+\/)?FileSystem::/i.test(p) || /^\/\//.test(fwd(value).trim())) return null;
  if (/^[A-Za-z]:(?!\/)/.test(p)) p = `${p.slice(0, 2)}/${p.slice(2)}`;
  if (shell !== 'bash' && p.startsWith('/') && /^[A-Za-z]:/.test(cwd ?? '')) p = cwd.slice(0, 2) + p;
  if (!isAbsolute(p)) { if (!cwd) return null; p = `${cwd}/${p}`; }
  const drive = /^[A-Za-z]:/.exec(p)?.[0] ?? '', out = [];
  for (const part of p.slice(drive.length).split('/')) {
    if (part === '..') out.pop(); else if (part && part !== '.') out.push(part);
  }
  return `${drive}/${out.join('/')}`;
}
const folderOf = p => { const cut = p.replace(/\/[^/]*$/, ''); return /^(?:[A-Za-z]:)?$/.test(cut) ? `${cut}/` : cut; };

// ---- Reading a shell text ---------------------------------------------------------------------------------
// Variables are kept as \u0002name\u0003 until the step that uses them, because their value depends on the order.
const ref = name => `\u0002${name}\u0003`;

/** The index of the bracket that closes the one at `i`, skipping quotes and here-documents, or -1. */
function closing(text, i, shell, work, depth = 0) {
  if (depth > 40) return -1;
  const open = text[i], close = open === '(' ? ')' : '}', escape = shell === 'powershell' ? '`' : shell === 'cmd' ? '^' : '\\';
  let level = 0, quote = '';
  const docs = [], limit = Math.min(text.length, i + 60_000);
  for (let k = i; k < limit; k++) {
    if (work.spend()) return -1;
    const c = text[k];
    if (c === escape && quote !== "'") { k++; continue; }
    if (quote) {
      if (c === quote) quote = '';
      else if (quote === '"' && c === '$' && text[k + 1] === '(' && shell !== 'cmd') { const end = closing(text, k + 1, shell, work, depth + 1); if (end < 0) return -1; k = end; }
      continue;
    }
    if (c === '"' || (c === "'" && shell !== 'cmd')) { quote = c; continue; }
    if (c === '#' && /\s/.test(text[k - 1] ?? ' ') && shell !== 'cmd') { while (k + 1 < limit && text[k + 1] !== '\n') k++; continue; }
    if (shell === 'bash' && c === '<' && text[k + 1] === '<' && text[k + 2] !== '<' && open === '(' && text[i + 1] !== '(') {
      const m = /^<<(-?)\s*(["']?)([\w.-]+)\2/.exec(text.slice(k, k + 80));
      if (m) { docs.push(m[3]); k += m[0].length - 1; }
      continue;
    }
    if (c === '\n' && docs.length) {
      for (const word of docs.splice(0)) { const end = bodyEnd(text, k + 1, word); if (!end) return -1; k = end.next - 1; }
      continue;
    }
    if (c === open) level++; else if (c === close && --level === 0) return k;
  }
  return -1;
}
/** Where a here-document that starts at `from` ends: the line that is only its word, or its word then a bracket. */
function bodyEnd(text, from, word) {
  for (let at = from; at <= text.length;) {
    let end = text.indexOf('\n', at); if (end < 0) end = text.length;
    const line = text.slice(at, end), bare = line.replace(/^\t+|\r$/g, '');
    if (bare === word) return { stop: at, next: Math.min(end + 1, text.length) };
    if (bare.startsWith(`${word})`)) return { stop: at, next: at + line.indexOf(word) + word.length };
    at = end + 1;
  }
  return null;
}

const PS_BLOCK_STAGE = /^(?:%|foreach-object|where-object|where|\?|invoke-command|icm|start-job)$/i;

/**
 * Split a text into pipelines. Returns items: { open, scope } / { close } around grouped commands, and
 * { stages, joiner } where a stage has words, redirections, a here-document and nested command texts.
 */
function parse(text, shell, work) {
  const items = [], opened = [], bodies = [], ps = shell === 'powershell', cmd = shell === 'cmd', bash = !ps && !cmd;
  const escape = ps ? '`' : cmd ? '^' : '\\';
  let stages = [], stage, word = null, joiner = ';', pendingFunction = '', pos = 0, began = 0, waiting = [], redirect = null;
  const newStage = () => { stage = { words: [], redirects: [], here: null, subs: [], blocks: [] }; };
  newStage();
  const addSub = (inner, quoted = false) => { stage.subs.push(inner); add('$()', quoted); word.sub = stage.subs.length - 1; };
  const add = (value, quoted = false) => { word ??= { v: '', glob: false, quoted: false }; word.v += value; if (quoted) word.quoted = true; else if (value.includes('*')) word.glob = true; };
  const endWord = () => {
    if (!word) return;
    if (redirect === '<<<') { stage.here = word.v; redirect = null; } else if (redirect) { stage.redirects.push({ op: redirect, word }); redirect = null; } else if (stage.words.length < 20_000) stage.words.push(word);
    word = null;
  };
  const endStage = () => { endWord(); if (stage.words.length || stage.here !== null || stage.subs.length || stage.redirects.length) stages.push(stage); newStage(); };
  const endPipe = (next, at = pos) => { endStage(); if (stages.length) items.push({ stages, joiner, at: began }); began = at; stages = []; joiner = next; };
  const variable = i => { // at `$`: [marker, next index] or null
    const rest = text.slice(i, i + 200);
    let m = /^\$(?:(env:\w+)|\{(\w+)\}|(\w+))/i.exec(rest);
    if (m) return [ref((m[1] ?? m[2] ?? m[3])), i + m[0].length];
    if (rest[1] === '{') { // ${name#"${other}"} and the like: the value is not known
      let level = 0;
      for (let k = i + 1; k < Math.min(text.length, i + 2000); k++) {
        if (work.spend()) return null;
        if (text[k] === '\\') k++; else if (text[k] === '{' && text[k - 1] === '$') level++; else if (text[k] === '}' && --level === 0) return ['$_opaque', k + 1];
      }
    }
    return null;
  };
  for (let i = 0; i < text.length;) {
    if (work.spend()) return items;
    pos = i;
    const c = text[i];
    if (c === escape) {
      const next = text[i + 1] ?? '';
      if (next === '\n' || (next === '\r' && text[i + 2] === '\n')) { i += next === '\r' ? 3 : 2; continue; }
      if (bash && /[A-Za-z0-9]/.test(next)) { add(c); i++; continue; } // D:\Work stays readable
      add(next, true); i += 2; continue;
    }
    if (ps && c === '@' && /^@["']\r?\n/.test(text.slice(i, i + 4))) {
      const end = text.indexOf(`\n${text[i + 1]}@`, i + 2); if (end < 0) return items;
      add(text.slice(text.indexOf('\n', i) + 1, Math.max(end, 0)), true); i = end + 3; continue;
    }
    if (c === "'" && !cmd) {
      let end = text.indexOf("'", i + 1);
      while (ps && end > 0 && text[end + 1] === "'") end = text.indexOf("'", end + 2);
      if (end < 0) { endPipe(';'); return items; }
      add(text.slice(i + 1, end).replace(ps ? /''/g : /$^/, "'"), true); i = end + 1; continue;
    }
    if (c === '"') {
      add('', true); let k = i + 1;
      for (; k < text.length && text[k] !== '"'; ) {
        const d = text[k];
        if (cmd && d === '\n') break;
        if (d === escape && !cmd) { if (bash && !/[$`"\\\n]/.test(text[k + 1] ?? '')) add(d, true); if (text[k + 1] !== '\n') add(text[k + 1] ?? '', true); k += 2; continue; }
        if (d === '$' && text[k + 1] === '(' && !cmd) {
          const end = closing(text, k + 1, shell, work); if (end < 0) return items;
          addSub(text.slice(k + 2, end), true); k = end + 1; continue;
        }
        if (d === '`' && bash) { const end = text.indexOf('`', k + 1); if (end < 0) return items; addSub(text.slice(k + 1, end), true); k = end + 1; continue; }
        if (d === '$' && !cmd) { const v = variable(k); if (v) { add(v[0], true); k = v[1]; continue; } }
        const run = /^[^"$`\\%!\n]+/.exec(text.slice(k, k + 256))?.[0];
        if (run) { add(run, true); k += run.length; continue; }
        if (cmd) { const v = cmdVariable(text, k); if (v) { add(v[0], true); k = v[1]; continue; } }
        add(d, true); k++;
      }
      i = k + 1; continue;
    }
    if (c === '$' && !cmd) {
      if (text[i + 1] === '(') {
        const end = closing(text, i + 1, shell, work); if (end < 0) return items;
        if (bash && text[i + 2] === '(') add('0'); else addSub(text.slice(i + 2, end));
        i = end + 1; continue;
      }
      if (bash && text[i + 1] === "'") { i++; continue; }
      const v = variable(i); if (v) { add(v[0]); i = v[1]; continue; }
    }
    if (cmd && (c === '%' || c === '!')) { const v = cmdVariable(text, i); if (v) { add(v[0]); i = v[1]; continue; } }
    if (c === '`' && bash) { const end = text.indexOf('`', i + 1); if (end < 0) return items; addSub(text.slice(i + 1, end)); i = end + 1; continue; }
    if (c === '#' && !cmd && !word) { while (i < text.length && text[i] !== '\n') i++; continue; }
    if (ps && c === '<' && text[i + 1] === '#') { const end = text.indexOf('#>', i); i = end < 0 ? text.length : end + 2; continue; }
    if (c === '\n') {
      const piped = !word && !stage.words.length && stages.length && joiner !== '\n' && lastBefore(text, i) === '|';
      if (!piped) endPipe(';');
      i++;
      for (const doc of waiting) {
        const end = bodyEnd(text, i, doc.word); if (!end) return items;
        doc.stage.here = text.slice(i, end.stop); doc.stage.hereLive = !doc.quoted; i = end.next;
      }
      waiting = []; continue;
    }
    if (/\s/.test(c)) { endWord(); i++; continue; }
    if (c === '<' && bash && text[i + 1] === '<') {
      if (text[i + 2] === '<') { endWord(); redirect = '<<<'; i += 3; continue; }
      const m = /^<<(-?)\s*(["'\\]?)([\w.-]+)\2/.exec(text.slice(i, i + 80));
      if (!m) return items;
      endWord(); waiting.push({ stage, word: m[3], quoted: !!m[2] }); i += m[0].length; continue;
    }
    if (c === '>' || c === '<') {
      if (word && /^(?:\d|\*)$/.test(word.v)) word = null;
      endWord();
      if (text[i + 1] === '(') { const end = closing(text, i + 1, shell, work); if (end < 0) return items; stage.subs.push(text.slice(i + 2, end)); add('$()'); i = end + 1; continue; }
      const op = /^(?:>>?\|?|<)/.exec(text.slice(i, i + 3))[0]; i += op.length;
      const dup = /^&(?:\d|-)?/.exec(text.slice(i, i + 2)); if (dup) { i += dup[0].length; if (dup[0] !== '&') continue; }
      redirect = op.replace('|', ''); continue;
    }
    if (c === '&' && text[i + 1] === '>') { endWord(); i++; continue; }
    if (ps && c === '&' && text[i + 1] !== '&' && !word && !stage.words.length) { i++; continue; } // the call operator
    if (c === '|' || c === ';' || c === '&') {
      if (c === ';' && cmd) { add(c); i++; continue; }
      if (c === '|' && text[i + 1] !== '|') { endStage(); i += text[i + 1] === '&' ? 2 : 1; continue; }
      const twice = text[i + 1] === c; endPipe(twice ? c + c : c); i += twice ? 2 : 1; continue;
    }
    if (ps && c === ',') { endWord(); i++; continue; }
    if (c === '(') {
      if (bash && word && /^\(\s*\)/.test(text.slice(i, i + 8))) { pendingFunction = word.v; i = text.indexOf(')', i) + 1; endPipe(';'); continue; }
      if (bash && !word && !stage.words.length) { endPipe(joiner); items.push({ open: true, scope: true }); opened.push('('); i++; continue; }
      if (!cmd) {
        const end = closing(text, i, shell, work); if (end < 0) { endPipe(';'); i++; continue; }
        const inner = text.slice(i + 1, end), literal = ps && /^\s*(?:(?:'[^'\n]*'|"[^"$`\n]*")\s*,?\s*)+$/.test(inner);
        if (ps && word && /\]::(?:Delete|DeleteDirectory)$/i.test(word.v)) { stage.words.push(word); word = null; stage.codeDelete = /^\s*(?:'([^'\n]*)'|"([^"\n]*)"|\$(\w+)|\$env:(\w+))/.exec(inner); }
        else if (literal) { if (word?.v === '@') word = null; for (const m of inner.matchAll(/'([^'\n]*)'|"([^"\n]*)"/g)) { endWord(); add(m[1] ?? m[2], true); word.glob = (m[1] ?? m[2]).includes('*'); } i = end + 1; endWord(); continue; }
        else if (inner.trim()) stage.subs.push(inner);
        add('$()'); i = end + 1; continue;
      }
      endPipe(';'); i++; continue;
    }
    if (c === ')') { endPipe(';'); if (opened.at(-1) === '(') { opened.pop(); items.push({ close: true }); } i++; continue; }
    if (c === '{' && ps) {
      if (word?.v === '@') { const end = closing(text, i, shell, work); if (end < 0) return items; add('{}'); i = end + 1; continue; }
      endWord();
      if (stage.words.some(w => PS_BLOCK_STAGE.test(w.v))) { const end = closing(text, i, shell, work); if (end < 0) return items; stage.blocks.push(text.slice(i + 1, end)); i = end + 1; continue; }
      const scope = /^(?:function|filter)$/i.test(stage.words[0]?.v ?? ''); endPipe(';'); items.push({ open: true, scope }); opened.push('{'); i++; continue;
    }
    if (c === '{' && bash && /\s/.test(text[i + 1] ?? '')) endWord();
    if (c === '{' && bash && !word && stage.words.length === 2 && stage.words[0].v === 'function') { pendingFunction = stage.words[1].v; newStage(); }
    if (c === '{' && bash && !word && !stage.words.length && /\s/.test(text[i + 1] ?? '')) { endPipe(joiner); items.push({ open: true, scope: !!pendingFunction }); bodies.push({ name: pendingFunction, from: i + 1 }); pendingFunction = ''; opened.push('{'); i++; continue; }
    if (c === '}' && (ps || (bash && !word && !stage.words.length))) { endPipe(';'); if (opened.at(-1) === '{') { opened.pop(); items.push({ close: true }); const f = bodies.pop(); if (f?.name) items.push({ define: f.name, body: text.slice(f.from, i) }); } i++; continue; }
    const run = /^[\w.:/=@+~*?,[\]-]+/.exec(ps ? text.slice(i, i + 256).split(',', 1)[0] : text.slice(i, i + 256))?.[0];
    if (run) { add(run); i += run.length; continue; }
    add(c); i++;
  }
  endPipe(';');
  return items;
}
const lastBefore = (text, i) => { let k = i - 1; while (k >= 0 && /[ \t\r]/.test(text[k])) k--; return text[k - 1] === '|' ? '' : text[k]; };
function cmdVariable(text, i) {
  const m = /^(?:%~(?:dp|d|p)?0|%%?~?\w*?([A-Za-z])(?![\w%])|%(\w+)%|!(\w+)!)/.exec(text.slice(i, i + 80));
  if (!m) return null;
  return [/^%~dp?0/.test(m[0]) ? `${ref('__dir')}/` : ref(m[2] ?? m[3] ?? `%${m[1]}`), i + m[0].length];
}
// The usual ways a script says "my own folder".
const ownFolder = (text, shell) => shell === 'bash'
  ? text.replace(/\$\(\s*dirname\s+(?:--\s+)?"?(?:\$0|\$\{?BASH_SOURCE(?:\[0\]|\[@\])?\}?|\$\{(?:BASH_SOURCE(?:\[0\])?|0)(?::-\$0)?\})"?\s*\)|\$\{(?:BASH_SOURCE(?:\[0\])?|0)%\/\*\}/g, '${__dir}')
    .replace(/"?\$\(\s*(?:CDPATH=\S*\s+)?cd\s+(?:--\s+|-P\s+)?("[^"\n$]*(?:\$\{?\w+\}?[^"\n$]*)*"|[^\s"&;()]+)\s*(?:>\s*\/dev\/null\s*(?:2>&1)?\s*)?&&\s*pwd(?:\s+-P)?\s*\)"?/g, '$1')
    .replace(/\$\(\s*pwd\s*\)|`pwd`/g, '${PWD}')
  : shell === 'powershell' ? text.replace(/\$PSScriptRoot\b|\(\s*Split-Path\s+(?:-Parent\s+)?\$(?:MyInvocation\.MyCommand\.(?:Path|Definition)|PSCommandPath)(?:\s+-Parent)?\s*\)/gi, '$__dir')
    .replace(/\(\s*(?:Get-Item|gi|Resolve-Path)\s+(?:-(?:Literal)?Path\s+)?("[^"\n()]*"|'[^'\n]*'|[^\s()'"]+)\s*\)(?:\.(?:Path|FullName))?/gi, '$1')
    .replace(/\(\s*(?:Get-Location|gl|pwd)\s*\)(?:\.Path)?|\$pwd(?:\.Path)?\b/gi, '$PWD')
    .replace(/\(\s*Join-Path\s+(?:-Path\s+)?(['"]?)([^\s'"()]+)\1\s+(?:-ChildPath\s+)?(['"]?)([^\s'"()]+)\3\s*\)/gi, '"$2/$4"')
  : text;

// ---- Reading Python, JavaScript, Perl or Ruby -------------------------------------------------------------
// Strings are lifted out first, so a command that is only quoted in a test or a message is never read as a call.
function lexCode(text, language, work) {
  const strings = [], parts = []; let tail = '', i = 0; // `tail` is the end of the output so far
  const put = piece => { parts.push(piece); tail = (tail + piece).slice(-12); };
  const js = language === 'js', lift = (value) => put(`\u0001${strings.push(value) - 1}\u0001`);
  while (i < text.length && !work.spend()) {
    const c = text[i];
    if (js ? c === '/' && text[i + 1] === '/' : c === '#') { while (i < text.length && text[i] !== '\n') i++; continue; }
    if (js && c === '/' && text[i + 1] === '*') { const end = text.indexOf('*/', i + 2); i = end < 0 ? text.length : end + 2; continue; }
    if (js && c === '/' && /(?:^|[(,=:[!&|?{};\n]|\breturn|=>)\s*$/.test(tail)) { // a regular expression
      let k = i + 1, set = false;
      for (; k < text.length && text[k] !== '\n'; k++) { if (text[k] === '\\') k++; else if (text[k] === '[') set = true; else if (text[k] === ']') set = false; else if (text[k] === '/' && !set) break; }
      if (text[k] === '/') { put('RE'); i = k + 1; continue; }
    }
    if (!js && (text.startsWith('"""', i) || text.startsWith("'''", i))) { const end = text.indexOf(text.slice(i, i + 3), i + 3); lift(text.slice(i + 3, end < 0 ? text.length : end)); i = end < 0 ? text.length : end + 3; continue; }
    if (c === '"' || c === "'" || c === '`') {
      const raw = /(?:^|[^\w])[rbf]*r[bf]*$/i.test(tail.slice(-4)) && !js, format = !js && /(?:^|[^\w])r?f[rb]?$/i.test(tail.slice(-4));
      let k = i + 1, value = '';
      for (; k < text.length && text[k] !== c; k++) {
        if (text[k] === '\n' && c !== '`') break;
        if (text[k] === '\\' && raw) { value += text[k] + (text[k + 1] ?? ''); k++; }
        else if (text[k] === '\\') { k++; value += text[k] === 'n' ? '\n' : text[k] === 't' ? '\t' : text[k] ?? ''; }
        else if (text[k] === '$' && text[k + 1] === '{' && c === '`') { // keep `${name}`, blank anything longer
          let level = 0, end = k + 1; for (; end < text.length && !work.spend(); end++) { if (text[end] === '{') level++; else if (text[end] === '}' && --level === 0) break; }
          const name = text.slice(k + 2, end); value += /^\s*\w+\s*$/.test(name) ? `\${${name.trim()}}` : '$_opaque'; k = end;
        } else value += text[k];
      }
      lift(format ? value.replace(/\{(\w+)\}/g, '${$1}').replace(/(?<!\$)\{[^{}]*\}/g, '$_opaque') : value); i = k + 1; continue;
    }
    const run = /^[^"'`#/]+/.exec(text.slice(i, i + 512))?.[0];
    put(run ?? c); i += run ? run.length : 1;
  }
  return { code: parts.join(''), strings };
}
function splitArguments(code, from, work) {
  const args = []; let level = 0, start = from;
  for (let k = from; k < code.length && k < from + 1500 && !work?.spend(); k++) {
    if ('([{'.includes(code[k])) level++;
    else if (')]}'.includes(code[k])) { if (level-- === 0) { args.push(code.slice(start, k)); return args; } }
    else if (code[k] === ',' && level === 0) { args.push(code.slice(start, k)); start = k + 1; }
  }
  return args;
}
const CODE_CALL = /\b(os\.chdir|process\.chdir|Dir\.chdir)\s*\(|\b((?:shutil\.)?rmtree|rmSync|rmdirSync|rimraf(?:\.sync|Sync)?|(?:fs|fsp|fse|promises)\.(?:rm|rmdir|removeSync|remove|emptyDirSync|emptyDir)|FileUtils\.rm_rf?|remove_tree)\s*\(|\b((?:os\.(?:system|popen)|subprocess\.(?:run|call|check_call|check_output|Popen|getoutput)|(?:child_process|cp)\.\w+|(?<!\.)(?:exec|system|execFile|spawn)|execSync|execFileSync|spawnSync|execaSync|execaCommand))\s*\(|\b(drive[\w.()]{0,40}\.files(?:\(\))?\.(?:delete|emptyTrash))\s*\(|(?:^|[\n;{]|\b(?:const|let|var|export|my)[ \t])[ \t]*[$]?([A-Za-z_]\w{0,80})[ \t]*(?::[ \t]*\w{1,80}[ \t]*)?=(?![=>])[ \t]*([^\n;]{1,300})/g;

/** Yield what the code does to folders, in order: { cd } | { del } | { run, cwd } | { call }. */
function* codeActions(text, language, scriptDir, cwdNow, home, work) {
  const { code, strings } = lexCode(text, language, work), vars = new Map();
  const value = (expr, level = 0) => {
    const e = expr.trim().replace(/^\*\*?/, ''); let m;
    if (level > 4) return null;
    if ((m = /^[rbfu]{0,2}\u0001(\d+)\u0001$/i.exec(e))) return strings[m[1]];
    if (/^(?:(?:os\.|require\(\u0001\d+\u0001\)\.)?homedir\(\)|(?:pathlib\.)?Path\.home\(\)|process\.env\.(?:HOME|USERPROFILE)|Dir\.home)$/.test(e)) return home;
    if (/^(?:os\.getcwd\(\)|process\.cwd\(\)|(?:pathlib\.)?Path\.cwd\(\)|Dir\.pwd)$/.test(e)) return cwdNow();
    if (/^(?:__dirname|import\.meta\.dirname|(?:pathlib\.)?Path\(__file__\)(?:\.resolve\(\))?\.parent|os\.path\.dirname\((?:os\.path\.(?:abspath|realpath)\()?__file__\)?\))$/.test(e)) return scriptDir;
    if ((m = /^(?:os\.environ(?:\.get\()?\[?|os\.getenv\()\s*\u0001(\d+)\u0001\s*[\])]$/.exec(e))) return /^(?:HOME|USERPROFILE)$/.test(strings[m[1]]) ? home : null;
    if (/^[A-Za-z_]\w*$/.test(e)) return vars.get(e) ?? null;
    if ((m = /^(?:(?:pathlib\.)?(?:Pure)?(?:Windows|Posix)?Path|str|String|path\.(?:resolve|normalize)|resolve|os\.path\.(?:abspath|realpath|expanduser|normpath))\(/.exec(e)) && e.endsWith(')')) {
      const args = splitArguments(e, m[0].length); return args.length === 1 ? value(args[0], level + 1) : join(args, level);
    }
    if ((m = /^(?:os\.path\.join|path\.(?:posix\.|win32\.)?join|join)\(/.exec(e)) && e.endsWith(')')) return join(splitArguments(e, m[0].length), level);
    if (/ \/ /.test(e)) return join(e.split(' / '), level);
    return null;
  };
  const join = (args, level) => { const parts = args.map(a => value(a, level + 1)); return parts.length && parts.every(p => typeof p === 'string') ? parts.reduce((a, b) => (isAbsolute(fwd(b)) ? b : `${a}/${b}`)) : null; };
  const word = expr => { const v = value(expr); return v === null ? '$_opaque' : `'${v.replace(/'/g, "'\\''")}'`; };
  for (const m of code.matchAll(CODE_CALL)) {
    if (m[5]) { const v = value(m[6]); if (typeof v === 'string' && v && v.length < 500) vars.set(m[5], v); else vars.delete(m[5]); }
    const inside = m[5] ? /\b(?:subprocess\.\w+|execSync|execFileSync|spawnSync|(?:child_process|cp)\.\w+)\s*\(/.exec(m[6]) : null;
    if (m[5] && !inside) continue;
    const at = inside ? m.index + m[0].length - m[6].length + inside.index + inside[0].length : m.index + m[0].length;
    const args = splitArguments(code, at, work);
    if (m[4]) { yield { call: `${m[4]}()` }; continue; }
    if (!args.length) continue;
    if (m[1]) { yield { cd: value(args[0]) }; continue; }
    if (m[2]) { const v = value(args[0]); if (typeof v === 'string' && v) yield { del: v }; continue; }
    const list = expr => { const t = expr?.trim() ?? ''; return t.startsWith('[') && t.endsWith(']') ? splitArguments(t, 1).filter(a => a.trim()).map(word) : null; };
    const first = list(args[0]), rest = list(args[1]);
    const cwdAt = args.slice(1).map(a => /\bcwd\s*[:=]\s*([^,}]+)/.exec(a)?.[1]).find(Boolean);
    const line = first ? first.join(' ') : rest ? [word(args[0]), ...rest].join(' ') : value(args[0]);
    if (typeof line === 'string' && line) yield { run: line, cwd: cwdAt ? value(cwdAt) : undefined, vars };
  }
}

// ---- Following a command ----------------------------------------------------------------------------------
const programName = value => fwd(value).replace(/^.*\//, '').replace(/\.(?:exe|com)$/i, '').toLowerCase();
const KEYWORDS = new Set(['then', 'do', 'if', 'else', 'elif', 'while', 'until', '!', 'time', 'nohup', 'command', 'builtin', 'exec', 'call', 'setsid', 'winpty', 'sudo', 'doas', 'env', 'nice', 'ionice', 'stdbuf', 'timeout', 'caffeinate', 'try', 'return', '@echo']);
const WRAPPER_VALUES = /^(?:-u|-g|-n|-s|-k|--signal|--user|--group)$/;
const CHANGE = new Set(['cd', 'chdir', 'set-location', 'sl', 'pushd', 'push-location']);
const REMOVE = new Set(['rm', 'rmdir', 'rd', 'ri', 'del', 'erase', 'remove-item', 'shred', 'unlink', 'rimraf']);
const LIST = new Set(['get-childitem', 'gci', 'ls', 'dir', 'get-item', 'gi']);
const SHELL_OF = { bash: 'bash', sh: 'bash', zsh: 'bash', dash: 'bash', ksh: 'bash', ash: 'bash', pwsh: 'powershell', powershell: 'powershell', cmd: 'cmd', iex: 'powershell', 'invoke-expression': 'powershell', eval: 'bash' };
const LANGUAGE_OF = [[/^(?:python|pypy)[\d.]*w?$|^pyw?$/, 'code'], [/^(?:node|deno|bun|tsx|ts-node)$/, 'js'], [/^(?:perl|ruby)$/, 'code']];
const BY_EXTENSION = { sh: 'bash', bash: 'bash', zsh: 'bash', command: 'bash', ps1: 'powershell', psm1: 'powershell', bat: 'cmd', cmd: 'cmd', py: 'code', pyw: 'code', pl: 'code', rb: 'code', js: 'js', mjs: 'js', cjs: 'js', ts: 'js', mts: 'js', cts: 'js', sql: 'sql' };
const CODE_VALUE_FLAGS = new Set(['-r', '--require', '--import', '--loader', '-W', '-X', '--env-file', '--config', '--allow', '-C', '--conditions', '--test-reporter', '--tsconfig']);
const SQL_CLIENTS = new Set(['psql', 'mysql', 'mariadb', 'sqlcmd', 'cockroach', 'clickhouse-client', 'wrangler', 'cf', 'railway']);
const PACKAGE_TOOLS = new Set(['npm', 'pnpm', 'yarn', 'bun']);
const OWN_COMMANDS = new Set(['install', 'i', 'ci', 'add', 'remove', 'rm', 'exec', 'dlx', 'x', 'publish', 'pack', 'audit', 'why', 'list', 'ls', 'update', 'up', 'outdated', 'init', 'config', 'cache', 'link', 'store', 'login', 'info', 'view', 'version', 'help', 'create', 'workspace', 'workspaces']);
// A database host set earlier decides whether a client talks to this computer, so it stays with every client line.
const HOST_NAMES = ['PGHOST', 'PGHOSTADDR', 'MYSQL_HOST'];
const hostOf = (vars, name) => vars.get(name) ?? vars.get(name.toLowerCase()) ?? vars.get(`env:${name.toLowerCase()}`);
const hostVars = vars => new Map(HOST_NAMES.filter(n => hostOf(vars, n)).map(n => [n, hostOf(vars, n)]));
const hostWords = vars => [...hostVars(vars)].map(([n, v]) => `${n}=${v}`);
// Commands that print the names of ordinary files; deleting what they list is judged by the listing itself.
const LISTING = /^(?:find|ls|dir|fd|rg|grep|get-childitem|gci|git (?:-C \S+ )?(?:ls-files|diff|status|clean|worktree))\b/;
const DATABASE = /^(?:psql|mysql|mariadb|sqlcmd|cockroach|dropdb)$/;
const quote = v => (/^[\w@%+=:,./~$*?-]+$/.test(v) ? v : `'${v.replace(/'/g, "'\\''")}'`);
// Only what can lose data is passed on, as one quoted word.
const sqlWord = sql => {
  // A function body is only defined here, not run; a DO block runs.
  const run = sql.replace(/(\bdo\s+(?:language\s+\w+\s+)?)?(\$\w*\$)([\s\S]*?)\2/gi, (_, does, tag, body) => (does ? `;${body.replace(/\b(?:begin|then|else|loop)\b/gi, ';')};` : ' '));
  const bare = run.replace(/\/\*[\s\S]*?(?:\*\/|$)/g, ' ').replace(/--[^\n]*/g, ' ').replace(/'(?:[^']|'')*'/g, ' ').replace(/^[ \t]*\\(c(?:onnect)?)[ \t]+(\S+).*$/gm, ';\\$1 $2;').replace(/["'`$]/g, '');
  const kept = bare.split(';').filter(s => /\b(?:drop|truncate|delete|create\s+(?:(?:global|local)\s+)?temp)|\\c/i.test(s)).map(s => s.replace(/\s+/g, ' ').trim());
  return kept.length ? `'${kept.join('; ')}'` : null;
};

class Walk {
  constructor(options, onStep) {
    this.home = options.home === undefined ? homedir() : options.home;
    this.readFile = options.readFile ?? readLocalFile;
    this.limits = { ...LIMITS, ...options.limits };
    this.now = options.now ?? (() => performance.now());
    this.started = this.now(); this.onStep = onStep;
    this.steps = []; this.scripts = []; this.unseen = []; this.stopped = null; this.bytes = 0;
    this.written = new Map(); this.seen = new Set(); this.packages = new Map();
    this.functions = new Map(); this.loops = new Map(); this.reading = new Set(); this.loopDeletes = []; // shell functions, and loops over a listing
    this.pipes = 0; this.output = undefined; // the text the last pipeline would print, when it can be read
    this.active = []; this.skipped = []; // texts being followed, and texts past a limit
    // One allowance for all character-by-character reading; it also stops at the time limit.
    const end = this.started + this.limits.ms, now = this.now;
    this.work = { left: this.limits.work, spend() { if (--this.left % 512 === 0 && now() > end) this.left = -1; return this.left < 0; } };
  }
  out() {
    if (!this.stopped && this.now() - this.started > this.limits.ms) this.stopped = 'time';
    if (!this.stopped && this.work.left < 0) this.stopped = this.now() - this.started > this.limits.ms ? 'time' : 'work';
    if (!this.stopped && this.steps.length > this.limits.steps) this.stopped = 'steps';
    return !!this.stopped;
  }
  step(text, place, frame) {
    if (!text || this.out()) return;
    const step = { text: text.slice(0, 200_000), shell: 'bash', folder: place.cwd, script: frame.chain.at(-1) ?? null, depth: frame.chain.length };
    this.steps.push(step);
    if (this.onStep?.(step)) this.stopped = 'found';
  }
  resolve(value, place, shell) { return resolveFolder(value, place.cwd, this.home, shell); }
  expand(value, frame, place) {
    return value.replace(/\u0002([^\u0003]*)\u0003/g, (_, name) => {
      const key = frame.shell === 'bash' ? name : name.toLowerCase();
      if (/^(?:PWD|CD)$/i.test(name) && place.cwd) return place.cwd;
      if (name === '__dir') return frame.dir ?? '$__dir';
      if (/^env:/i.test(name)) return frame.vars.get(`env:${name.slice(4).toLowerCase()}`) ?? `$${name}`;
      return frame.vars.get(key) ?? (name.startsWith('%') ? name : frame.shell === 'cmd' ? `%${name}%` : `$${name}`);
    });
  }

  run(source, shell, frame, place, nesting = 0) {
    if (typeof source !== 'string') return;
    if (nesting > this.limits.nesting) { this.skipped.push({ text: source, kind: 'skipped' }); return; }
    const reading = { text: source, kind: 'shell', from: 0 }; this.active.push(reading); // stays listed when a limit stops the walk
    if (this.out()) return;
    if (source.length > this.limits.fileBytes) this.skipped.push({ text: source.slice(this.limits.fileBytes), kind: 'shell' });
    let text = ownFolder(source.slice(0, this.limits.fileBytes), shell);
    // Windows paths keep their meaning in Bash text, as the delete rules already assume.
    if (shell === 'bash') text = text.replace(/(?<![A-Za-z])[A-Za-z]:\\[^\s"';&|)]*/g, m => fwd(m));
    if (shell === 'cmd') text = text.replace(/\bfor\s+(?:\/[drf]\s+)?(%%?\w)\s+in\s+\(([^()\n]*)\)\s+do\s+\(?/gi, (_, v, list) => `set ${v.replace(/%+/, '%')}=${list.trim().replace(/"/g, '')}\n`).replace(/^[ \t]*@/gm, '');
    reading.text = text;
    const inner = { ...frame, shell }, saved = [];
    for (const item of parse(text, shell, this.work)) {
      if (item.at !== undefined) reading.from = item.at;
      if (this.out()) return;
      if (item.define) { this.functions.set(item.define, item.body); continue; }
      if (item.open) saved.push(item.scope ? { ...place, stack: [...place.stack] } : null);
      else if (item.close) { const back = saved.pop(); if (back) Object.assign(place, back); }
      else this.pipeline(item, inner, place, nesting);
    }
    if (!this.out()) this.active.pop();
  }

  pipeline({ stages, joiner }, frame, place, nesting) {
    const { shell } = frame, before = { ...place, stack: [...place.stack] };
    const lines = []; let previous = null;
    for (const stage of stages) {
      const subs = stage.subs.map(sub => {
        const pipes = this.pipes, steps = this.steps.length; this.output = undefined;
        this.run(sub, shell, { ...frame, vars: new Map(frame.vars) }, { ...place, stack: [...place.stack] }, nesting + 1);
        return { value: this.pipes === pipes + 1 ? this.output : undefined, line: this.steps.length === steps + 1 ? this.steps.at(-1).text : '' };
      });
      if (stage.here && stage.hereLive && /\$\(|`/.test(stage.here)) for (const m of stage.here.matchAll(/\$\(([^()\n]{1,2000})\)|`([^`\n]{1,2000})`/g)) this.run(m[1] ?? m[2], 'bash', frame, { ...place }, nesting + 1);
      const words = stage.words.map(w => ({ ...w, v: this.expand(w.v, frame, place), star: w.quoted && !w.glob && /[*?]/.test(w.v) }));
      this.substitute(words, stage.words, subs, shell);
      stage.printed = subs.length === 1 ? subs[0].value : undefined;
      if (stage.codeDelete) {
        const [, a, b, name, env] = stage.codeDelete, target = this.resolve(a ?? b ?? (env ? `$env:${env}` : frame.vars.get(name?.toLowerCase()) ?? '$'), place, shell);
        if (target) this.step(`rm -rf ${quote(target)}`, place, frame);
      }
      const line = this.stage(stage, words, previous, { frame, place, nesting, only: stages.length === 1 });
      if (this.stopped) return;
      previous = { stage, words };
      if (stage.reads) for (const name of stage.reads) { this.reading.add(name); if (lines.length) this.loops.set(name, lines.join(' | ')); }
      if (stage.ends) { for (const { line: listing } of subs) if (listing) for (const rest of this.loopDeletes) this.step(`${listing} | xargs ${rest}`, place, frame); this.endLoops(); }
      if (line) lines.push(line);
    }
    this.pipes++; this.output = previous?.stage.content;
    if (lines.length) this.step(lines.join(' | '), before.cwd === place.cwd ? place : before, frame);
    // `cd build || cd /`: the second only runs when the first failed. In Bash a cd inside a pipe changes nothing.
    if ((joiner === '||' && before.cwd) || (stages.length > 1 && shell === 'bash')) Object.assign(place, before);
  }

  endLoops() { this.loops.clear(); this.reading.clear(); this.loopDeletes = []; }

  /** Put the text of a readable $(...) in place, and split unquoted values into words, where that decides what is deleted or run. */
  substitute(words, raw, subs, shell) {
    if (shell !== 'cmd') {
      const lead = words.find(w => !KEYWORDS.has(programName(w.v)) && !/^-|^[A-Za-z_]\w*=/.test(w.v)), program = lead ? programName(lead.v) : '';
      const runs = !!SHELL_OF[program] || program === 'su', takes = runs || !lead || lead.sub !== undefined || REMOVE.has(program) || CHANGE.has(program) || ['find', 'mv', 'rsync', 'xargs', 'for'].includes(program);
      for (const w of words) {
        if (w.sub === undefined || w.v.split('$()').length !== 2) continue;
        const { value, line } = subs[w.sub] ?? {}, assigns = !takes || /^[A-Za-z_]\w*=/.test(w.v);
        w.listing = line;
        const text = typeof value === 'string' ? value.replace(/\s+$/, '') : '';
        if (!text || (!takes && !/^(?:export|local|readonly|declare|typeset)$/.test(program)) || /[$`\u0002]/.test(text.replace(HOME_WORD, '')) || text.length > (runs ? 100_000 : 4000) || (assigns && /\s/.test(text))) continue;
        w.v = w.v.replace('$()', () => text); w.sub = undefined; w.split = !w.quoted; if (/[*?[]/.test(text)) w.glob = true;
      }
    }
    if (shell !== 'bash') return;
    for (let k = words.length - 1; k >= 0; k--) {
      const w = words[k], whole = w.split || (!w.quoted && /^\u0002[^\u0003]*\u0003$/.test(raw[k].v));
      if (whole && /\s/.test(w.v) && !/^[A-Za-z_]\w*=/.test(w.v)) words.splice(k, 1, ...w.v.trim().split(/\s+/).slice(0, 1000).map(v => ({ ...w, v, split: false })));
    }
  }

  /** Handle one command; returns its line for the rules, or '' when its content was followed instead. */
  stage(stage, words, previous, at) {
    const { frame, place, nesting } = at, { shell } = frame;
    if (!words.length) { this.remember(stage, null, [], previous, at); return ''; }
    const text = words.map(w => w.v).join(' ');
    // Assignments and single-item loops.
    if (words[0].v === 'done') { stage.ends = true; return ''; }
    if (words[0].v === 'for' && words[2]?.v === 'in' && shell === 'bash') {
      const items = words.slice(3), listing = items.length === 1 && items[0].sub !== undefined ? items[0].listing : items.length > 1 ? `echo ${items.slice(0, 200).map(w => quote(this.resolve(w.v, place, shell) ?? w.v)).join(' ')}` : '';
      this.reading.add(words[1].v); if (listing) this.loops.set(words[1].v, listing); else this.loops.delete(words[1].v);
    }
    if (this.assign(stage, words, frame)) return '';
    let i = 0; const kept = [];
    while (i < words.length) {
      const v = words[i].v, name = programName(v);
      if (shell !== 'cmd' && /^(?:\$env:)?[A-Za-z_]\w*=/.test(v)) { kept.push(v); i++; continue; }
      if (!KEYWORDS.has(name)) break;
      if (['sudo', 'doas'].includes(name)) kept.push(name);
      i++;
      if (['env', 'sudo', 'timeout', 'nice', 'ionice', 'stdbuf', 'doas'].includes(name)) while (i < words.length && (/^-/.test(words[i].v) || /^\d+(?:\.\d+)?[smhd]?$/.test(words[i].v))) {
        if (/^(?:-C|--chdir|-D)$/.test(words[i].v) && words[i + 1]) { at = { ...at, place: { ...place, cwd: this.resolve(words[i + 1].v, place, shell), stack: [] } }; i += 2; }
        else i += WRAPPER_VALUES.test(words[i].v) ? 2 : 1;
      }
    }
    if (i >= words.length) return '';
    // `del/s/q D:\` and `format d:/q`: Windows switches need no space before them.
    const glued = /^(del|erase|rd|rmdir|format)((?:\/[a-z?][^\s/]*)+)$/i.exec(words[i].v);
    if (glued) words = [...words.slice(0, i), { ...words[i], v: glued[1] }, ...glued[2].match(/\/[^/]+/g).map(v => ({ v })), ...words.slice(i + 1)];
    if (/^format(?:\.com)?$/i.test(words[i].v)) words = words.flatMap((w, k) => { const m = k > i && /^([a-z]:)((?:\/[a-z][^\s/]*)+)$/i.exec(w.v); return m ? [{ ...w, v: m[1] }, ...m[2].match(/\/[^/]+/g).map(v => ({ v }))] : [w]; });
    const here = at.place, program = programName(words[i].v), args = words.slice(i + 1);
    this.remember(stage, program, args, previous, { ...at, place: here });
    if (/^(?:rem|::.*)$/.test(program) && shell === 'cmd') return '';
    if (/^[a-z]:$/i.test(words[i].v) && !args.length && shell !== 'bash') { place.cwd = `${words[i].v}/`; return ''; }
    if (program === 'read' && /^(?:while|until)$/.test(words[0].v)) stage.reads = args.filter((a, k) => /^[A-Za-z_]\w*$/.test(a.v) && !/^-[a-z]*[dnNtpui]$/.test(args[k - 1]?.v ?? '')).map(a => a.v);
    if (/^(?:test|\[{1,2}|case|e?grep|continue|break)$/.test(program)) { this.loops.clear(); this.loopDeletes = []; this.reading.clear(); } // the loop picks some items, not all
    if (shell === 'bash' && this.functions.has(program) && !(frame.calls ?? []).includes(program)) { this.call(program, args, { ...at, place }); return ''; }
    if (CHANGE.has(program)) { this.change(program, args, place, shell); return ''; }
    if (program === 'popd' || program === 'pop-location') { place.cwd = place.stack.pop() ?? null; return ''; }
    if (this.follow(program, words[i], args, stage, previous, at)) return '';

    // PowerShell stages that only pass items along do not narrow the list.
    if (previous && this.passesAll(program, args, stage)) return '';
    if (stage.blocks.length) {
      const body = stage.blocks.join('\n').trim(), m = /^(?:\$null\s*=\s*)?([\w-]+)\b([^;|\n{}]*)$/.exec(body);
      if (previous && /^(?:%|foreach-object|foreach)$/.test(program) && m && REMOVE.has(m[1].toLowerCase())) return ['Remove-Item', ...m[2].replace(/"?\$(?:_|PSItem)(?:\.(?:FullName|PSPath|Name))?"?/gi, '').split(/\s+/).filter(Boolean).map(quote)].join(' ');
      if (!/^(?:where-object|where|\?)$/.test(program)) this.run(body, shell, frame, { ...here, stack: [] }, nesting + 1);
      return program === '?' ? 'where-object' : quote(program);
    }
    if (REMOVE.has(program)) {
      const flags = args.filter(a => a.v.startsWith('-')).map(a => quote(a.v)).join(' '), rest = [...kept.map(quote), program, flags].join(' ');
      for (const a of args) {
        const name = /^\$(\w+)(?:\/\**)?$/.exec(a.v)?.[1], listing = a.sub !== undefined && LISTING.test(a.listing ?? '') ? a.listing : this.loops.get(name);
        if (listing) this.step(`${listing} | xargs ${rest}`, here, frame); else if (this.reading.has(name)) this.loopDeletes.push(rest);
      }
    }
    if (DATABASE.test(program)) kept.unshift(...hostWords(frame.vars));
    return [...kept, program, ...this.arguments(program, args, here, shell, !!previous)].filter(Boolean).map(quote).join(' ');
  }

  /** A shell function: its body, with the words it was given in place of $1, $2 and $@. */
  call(name, args, { frame, place, nesting }) {
    const vars = new Map(frame.vars), all = args.map(a => quote(a.v)).join(' ');
    args.slice(0, 9).forEach((a, k) => { if (!/[$`]/.test(a.v.replace(HOME_WORD, ''))) vars.set(String(k + 1), a.v); });
    this.run(this.functions.get(name).replace(/"?\$(?:[@*]|\{[@*]\})"?/g, () => all), 'bash', { ...frame, vars, calls: [...(frame.calls ?? []), name] }, place, nesting + 1);
  }

  passesAll(program, args, stage) {
    const flat = args.map(a => a.v).join(' ');
    if (program === 'sort-object' || (program === 'sort' && !stage.blocks.length)) return true;
    if (/^select(?:-object)?$/.test(program)) return /^(?:-(?:ExpandProperty|Property)\s+)?(?:FullName|PSPath|\*)$/i.test(flat);
    if (!/^(?:%|foreach-object|foreach)$/.test(program)) return false;
    return stage.blocks.length ? /^\s*\$(?:_|PSItem)(?:\.(?:FullName|PSPath))?\s*$/i.test(stage.blocks.join('\n')) : /^(?:FullName|PSPath)$/i.test(flat);
  }

  assign(stage, words, frame) {
    const { shell, vars } = frame;
    const set = (name, value) => { const key = shell === 'bash' ? name : name.toLowerCase(); if (value && !/[$`\u0002]|%\w+%/.test(value.replace(HOME_WORD, '')) && value.length < 1000) vars.set(key, value); else vars.delete(key); };
    if (shell === 'powershell') {
      const tight = /^\u0002([^\u0003]*)\u0003=([\s\S]*)$/.exec(stage.words[0]?.v ?? ''); // $a='x'
      if (tight) { set(tight[1], words.length === 1 ? words[0].v.slice(words[0].v.indexOf('=') + 1) : ''); return words.length === 1; }
      const m = /^\u0002([^\u0003]*)\u0003$/.exec(stage.words[0]?.v ?? '');
      if (!m || !/^[-+]?=$/.test(stage.words[1]?.v ?? '')) return false;
      set(m[1], words.length === 3 && words[1].v === '=' && !stage.words[2].v.startsWith('$(') ? words[2].v : ''); return !stage.words[2] || words[2].quoted || words.length === 3;
    }
    if (shell === 'cmd') {
      if (programName(words[0].v) !== 'set') return false;
      const m = /^([%\w]+)=(.*)$/.exec(words.slice(1).filter(w => !/^\/[ap]$/i.test(w.v)).map(w => w.v).join(' ')); if (m) set(m[1], m[2]); return true;
    }
    if (words[0].v === 'for' && words[2]?.v === 'in') { set(words[1].v, words.length === 4 ? words[3].v : ''); return true; }
    if (words[0].v === 'read') { for (const w of words.slice(1)) vars.delete(w.v); return false; }
    const start = /^(?:export|local|readonly|declare|typeset)$/.test(words[0].v) ? 1 : 0;
    const rest = words.slice(start).filter(w => !/^-\w+$/.test(w.v));
    if (!rest.length || !rest.every(w => /^[A-Za-z_]\w*\+?=/.test(w.v))) return false;
    for (const w of rest) { const m = /^(\w+)(\+?)=([\s\S]*)$/.exec(w.v); set(m[1], m[2] ? '' : m[3]); }
    return !rest.some(w => /^(?:PG\w+|MYSQL_HOST)=/.test(w.v)); // the rules read these themselves
  }

  change(program, args, place, shell) {
    const at = args.findIndex(a => /^-(?:Literal)?Path$/i.test(a.v)), plain = args.filter(a => !/^-./.test(a.v) && !/^\/d$/i.test(a.v));
    const target = (at >= 0 ? args[at + 1] : plain[0])?.v;
    const from = place.cwd;
    if (/^push/.test(program)) place.stack.push(from);
    if (target === undefined) { if (shell !== 'cmd' && !/^push/.test(program)) place.cwd = this.home ? fwd(this.home) : null; }
    else if (target === '-') place.cwd = place.previous ?? null;
    else place.cwd = this.resolve(shell === 'cmd' && plain.length > 1 ? plain.map(a => a.v).join(' ') : target, place, shell);
    place.previous = from;
  }

  /** Write the folder into relative delete, list and mirror targets. */
  arguments(program, args, place, shell, piped) {
    const values = args.map(a => a.v), cwd = place.cwd;
    const flag = a => /^-./.test(a) || (program === 'robocopy' ? /^\/[a-z0-9]{1,12}(?::\S*)?$/i.test(a) : /^\/[a-z?]{1,2}(?::\S*)?$/i.test(a) && ['del', 'erase', 'rd', 'rmdir', 'dir'].includes(program));
    const deletes = REMOVE.has(program);
    if (program === 'mv' || program === 'rsync') return args.map(a => (/^-|:/.test(a.v) || (a.star && shell === 'bash') ? a.v : this.resolve(a.v, place, shell) ?? a.v));
    if (!deletes && !LIST.has(program) && program !== 'find' && program !== 'robocopy') return values;
    // A plain name filter means some files, not the whole folder.
    const some = values.findIndex(a => /^-(?:Include|Filter)$/i.test(a)), narrowed = some >= 0 && /\w/.test(values[some + 1] ?? '') && !/[$%]/.test(values[some + 1]);
    if (narrowed && deletes) return values;
    const out = []; let targets = 0;
    const absolute = word => {
      targets++;
      if (deletes && word.sub !== undefined && /^\$\(\)(?:\/\**)?$/.test(word.v)) return LISTING.test(word.listing ?? '') ? word.v : '$(unresolved)';
      if (shell === 'bash' && word.star) return word.v; // a quoted star is only a name
      const unc = /^[\\/]{2}/.test(word.v) ? null : this.resolve(word.v, place, shell);
      return unc ?? fwd(word.v);
    };
    if (program === 'find') {
      let k = 0;
      while (k < args.length && /^-(?:[HLP]|O\d?|D)$/.test(values[k])) k++;
      const first = k; while (k < args.length && !/^[-!(]/.test(values[k])) { out.push(absolute(args[k])); k++; }
      if (k === first && cwd && !/^\/[a-z]/i.test(values[0] ?? '')) out.push(cwd);
      return [...out, ...values.slice(k)];
    }
    for (let k = 0; k < args.length; k++) {
      const joined = /^(-(?:Literal)?Path):(.+)$/i.exec(values[k]);
      if (joined) out.push(joined[1], absolute({ ...args[k], v: joined[2] }));
      else if (flag(values[k])) { out.push(values[k]); if (/^-(?:Exclude|Include|Filter|ErrorAction|ea|Depth|Attributes)$/i.test(values[k]) && args[k + 1]) out.push(values[++k]); }
      else out.push(absolute(args[k]));
    }
    if (!targets && !piped && LIST.has(program) && cwd) out.push(cwd);
    return out;
  }

  // ---- Files this command writes itself -------------------------------------------------------------------
  key(value, place, shell) { return (this.resolve(value, place, shell) ?? fwd(value)).toLowerCase(); }
  remember(stage, program, args, previous, { place, frame }) {
    const { shell } = frame, literal = w => (/\$\(\)|\$\w/.test(w) ? null : w);
    const says = (name, list) => {
      const values = list.map(a => a.v);
      if (name === 'printf') return values.length ? literal(values.join(' ').replace(/\\n/g, '\n').replace(/%s\s?/g, '')) : null;
      if (/^(?:echo|write-output|write-host)$/.test(name ?? '')) return values.filter((v, k) => k || !/^-[neE]+$/.test(v)).join(' ').replace(/\\n/g, '\n');
      return null;
    };
    const from = previous ? says(programName(previous.words[0]?.v ?? ''), previous.words.slice(1)) ?? previous.stage.here ?? (previous.words.length === 1 && previous.words[0].quoted ? previous.words[0].v : null) ?? previous.stage.content ?? null : null;
    const put = (value, content, append = false) => {
      const key = this.key(value, place, shell), old = this.written.get(key);
      this.written.set(key, append && old ? { content: old.content === null || content === null ? null : `${old.content}\n${content}` } : append && content !== null ? { content: `${this.peek(value, place, shell) ?? ''}\n${content}` } : { content });
    };
    const plain = args.filter(a => !a.v.startsWith('-'));
    let content = says(program, args);
    if (program === 'cat' || program === null) content = stage.here ?? (plain.length === 1 ? this.peek(plain[0].v, place, shell) : null);
    const decodes = (program === 'base64' && args.some(a => /^-(?:[a-z]*d[a-z]*|D|-decode)$/.test(a.v))) || (program === 'openssl' && args.some(a => /^-?base64$/.test(a.v)) && args.some(a => a.v === '-d'));
    if (decodes) { const coded = from ?? stage.here ?? (plain.length === 1 && program === 'base64' ? this.peek(plain[0].v, place, shell) : null); content = null; if (coded) try { content = Buffer.from(coded.trim(), 'base64').toString('utf8'); } catch {} }
    const path = plain.length === 1 ? this.resolve(plain[0].v, place, shell) : null;
    if (/^(?:realpath|readlink|cygpath|resolve-path|convert-path)$/.test(program ?? '')) content = path;
    if (program === 'dirname' && path) content = folderOf(path);
    if (program === 'basename' && path) content = path.replace(/^.*\//, '') || '/';
    if (program === 'pwd' && !plain.length) content = place.cwd;
    if (program === 'mktemp') content = '/tmp/mktemp.synthetic';
    stage.content = content ?? undefined;
    for (const { op, word } of stage.redirects) if (op.startsWith('>')) { const target = this.expand(word.v, frame, place); if (!/^(?:\/dev\/|nul$|\$null)/i.test(target)) put(target, content, op === '>>'); }
    if (program === 'tee' || program === 'tee-object') for (const a of plain) put(a.v, stage.here ?? from, args.some(x => x.v === '-a'));
    if (/^(?:set-content|sc|add-content|ac|out-file|new-item|ni)$/.test(program ?? '') && shell === 'powershell') {
      const named = n => { const k = args.findIndex(a => new RegExp(`^-(?:${n})$`, 'i').test(a.v)); return k >= 0 ? args[k + 1]?.v : undefined; };
      const free = args.filter((a, k) => !a.v.startsWith('-') && !/^-(?:Path|LiteralPath|FilePath|Value|Encoding|ItemType|Type|InputObject)$/i.test(args[k - 1]?.v ?? '')).map(a => a.v);
      const file = named('Path|LiteralPath|FilePath') ?? free.shift(); if (file) put(file, named('Value|InputObject') ?? free.shift() ?? from, /^a/.test(program));
    }
    if (/^(?:cp|mv|copy|move|copy-item|cpi|move-item|mi|install|ln)$/.test(program ?? '') && plain.length === 2) {
      const source = this.written.get(this.key(plain[0].v, place, shell)); if (source) put(plain[1].v, source.content);
      else { const p = this.resolve(plain[0].v, place, shell); if (p) this.written.set(this.key(plain[1].v, place, shell), { from: p }); }
    }
    if (program === 'curl' || program === 'wget' || /^(?:iwr|irm|invoke-webrequest|invoke-restmethod)$/.test(program ?? '')) {
      const k = args.findIndex(a => /^(?:-o|-O|--output|--output-document|-OutFile)$/i.test(a.v)); if (k >= 0 && args[k + 1]) put(args[k + 1].v, null);
    }
  }
  read(path) {
    if (this.bytes >= this.limits.totalBytes || this.out()) return null;
    let text = null; try { text = this.readFile(path, this.limits.fileBytes); } catch {}
    if (typeof text !== 'string') return null;
    text = text.slice(0, this.limits.fileBytes); this.bytes += text.length; return text;
  }
  raw(path) { let text = null; try { text = this.readFile(path, this.limits.rawBytes); } catch {} return typeof text === 'string' ? text : null; }
  leave(text, language, kind = 'shell') { if (text && language !== 'sql') this.skipped.push({ text, kind: language === 'code' || language === 'js' ? 'code' : kind }); }
  peek(value, place, shell) { // the text of a file, written here or on disk
    const own = this.written.get(this.key(value, place, shell));
    if (own && !own.from) return own.content;
    const p = own?.from ?? this.resolve(value, place, shell); return p ? this.read(p) : null;
  }

  // ---- Scripts --------------------------------------------------------------------------------------------
  /** Follow what a program runs. True when its content was followed, so the line itself needs no rule. */
  follow(program, word, args, stage, previous, at) {
    const { frame, place, nesting } = at, { shell } = frame, values = args.map(a => a.v);
    const copy = () => ({ ...place, stack: [] }), child = () => ({ ...frame, vars: new Map(frame.vars) });
    const nested = (text, kind, keep) => { this.run(text, kind, keep ? frame : child(), keep ? place : copy(), nesting + 1); return true; };
    const input = () => { // what arrives on standard input
      const file = stage.redirects.find(r => r.op === '<');
      if (file) return { file: this.expand(file.word.v, frame, place) };
      if (stage.here !== null) return { text: this.expand(stage.here, frame, place) };
      if (!previous) return null;
      const name = programName(previous.words[0]?.v ?? ''), rest = previous.words.slice(1).filter(w => !/^-/.test(w.v));
      if (previous.stage.here !== null) return { text: previous.stage.here };
      if (/^(?:cat|get-content|gc|type)$/.test(name) && rest.length) return { file: rest[0].v };
      if (/^(?:echo|printf|write-output)$/.test(name)) return { text: rest.map(w => w.v).join(' ').replace(/\\n/g, '\n') };
      return previous.words.length === 1 && previous.words[0].quoted ? { text: previous.words[0].v } : null;
    };
    const decoded = () => (/^(?:base64|openssl)$/.test(programName(previous?.words[0]?.v ?? '')) && previous.stage.content ? { text: previous.stage.content } : null);
    const feed = kind => { const got = decoded() ?? input(); if (!got) return false; if (got.file) this.script(got.file, kind, at); else if (kind === 'code' || kind === 'js') this.code(got.text, kind, child(), copy(), nesting + 1); else nested(got.text, kind); return true; };

    if (program === 'eval' || program === 'iex' || program === 'invoke-expression') {
      const file = /^\s*(?:Get-Content|gc|cat|type)\s+(?:-(?:Literal)?Path\s+)?(['"]?)([^'"\s|;]+)\1(?:\s+-Raw)?\s*$/i.exec(stage.subs[0] ?? '');
      if (file) { this.script(file[2], SHELL_OF[program], at, { keep: true }); return true; }
      return values.length ? nested(values.join(' '), SHELL_OF[program], true) : feed(SHELL_OF[program]);
    }
    if (program === 'su' || program === 'runuser') { const k = values.findIndex(v => /^(?:-[a-z]*c|--command)$/.test(v)); return k >= 0 && values[k + 1] ? nested(values[k + 1], 'bash') : false; }
    if (program === 'cmd') { const k = values.findIndex(v => /^\/[ck]/i.test(v)); if (k < 0) return feed('cmd'); const rest = [values[k].slice(2), ...values.slice(k + 1)].filter(Boolean); return nested(rest.join(' '), 'cmd'); }
    if (program === 'start' || program === 'start-process' || program === 'saps') return this.startProcess(program, args, at);
    if (program === 'pwsh' || program === 'powershell') {
      for (let k = 0; k < values.length; k++) {
        if (/^-(?:wd|workingdirectory)$/i.test(values[k])) { at = { ...at, place: { ...place, cwd: this.resolve(values[++k] ?? '$', place, shell) } }; continue; }
        if (/^-f(?:i|il|ile)?$/i.test(values[k])) { if (values[k + 1]) this.script(values[k + 1], 'powershell', at); return true; }
        if (/^-c(?:o|om|omm|omma|omman|ommand)?$/i.test(values[k])) return values[k + 1] === '-' ? feed('powershell') : nested(values.slice(k + 1).join(' '), 'powershell');
        if (/^-e(?:c|n|nc|nco\w*)?$/i.test(values[k])) { let text = ''; try { text = Buffer.from(values[k + 1] ?? '', 'base64').toString('utf16le'); } catch {} return nested(text, 'powershell'); }
        if (/^-(?:ExecutionPolicy|ep|ex|exec|WindowStyle|w|Version|OutputFormat|InputFormat|ConfigurationName|PSConsoleFile)$/i.test(values[k])) { k++; continue; }
        if (values[k].startsWith('-')) continue;
        if (/\.ps1$/i.test(values[k])) { this.script(values[k], 'powershell', at); return true; }
        return nested(values.slice(k).join(' '), 'powershell');
      }
      return feed('powershell');
    }
    if (SHELL_OF[program]) {
      for (let k = 0; k < values.length; k++) {
        if (/^-[a-z]*c[a-z]*$/.test(values[k])) return values[k + 1] ? nested(values[k + 1], 'bash') : true;
        if (/^(?:-o|-O|--rcfile|--init-file)$/.test(values[k])) { k++; continue; }
        if (values[k] === '-s' || values[k] === '-') break;
        if (/^[-+]/.test(values[k])) continue;
        if (values[k] === '$()' && stage.subs.length) return typeof stage.printed === 'string' ? nested(stage.printed, 'bash') : true; // bash <(...): the inside was already followed
        this.script(values[k], 'bash', at); return true;
      }
      return feed('bash');
    }
    if (program === 'source' || (word.v === '.' && args.length)) { this.script(values[0] ?? '', shell, at, { keep: true }); return true; }
    if (program === 'ssh' && stage.redirects.some(r => r.op === '<')) { const file = this.expand(stage.redirects.find(r => r.op === '<').word.v, frame, place); this.script(file, 'bash', { ...at, place: { cwd: null, stack: [] } }, { local: place }); return false; }

    const kind = LANGUAGE_OF.find(([re]) => re.test(program))?.[1];
    if (kind && !(program === 'bun' && /^(?:run|x|add|install|test)$/.test(values[0] ?? '') && !/\.[cm]?[jt]s$/.test(values[1] ?? ''))) {
      for (let k = 0; k < values.length; k++) {
        if (/^(?:-c|-e|-p|-pe|-E|--eval|--print)$/.test(values[k]) && !(values[k] === '-c' && kind === 'js')) { this.code(values[k + 1] ?? '', kind, child(), copy(), nesting + 1); return true; }
        if (values[k] === '-m' && kind === 'code') {
          const base = (values[k + 1] ?? '').replace(/\./g, '/'); if (!base || !place.cwd) return false;
          if (!this.script(`${base}.py`, 'code', at)) this.script(`${base}/__main__.py`, 'code', at); return false;
        }
        if (CODE_VALUE_FLAGS.has(values[k])) { k++; continue; }
        if (values[k] === '-') break;
        if (values[k].startsWith('-') || (/^(?:run|test)$/.test(values[k]) && /^(?:deno|bun)$/.test(program))) continue;
        for (const v of values.includes('--test') ? values.slice(k).filter(x => !x.startsWith('-')) : [values[k]]) this.script(v, kind, at);
        return true;
      }
      return feed(kind);
    }
    if (SQL_CLIENTS.has(program)) return this.sql(program, args, input(), at);
    if (program === 'diskpart') { const k = values.findIndex(v => /^\/s$/i.test(v)); const text = k >= 0 ? this.peek(values[k + 1] ?? '', place, shell) : null; if (text) this.step(`echo ${quote(text.replace(/\s+/g, ' ').slice(0, 4000))} | diskpart`, place, frame); return false; }
    if (PACKAGE_TOOLS.has(program)) return this.packageScript(program, values, at);
    // A file started by its own name.
    const name = fwd(word.v), kindByName = BY_EXTENSION[/\.(\w+)$/.exec(name)?.[1]?.toLowerCase()];
    if ((name.includes('/') && !unknownPart(name) && (kindByName || !/\.\w+$/.test(name)) && !/^\/(?:usr|bin|sbin|opt)\//.test(name)) || (kindByName && kindByName !== 'sql') || this.written.has(this.key(word.v, place, shell))) {
      return this.script(word.v, kindByName ?? null, at, { keep: shell === 'powershell' && kindByName === 'powershell' });
    }
    return false;
  }

  startProcess(program, args, at) {
    const { frame, place, nesting } = at, values = args.map(a => a.v);
    if (program === 'start' && frame.shell !== 'powershell') { const rest = args.filter(a => !/^\/\w+$/.test(a.v) && a.v !== ''); return rest.length ? !!this.follow(programName(rest[0].v), rest[0], rest.slice(1), { subs: [], redirects: [], here: null, blocks: [] }, null, at) : true; }
    let file, list = [], cwd = place.cwd;
    for (let k = 0; k < values.length; k++) {
      if (/^-FilePath$/i.test(values[k])) file = values[++k];
      else if (/^-(?:ArgumentList|Args)$/i.test(values[k])) while (values[k + 1] !== undefined && (!values[k + 1].startsWith('-') || args[k + 1].quoted)) list.push(values[++k]);
      else if (/^-WorkingDirectory$/i.test(values[k])) cwd = this.resolve(values[++k] ?? '$', place, frame.shell);
      else if (/^-(?:Verb|WindowStyle|RedirectStandard\w+|Credential)$/i.test(values[k])) k++;
      else if (!values[k].startsWith('-')) { if (file === undefined) file = values[k]; else list.push(values[k]); }
    }
    if (file) this.run([quote(fwd(file)), ...list].join(' '), 'bash', { ...frame, vars: new Map(frame.vars) }, { cwd, stack: [] }, nesting + 1);
    return true;
  }

  sql(program, args, input, at) {
    const { frame, place } = at, { shell } = frame, rest = []; let sql = null;
    for (let k = 0; k < args.length; k++) {
      const m = program === 'mysql' || program === 'mariadb' ? null : program === 'sqlcmd' ? /^(-i)(.*)$/.exec(args[k].v) : program === 'psql' || program === 'wrangler' || program === 'cf' ? /^(-f|--file)(?:=?(.*))$/.exec(args[k].v) : null;
      if (m) { const file = m[2] || args[++k]?.v; const text = file ? this.peek(file, place, shell) : null; if (text !== null) { sql = `${sql ?? ''}\n;${text}`; this.note(file, 'sql', text, at); } }
      else rest.push(args[k].v);
    }
    if (input?.file) { const text = this.peek(input.file, place, shell); if (text !== null) { sql = `${sql ?? ''}\n;${text}`; this.note(input.file, 'sql', text, at); } }
    const flat = sql && sqlWord(sql); if (!flat) return false;
    this.step([...hostWords(frame.vars).map(quote), program, ...rest.map(quote), program === 'wrangler' || program === 'cf' ? '--command' : program === 'sqlcmd' ? '-Q' : /^(?:mysql|mariadb)$/.test(program) ? '-e' : '-c', flat].join(' '), place, frame);
    return false;
  }

  packageScript(tool, values, at) {
    const { frame, place, nesting } = at; let cwd = place.cwd, k = 0;
    for (; k < values.length && values[k].startsWith('-'); k++) {
      const m = /^(--prefix|-C|--dir|--cwd)(?:=(.*))?$/.exec(values[k]);
      if (m) cwd = this.resolve(m[2] ?? values[++k] ?? '$', place, frame.shell); else if (/^(?:-F|--filter|-w|--workspace)$/.test(values[k])) return false;
    }
    let name = values[k]; const explicit = /^run(?:-script)?$|^rum$/.test(name ?? '');
    if (explicit) { k++; while (values[k]?.startsWith('-') && values[k] !== '--') { const m = /^(?:--prefix|-C|--dir)(?:=(.*))?$/.exec(values[k]); if (m) cwd = this.resolve(m[1] ?? values[++k] ?? '$', place, frame.shell); k++; } name = values[k]; }
    else if (name === 't') name = 'test';
    if (!name || !cwd || (!explicit && (OWN_COMMANDS.has(name) || (tool === 'npm' && !/^(?:test|start|stop|restart)$/.test(name))))) return false;
    const late = values.findIndex((v, n) => n > k && v === '--prefix'); if (late > 0 && !values.slice(k, late).includes('--')) cwd = this.resolve(values[late + 1] ?? '$', place, frame.shell);
    let dir = cwd, found = null;
    for (let up = 0; dir && up < 6 && !found; up++) {
      if (!this.packages.has(dir)) { let data = null; const text = this.read(`${dir.replace(/\/$/, '')}/package.json`); if (text) { try { data = JSON.parse(text).scripts ?? {}; } catch {} } this.packages.set(dir, data); }
      found = this.packages.get(dir); if (found || dir === folderOf(dir)) break; dir = folderOf(dir);
    }
    if (!found || typeof found[name] !== 'string') return false;
    const file = `${dir.replace(/\/$/, '')}/package.json`, chain = [...frame.chain, `${file}#${name}`];
    if (frame.chain.includes(`${file}#${name}`) || chain.length > this.limits.depth) return false;
    const extra = values.slice(k + 1).filter(v => v !== '--').map(quote).join(' ');
    for (const n of [`pre${name}`, name, `post${name}`]) {
      if (typeof found[n] !== 'string') continue;
      const text = n === name && extra ? `${found[n]} ${extra}` : found[n];
      this.scripts.push({ path: file, name: n, language: 'bash', text, folder: dir, depth: chain.length, truncated: false });
      this.run(text, 'bash', { ...frame, chain, vars: hostVars(frame.vars), dir }, { cwd: dir, stack: [] }, nesting + 1);
    }
    return false;
  }

  note(file, language, text, at) { this.scripts.push({ path: this.resolve(file, at.place, at.frame.shell) ?? fwd(file), language, text, folder: at.place.cwd, depth: at.frame.chain.length + 1, truncated: text.length >= this.limits.fileBytes }); }

  /** Open one script and follow it. Returns false when it cannot be read (no finding). */
  script(file, kind, at, { keep = false, local = at.place } = {}) {
    const { frame, place, nesting } = at, { shell } = frame;
    if (!file || file === '$()' || /(?:^|[\\/])\.env[\w.-]*$|\.(?:pem|key)$/i.test(file)) return false; // settings and keys hold no commands
    const own = this.written.get(this.key(file, local, shell)), path = own?.from ?? this.resolve(file, local, shell);
    const id = path ?? fwd(file), where = `${id}|${place.cwd}`;
    if (frame.chain.length >= this.limits.depth || this.scripts.length >= this.limits.scripts) { if (path || own) this.leave(own && !own.from ? own.content : this.raw(path), kind, 'skipped'); this.unseen.push({ path: id, reason: 'limit', writtenHere: !!own }); return false; }
    if (this.seen.has(where) && !own) return true;
    this.seen.add(where);
    const text = own && !own.from ? own.content : path ? this.read(path) : null;
    if (text === null || text === undefined) { this.unseen.push({ path: id, reason: own ? 'written by this command, text not visible' : path ? 'missing or unreadable' : 'name not known', writtenHere: !!own }); return !!own; }
    const long = path && !(own && !own.from) && text.length >= this.limits.fileBytes ? this.raw(path)?.slice(text.length) : null;
    const first = /^#!.*?\b(bash|sh|zsh|dash|ksh|python|node|pwsh|perl|ruby|deno|bun)[\d.]*\b/.exec(text)?.[1];
    const language = kind ?? (first ? SHELL_OF[first] ?? (/^(?:node|deno|bun)$/.test(first) ? 'js' : 'code') : own ? 'bash' : null);
    if (!language || language === 'sql') return false;
    this.leave(long, language);
    this.scripts.push({ path: id, language, text, folder: place.cwd, depth: frame.chain.length + 1, truncated: text.length >= this.limits.fileBytes });
    const next = { ...frame, chain: [...frame.chain, id], dir: path ? folderOf(path) : null, vars: keep ? frame.vars : hostVars(frame.vars) };
    const spot = keep ? place : { cwd: place.cwd, stack: [] };
    if (language === 'code' || language === 'js') this.code(text, language, next, spot, nesting + 1); else this.run(text, language, next, spot, nesting + 1);
    return true;
  }

  code(text, language, frame, place, nesting) {
    if (nesting > this.limits.nesting) return;
    this.active.push({ text, kind: 'code', from: 0 });
    for (const action of codeActions(text.slice(0, this.limits.fileBytes), language, frame.dir, () => place.cwd, this.home, this.work)) {
      if (this.out()) return;
      if ('cd' in action) place.cwd = action.cd === null ? null : this.resolve(action.cd, place, 'bash');
      else if (action.del) { const p = this.resolve(action.del, place, 'bash'); if (p) this.step(`rm -rf ${quote(p)}`, place, frame); }
      else if (action.call) this.step(action.call, place, frame);
      else this.run(action.run, 'bash', { ...frame, vars: new Map(action.vars) }, { cwd: action.cwd === undefined ? place.cwd : action.cwd === null ? null : this.resolve(action.cwd, place, 'bash'), stack: [] }, nesting + 1);
    }
    if (!this.out()) this.active.pop();
  }
}

function walk(command, options, onStep) {
  const w = new Walk(options, onStep), shell = options.shell === 'powershell' || options.shell === 'cmd' ? options.shell : 'bash';
  const cwd = options.cwd ? resolveFolder(options.cwd, null, w.home, shell) : null;
  if (typeof command === 'string' && command) w.run(command, shell, { shell, chain: [], dir: null, vars: new Map() }, { cwd, stack: [] });
  return w;
}

/**
 * The steps a command takes, each with its effective folder, and the scripts it would run.
 * options: { shell, cwd, home, readFile(path, maxBytes) -> string | null, limits }
 * Returns { steps: [{ text, shell, folder, script, depth }], scripts: [{ path, language, text, folder, depth, truncated }],
 *           unseen: [{ path, reason, writtenHere }], stopped: null | 'time' | 'work' | 'steps' }.
 */
export function inspectCommand(command, options = {}) {
  const { steps, scripts, unseen, stopped } = walk(command, options);
  return { steps, scripts, unseen, stopped };
}

/**
 * Ask the caller's own rule about every step. Returns { reason, folder, script, text } for the first hit, or null.
 * When a limit left text unread, `unscannedWipe(text, kind)` is asked about that text; `stopped` says which limit it was, and
 * the result has no `reason` when that text is clear. kind: 'shell', 'code' or 'skipped' (a script past the count or depth limit).
 * `isScriptWipe(text, language)`, when given, reads the whole text of each shell script the command would run.
 * `isPermanentWipe(text, shell)` returns a reason (or true) for a permanent wipe and null for anything else.
 */
export function findPermanentWipe(command, { isPermanentWipe, unscannedWipe, isScriptWipe, ...options }) {
  let hit = null;
  const w = walk(command, options, step => {
    const reason = isPermanentWipe(step.text, step.shell);
    if (reason) hit = { reason, folder: step.folder, script: step.script, text: step.text };
    return !!reason;
  });
  if (hit) return hit;
  for (const { path, language, text, folder } of isScriptWipe ? w.scripts : []) {
    const reason = language === 'code' || language === 'js' ? null : isScriptWipe(text, language);
    if (reason) return { reason, folder, script: path, text };
  }
  const limited = w.stopped !== null, left = [...w.skipped];
  if (limited) {
    for (const { text, kind, from } of w.active) left.push({ text: text.slice(from), kind });
    // Scripts named in the part that was not reached.
    let scripts = 0;
    for (const { text, kind } of [...left]) if (kind === 'shell') for (const m of text.matchAll(/(?:^|[\s;&|"'])((?:[\w.~-]*[\\/])*[\w.-]+\.(sh|bash|zsh|ps1|bat|cmd|py|pl|rb|[cm]?js))(?=["'\s;&|)]|$)/gim)) {
      const path = scripts < LIMITS.scripts ? w.resolve(m[1], { cwd: options.cwd ? resolveFolder(options.cwd, null, w.home) : null }, 'bash') : null;
      if (path && !w.scripts.some(x => x.path === path)) { scripts++; const body = w.raw(path), language = BY_EXTENSION[m[2].toLowerCase()]; if (body) left.push({ text: body, kind: language === 'code' || language === 'js' ? 'code' : 'shell' }); }
    }
  }
  if (!left.length) return null;
  const stopped = w.stopped ?? 'size';
  for (const { text, kind } of left) {
    const reason = unscannedWipe?.(text, kind);
    if (reason) return { reason, folder: null, script: null, text: '', stopped };
  }
  return limited ? { reason: null, folder: null, script: null, text: '', stopped } : null;
}
