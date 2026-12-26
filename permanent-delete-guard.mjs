// The "permanent delete" class (23 Dec 2026). Owner rule: unrecoverable deletes need Josh's exact words.
//
// One place that says whether a command line or an MCP tool call destroys something that cannot be brought
// back: a whole drive or home folder, a disk or volume, an online service / database / table / bucket /
// namespace / project / worker / repository, or a Drive file or the bin itself. It only classifies TEXT: it
// never runs, reads or deletes anything. The callers keep their existing approval path (protect-ward-flow.mjs:
// refuse, or ask through the CLAUDE_ALLOW_PROTECTED_DELETE prefix; shared-guard-adapter.mjs: ask, or park for Josh).
// Deliberately narrow: moving to the bin, ordinary file deletes, deploys and edits are not in this class, and a
// word that is only mentioned (echo, grep, commit message) is not a command.
// Mirror of the tool-call half: _permanent_delete_tool_reason in hooks-src/supermemory_hook.py.
import { homedir } from 'node:os';
import { builtinModules } from 'node:module';

const SUFFIX = ' This cannot be undone, so it needs Josh\'s exact words: tell him exactly what would be lost and wait for him to type the approval. Moving things to the bin is still allowed.';
const reason = what => `PERMANENT DELETE: ${what}.${SUFFIX}`;

// ---- Command lines ----------------------------------------------------------------------------------------
// Fast pre-filter only; it decides nothing.
export const PERMANENT_STEM = /(?:^|[^A-Za-z])(?:rm|rmdir|rd|ri|del|erase|remove-item|shred|unlink|rimraf|find|robocopy|format|format-volume|clear-disk|clear-recyclebin|remove-partition|diskpart|mkfs|wipefs|dd|x?delete|destroy|drop|truncate|purge|cleanup|dropdb|trash|rmtree|rmsync|gsutil|bq|gog|reset|emptytrash|empty-trash|rb|vssadmin|diskshadow|shadowcopy|win32_shadowcopy|wbadmin|disable-computerrestore|initialize-disk|mke2fs|mkntfs|mkdosfs|newfs|cryptsetup|hdparm|zpool|zfs|lvremove|vgremove|pvremove|diskutil|rsync|mv)(?![A-Za-z])/i;

const REMOVERS = new Set(['rm', 'rmdir', 'rd', 'ri', 'del', 'erase', 'remove-item', 'shred', 'unlink', 'rimraf']);
const CMD_STYLE = new Set(['rmdir', 'rd', 'del', 'erase']);
const WRAPPERS = new Set(['sudo', 'doas', 'command', 'exec', 'then', 'do', 'if', 'else', 'elif', 'time', 'nohup', 'env', '&', '.', 'call',
  'builtin', 'busybox', 'stdbuf', 'setsid', 'nice', 'ionice', 'timeout', 'xargs', 'npx', 'pnpx', 'bunx', 'start', 'wsl', '!']);
const WRAPPER_VALUE_FLAGS = new Set(['-u', '-g', '--user', '--group', '-n', '-I', '-s', '-k', '--signal']);
const LISTERS = new Set(['get-childitem', 'gci', 'ls', 'dir', 'find']);
const PIPE_FILTERS = new Set(['grep', 'egrep', 'findstr', 'rg', 'where-object', 'where', '?', 'select-object', 'select', 'select-string', 'head', 'tail', 'awk', 'sed']);
const CHANGE_DIR = new Set(['cd', 'set-location', 'sl', 'pushd', 'chdir', 'push-location']);

const base = token => String(token).replace(/^.*[\\/]/, '').replace(/(?!^)@[\w.^~-]*$/, '').replace(/\.(?:exe|cmd|bat|com|ps1)$/i, '').toLowerCase();
const fwd = value => String(value).replace(/\\+/g, '/');

// Top-level system folders, and the few inside them the computer cannot start or run without. /tmp and folders deeper than
// these (/opt/app/build, /var/tmp/x) are ordinary.
const SYSTEM_NAMES = ['bin', 'boot', 'dev', 'etc', 'home', 'lib', 'lib32', 'lib64', 'media', 'mnt', 'opt', 'proc', 'root', 'run', 'sbin', 'srv', 'sys', 'usr', 'var',
  'System', 'Library', 'Applications', 'Volumes', 'Users', 'private'];
const SYSTEM_FOLDER = new RegExp(String.raw`^(?:\/(?:${SYSTEM_NAMES.join('|')}|usr\/(?:bin|sbin|lib|lib64|libexec|local|share)|var\/lib|private\/(?:etc|var))|(?:[A-Z]:|\/(?:mnt\/|cygdrive\/)?[a-z])\/(?:Windows(?:\/System32)?|Program Files(?: \(x86\))?|ProgramData))$`, 'i');
/** A glob with no letter or digit of its own (`*`, `?*`, `[a-z]*`, `[!.]*`, `.*`) takes everything; `*.log` and `[0-9]*` do not. */
const matchesAll = glob => /[*?[]/.test(glob) && glob.length < 200 && (/^[*?.]+$/.test(glob) || glob.replace(/\[(?![\d-]+\])[^\]]*\]/g, '').replace(/[*?.]/g, '') === '');
const globTest = glob => new RegExp(`^${glob.replace(/\*+/g, '*').replace(/[.+^${}()|\\]/g, '\\$&').replace(/\[!/g, '[^').replace(/\[(?![^\]]*[^\]^]\])/g, '\\[').replace(/\*/g, '.*').replace(/\?/g, '.')}$`, 'i');

/** True when the argument names a whole drive, the filesystem root or a whole home or system folder (with or without a star). */
function isRootTarget(token) {
  let p = fwd(token).trim();
  if (!p) return false;
  p = p.replace(/^\/{1,2}[?.]\/(?=[A-Za-z]:)/, '');
  // Only "everything" globs act on the folder itself; `*.log` does not.
  p = p.replace(/^(?:[\w.]+\/)?FileSystem::/i, '');
  let previous, rounds = 0;
  do { previous = p; p = p.replace(/(^|\/)([^/]*)$/, (all, slash, last) => (matchesAll(last) ? slash : all)).replace(/(?!^)\/+$/, ''); } while (p !== previous && ++rounds < 50);
  if (p === '/') return true;
  if (p === '') return /[\\/]/.test(token); // "/*"
  if (/^[A-Za-z]:\/?$/.test(p)) return true;
  if (/^\/(?:mnt\/|cygdrive\/)?[a-z]$/i.test(p)) return true; // Git Bash, WSL and Cygwin drive roots
  if (/^(?:~|\$HOME|\$\{HOME\}|\$env:(?:USERPROFILE|HOME|SystemDrive|HOMEDRIVE)|%(?:USERPROFILE|SystemDrive|HOMEDRIVE|HOMEPATH)%)$/i.test(p)) return true;
  if (/^\/{1,2}(?:\?\/UNC\/)?[^/]+\/[a-z]\$$/i.test(p)) return true; // \\host\c$, the whole drive as a share
  if (/^~[a-z_][\w-]*$/i.test(p) || SYSTEM_FOLDER.test(p)) return true;
  const top = /^\/([^/]{1,40})$/.exec(p)?.[1];
  if (top && /[*?[]/.test(top) && SYSTEM_NAMES.some(n => globTest(top).test(n))) return true; // /u* takes /usr with it
  if (/^(?:(?:[A-Za-z]:|\/(?:mnt\/|cygdrive\/)?[a-z])?\/Users(?:\/[^/*]+)?|\/home(?:\/[^/*]+)?|\/root)$/i.test(p)) return true;
  return p.toLowerCase() === fwd(homedir()).toLowerCase();
}
const isBinTarget = token => /(?:^|\/)(?:\$Recycle\.Bin|\.local\/share\/Trash(?:\/(?:files|info))?|\.Trash)(?:\/(?:\*|\*\*))?\/?$/i.test(fwd(token));

const SQL_NAMES = String.raw`((?:[\w$."#]+)(?:\s*,\s*[\w$."#]+)*)`;
const TEMP_CREATE = /\bcreate\s+(?:(?:global|local)\s+)?temp(?:orary)?\s+table\s+(?:if\s+not\s+exists\s+)?([\w$."]+)/gi;
const ONLY_DROP = new RegExp(String.raw`^\s*drop\s+table\s+(?:if\s+exists\s+)?${SQL_NAMES}\s*(?:cascade|restrict)?\s*$`, 'i');
const ONLY_EMPTY = new RegExp(String.raw`^\s*(?:truncate\s+(?:table\s+)?|delete\s+from\s+)${SQL_NAMES}\s*$`, 'i');
const ONLY_DROP_DATABASE = /^\s*drop\s+database\s+(?:if\s+exists\s+)?["`]?([\w$-]+)["`]?\s*$/i;
// Names of throwaway databases: app_test, test-app, ci, tmp_1.
const TEST_DATABASE = /^(?:.*[_-])?(?:tests?|testing|tmp|temp|scratch|ci|e2e)(?:[_-]?\d+)?$|^(?:test|tmp|scratch|ci|e2e)[_-]/i;
// Statement by statement and without open-ended lookaheads, so the time stays in proportion to the text.
function statementsLoseData(text, testDatabases = false) {
  const temporary = new Set();
  const plain = name => name.trim().replace(/"/g, '').toLowerCase();
  const allTemporary = list => list.split(',').map(plain).every(n => /^(?:pg_temp\.|#)/.test(n) || temporary.has(n));
  for (const statement of text.split(';')) {
    const dropped = ONLY_DROP.exec(statement);
    if (dropped && allTemporary(dropped[1])) { for (const n of dropped[1].split(',')) temporary.delete(plain(n)); continue; }
    const emptied = ONLY_EMPTY.exec(statement);
    if (emptied && allTemporary(emptied[1])) continue;
    if (testDatabases && TEST_DATABASE.test(ONLY_DROP_DATABASE.exec(statement)?.[1] ?? '')) continue;
    if (/\bdrop\s+(?:table|database|schema|materialized\s+view)\b|(?:^|\bbegin\b)\s*truncate\b/i.test(statement)) return true;
    let last = -1;
    for (const m of statement.matchAll(/\bdelete\s+from\b/gi)) last = m.index;
    if (last >= 0 && !/\bwhere\b/i.test(statement.slice(last))) return true;
    for (const m of statement.matchAll(TEMP_CREATE)) temporary.add(plain(m[1]));
  }
  return false;
}
/** DROP TABLE/DATABASE/SCHEMA, TRUNCATE, or DELETE FROM with no WHERE. Comments and string literals do not count, nor
 *  does a temporary table (pg_temp, #name, or one this same SQL created). */
export function sqlLosesData(sql, testDatabases = false) {
  if (typeof sql !== 'string' || !sql) return false;
  const bare = sql.replace(/\/\*[\s\S]*?(?:\*\/|$)/g, ' ').replace(/--[^\n]*/g, ' ').replace(/'(?:[^']|'')*'/g, "''");
  return statementsLoseData(bare, testDatabases === true);
}

// Non-flag words, skipping the value of flags that take one.
const VALUE_FLAGS = new Set(['-c', '--config', '-e', '--env', '--name', '-p', '--project', '-s', '--service', '--environment',
  '--account-id', '--region', '-R', '--repo', '--zone', '--project-ref', '--location', '--profile', '--cwd', '--account', '-a', '--client']);
function positionals(args) {
  const out = [];
  for (let i = 0; i < args.length; i++) {
    if (args[i].startsWith('-')) { if (VALUE_FLAGS.has(args[i])) i++; continue; }
    out.push(args[i].toLowerCase());
  }
  return out;
}
const startsWith = (words, ...pattern) => pattern.every((p, i) => (Array.isArray(p) ? p.includes(words[i]) : words[i] === p));
const DELETE_WORDS = ['delete', 'remove', 'rm', 'destroy'];

function cloudCli(program, args) {
  const words = positionals(args);
  const local = args.includes('--local');
  if (program === 'wrangler' || program === 'cf') {
    if (local && !args.some(a => /^--remote(?:=(?:true|1))?$/i.test(a))) return null;
    if (words[0] === 'delete') return 'this deletes a Cloudflare Worker';
    if (startsWith(words, ['d1', 'queues', 'vectorize', 'containers'], 'delete')) return `this deletes a Cloudflare ${words[0]} resource`;
    if (startsWith(words, 'r2', 'bucket', 'delete')) return 'this deletes an R2 bucket';
    if (startsWith(words, 'kv', 'namespace', 'delete') || startsWith(words, 'kv:namespace', 'delete')) return 'this deletes a KV namespace';
    if (startsWith(words, 'pages', 'project', 'delete')) return 'this deletes a Pages project';
    if (startsWith(words, 'd1', 'execute') && args.some(a => /^--remote(?:=(?:true|1))?$/i.test(a)) && args.some(a => sqlLosesData(a.replace(/^--command=/, '')))) return 'this SQL drops or empties a live D1 table';
  } else if (program === 'railway') {
    if (words[0] === 'delete') return 'this deletes a Railway project';
    if (startsWith(words, ['volume', 'service', 'environment', 'env', 'bucket', 'database', 'project'], DELETE_WORDS)) return `this deletes a Railway ${words[0]}`;
  } else if (program === 'supabase') {
    if (startsWith(words, 'projects', 'delete')) return 'this deletes a Supabase project';
    if (startsWith(words, 'db', 'reset') && args.some(a => /^--(?:linked|db-url)(?:=|$)/.test(a))) return 'this wipes a hosted Supabase database';
    if (startsWith(words, 'storage', 'rm') && !local) return 'this removes hosted Supabase storage';
  } else if (program === 'gcloud') {
    const at = words.findIndex(w => w === 'delete');
    if (at > 0 && /(?:^| )(?:run (?:services|jobs)|sql (?:instances|databases)|storage buckets|projects|compute (?:disks|snapshots|images)|firestore databases|spanner (?:instances|databases)|bigtable instances|artifacts repositories|secrets)(?: |$)/.test(words.slice(0, at).join(' '))) return `this deletes a Google Cloud ${words.slice(Math.max(0, at - 2), at).join(' ')}`;
    if (startsWith(words.filter(w => w !== 'alpha' && w !== 'beta'), 'storage', 'rm') && args.some(a => /^(?:-r|-R|--recursive|--all-versions|-a)$/.test(a) || /^gs:\/\/[^/]+\/?(?:\*\*?)?$/.test(a))) return 'this removes Cloud Storage data';
  } else if (program === 'gsutil') {
    if (words[0] === 'rb' || (words.includes('rm') && args.some(a => /^-[A-Za-z]*[rRa]/.test(a) || /^gs:\/\/[^/]+\/?(?:\*\*?)?$/.test(a)))) return 'this removes Cloud Storage data';
  } else if (program === 'bq') {
    if (words[0] === 'rm' || (words[0] === 'query' && args.some(a => sqlLosesData(a)))) return 'this deletes BigQuery data';
  } else if (program === 'gh') {
    if (startsWith(words, 'repo', 'delete')) return 'this deletes a GitHub repository';
    if (words[0] === 'api' && /(?:^|\s)(?:-X\s*=?\s*|--method(?:\s+|=))["']?DELETE\b/i.test(args.join(' ')) && args.some(a => /^(?:https:\/\/api\.github\.com)?\/?repos\/[^/]+\/[^/?]+\/?$/i.test(a))) return 'this deletes a GitHub repository';
  }
  return null;
}

const DB_CLIENTS = new Set(['psql', 'mysql', 'mariadb', 'sqlcmd', 'cockroach', 'clickhouse-client', 'dropdb']);
const isLocalHost = host => /^(?:localhost|127(?:\.\d+){3}|\[?::1\]?|0\.0\.0\.0|\(local\)|\.|\/.*)$/i.test(host);
/** The hosts and database names a client's own arguments give; anything unreadable (`$DATABASE_URL`) counts as a remote host. */
function databaseTarget(args) {
  const hosts = [], names = [];
  const connection = value => {
    if (value.startsWith('$')) return hosts.push(value);
    const url = /^[a-z][\w+]*:\/\/(?:[^@/\s]*@)?(\[[^\]]*\]|[^:/?\s]*)(?::\d+)?(?:\/([^?\s]*))?/i.exec(value);
    if (url) { if (url[1]) hosts.push(url[1]); if (url[2]) names.push(url[2]); }
    for (const m of value.matchAll(/(?:^|[\s?&])host(?:addr)?=([^\s&]*)/gi)) hosts.push(m[1]);
    if (!url && !value.includes('=')) names.push(value);
  };
  for (let i = 0; i < args.length; i++) {
    const a = args[i];
    if (/^(?:-c|-e|-q|-Q|-f|-v|-o|-U|-u|-p|-P|-i|--command|--execute|--query|--file|--username|--user|--port|--set)$/.test(a)) { i++; continue; }
    const host = /^(?:-h|--host=|-S)(.+)$/.exec(a), db = /^(?:-d|--dbname=|--database=|-D)(.+)$/.exec(a);
    if (/^(?:-h|--host|-S)$/.test(a)) hosts.push(args[++i] ?? '$');
    else if (host) hosts.push(host[1]);
    else if (/^(?:-d|--dbname|--database|-D|--maintenance-db)$/.test(a)) connection(args[++i] ?? '$');
    else if (db) connection(db[1]);
    else if (!a.startsWith('-')) connection(a);
  }
  return { hosts, names };
}
// `via`: '' on this computer, 'container' inside a local container, 'remote' through ssh, a hosted service or a cluster.
function databaseCli(program, args, fed, env, via) {
  const { hosts, names } = databaseTarget(args);
  const inline = args.map(a => a.replace(/^--(?:command|execute|query)=|^-[ceQ](?=.)/, ''));
  if (!inline.some(a => /\\c(?:onnect)?\s/.test(a)) && !/\\c(?:onnect)?\s/.test(fed)) {
    const where = hosts.length ? hosts : env.host ? [env.host] : [];
    if (via === '' && where.length && where.every(isLocalHost)) return null; // an explicitly local database
    // A table inside a local container (docker exec, docker compose exec) with no other host named.
    if (via === 'container' && program !== 'dropdb' && where.every(isLocalHost) && !/\bdrop\s+(?:database|schema)\b/i.test([...inline, fed].join('\n'))) return null;
    if (via !== 'remote' && !where.length && names.length && names.every(n => TEST_DATABASE.test(n))) return null; // app_test and the like
  }
  if (program === 'dropdb') return 'this drops a whole database';
  const spare = via !== 'remote' && !hosts.some(h => !isLocalHost(h)) && (!env.host || isLocalHost(env.host));
  return sqlLosesData(inline.join(';\n'), spare) || sqlLosesData(fed, spare) ? 'this SQL drops or empties a table or database' : null;
}

function driveCli(program, args) {
  const words = positionals(args);
  if (program === 'rclone') {
    const sub = words[0];
    if (!['purge', 'delete', 'deletefile', 'cleanup'].includes(sub)) return null;
    // Only a remote (name:path). A plain local path, including a drive letter, is an ordinary file delete.
    if (!args.some(a => !a.startsWith('-') && /^(?:[^/\\:]{2,}|:[a-z]+[^:]*):/i.test(a))) return null;
    if (sub !== 'cleanup' && args.some(a => /^--drive-use-trash(?:=true)?$/i.test(a))) return null;
    return sub === 'cleanup' ? 'rclone cleanup empties the remote\'s bin' : `rclone ${sub} removes remote files (add --drive-use-trash to send Drive files to the bin instead)`;
  }
  if (program === 'gog' || program === 'gws' || program === 'gdrive') {
    if (program !== 'gdrive' && !words.includes('drive') && !words.includes('files')) return null;
    if (words.some(w => ['permissions', 'comments', 'replies', 'unshare', 'revisions', 'gmail', 'calendar'].includes(w))) return null;
    if (words.some(w => /^(?:empty-?trash|emptytrash|purge)$/.test(w))) return 'this empties the Drive bin';
    if (words.some(w => ['delete', 'del', 'rm', 'remove'].includes(w))) return 'this deletes Drive files';
  }
  if (program === 'trash-empty' || (program === 'gio' && args.includes('--empty'))) return 'this empties the bin';
  return null;
}

function diskCommand(program, args, context) {
  if (args.some(a => /^(?:-whatif|--help|\/\?)$/i.test(a))) return null;
  if (program === 'format' && args.some(a => /^[A-Za-z]:[\\/]?$/.test(a))) return 'this formats a drive';
  if (['format-volume', 'clear-disk', 'remove-partition', 'initialize-disk', 'reset-physicaldisk'].includes(program)) return `${program} erases a disk or volume`;
  const words0 = args.filter(a => !a.startsWith('-')).map(a => a.toLowerCase()), image = /\.(?:img|iso|raw|bin|qcow2)$/i.test(words0.at(-1) ?? '');
  if (program === 'cryptsetup' && /^(?:erase|lukserase|luksformat|reencrypt)$/.test(words0[0] ?? '') && !image) return 'this wipes an encrypted disk';
  if (program === 'hdparm' && args.some(a => /^--(?:security-erase|trim-sector|write-sector|make-bad-sector)/.test(a))) return 'this erases a disk';
  if ((program === 'zpool' || program === 'zfs') && words0[0] === 'destroy' && !args.some(a => /^-[a-z]*n/.test(a))) return 'this destroys a storage pool or file system';
  if (/^(?:lv|vg|pv)remove$/.test(program) && words0.length && !args.some(a => /^(?:-t|--test)$/.test(a))) return 'this removes a disk volume';
  if (program === 'diskutil' && /^(?:erase|reformat|partitiondisk|secureerase|zerodisk|randomdisk|(?:apfs|cs|corestorage) (?:delete|erase))/.test(words0.join(' '))) return 'this erases a disk';
  if (/^(?:mkfs(?:\.[a-z0-9]+)?|mke2fs|mkntfs|mkdosfs|newfs(?:_\w+)?)$/.test(program) || program === 'wipefs') {
    const target = args.filter(a => !a.startsWith('-')).at(-1) ?? '';
    return target && !/\.(?:img|iso|raw|bin)$/i.test(target) ? 'this formats or wipes a disk' : null;
  }
  if (program === 'dd' && args.some(a => /^of=(?:\/dev\/(?:sd|nvme|hd|vd|disk|mmcblk)|\\\\\.\\PhysicalDrive)/i.test(a))) return 'this overwrites a disk';
  // Restore points and shadow copies: the PC's own way back.
  const words = args.join(' ');
  if ((program === 'vssadmin' && /\bdelete\s+shadows\b|\bresize\s+shadowstorage\b/i.test(words)) ||
      (program === 'diskshadow' && (args.some(a => /^[-/]s$/i.test(a)) || /\bdelete\s+shadows\b/i.test(context))) ||
      (program === 'wmic' && /\bshadowcopy\b.*\bdelete\b/i.test(words)) ||
      (program === 'wbadmin' && /^delete\b/i.test(words)) || program === 'disable-computerrestore' ||
      (['remove-ciminstance', 'remove-wmiobject'].includes(program) && /win32_shadowcopy/i.test(context))) {
    return 'this deletes restore points or backups on this computer';
  }
  if (program === 'diskpart' && (args.some(a => /^\/s$/i.test(a)) || /\bclean\b|\bdelete\s+(?:partition|volume|disk)\b|\bformat\b/i.test(context))) return 'this diskpart run can erase a disk';
  return null;
}

const JS_RUNNERS = new Set(['pnpm', 'yarn', 'npm', 'bun']);
const JS_VALUE_FLAGS = new Set(['--filter', '-F', '--filter-prod', '-C', '--dir', '--prefix', '--cwd', '--workspace', '-p', '--package']);
// Package tools run a project's own binary by bare name (`pnpm wrangler ...`); only these names matter here.
const DIRECT_BINS = new Set(['wrangler', 'cf', 'railway', 'supabase', 'rimraf', 'gcloud', 'rclone']);
const CONTAINER_VALUE_FLAGS = new Set(['-u', '--user', '-e', '--env', '--env-file', '-w', '--workdir', '--name', '-v', '--volume', '-p', '--publish',
  '--network', '--net', '--entrypoint', '--index', '--platform', '--mount', '-f', '--file', '--project-name', '-H', '--host', '--context', '-l', '--label']);
const SERVICE_VALUE_FLAGS = new Set(['-s', '--service', '-e', '--environment', '-p', '--project', '-n', '--namespace', '-c', '--container', '--context']);
const skipFlags = (tokens, i, valued) => { while (i < tokens.length && tokens[i].startsWith('-')) i += tokens[i] !== '--' && valued.has(tokens[i]) ? 2 : 1; return i; };

/** Where `docker run -v / --mount` puts a whole drive, root or home folder of this computer: [{ from, to }]. Read-only mounts do not count. */
function rootMounts(flags) {
  const out = [];
  flags.forEach((t, k) => {
    const volume = /^(?:-v|--volume)$/.test(t) ? flags[k + 1] : /^(?:-v=?|--volume=)(.+)$/.exec(t)?.[1];
    const mount = t === '--mount' ? flags[k + 1] : /^--mount=(.+)$/.exec(t)?.[1];
    let from, to, options = '';
    if (volume) [, from, to, options = ''] = /^((?:[A-Za-z]:(?=[\\/]))?[^:]*):([^:]+)(?::(.*))?$/.exec(volume) ?? [];
    else if (mount) {
      const parts = new Map(mount.split(',').map(p => { const at = p.indexOf('='); return at < 0 ? [p, 'true'] : [p.slice(0, at), p.slice(at + 1)]; }));
      from = parts.get('source') ?? parts.get('src'); to = parts.get('target') ?? parts.get('dst') ?? parts.get('destination');
      if (/^(?:true|1)$/.test(parts.get('readonly') ?? parts.get('ro') ?? '')) options = 'ro';
    }
    if (from && to && !/\bro\b/.test(options) && isRootTarget(from)) out.push({ from: fwd(from).replace(/\/$/, ''), to: to.replace(/(?!^)\/$/, '') });
  });
  return out;
}

/** Strip wrappers (sudo, env X=1, xargs, npx, pnpm exec, railway run, docker exec ...) and return { program, args, at, via }. */
function programOf(tokens) {
  let i = 0, via = '';
  const mounts = [];
  while (i < tokens.length) {
    const word = tokens[i].toLowerCase(), name = base(word);
    if (/^(?:\$env:)?[A-Za-z_]\w*=/.test(tokens[i])) { i++; continue; }
    if (JS_RUNNERS.has(name)) {
      let j = skipFlags(tokens, i + 1, name === 'npm' ? new Set([...JS_VALUE_FLAGS, '-w']) : JS_VALUE_FLAGS);
      if (name === 'yarn' && tokens[j] === 'workspace') j += 2;
      const sub = tokens[j] ?? '';
      if (/^(?:exec|dlx|x)$/i.test(sub)) i = skipFlags(tokens, j + 1, JS_VALUE_FLAGS);
      else if (/^run(?:-script)?$/i.test(sub) && DIRECT_BINS.has(base(tokens[j + 1] ?? ''))) i = j + 1;
      else if (DIRECT_BINS.has(base(sub))) i = j;
      else break;
      continue;
    }
    if (name === 'npx' || name === 'pnpx' || name === 'bunx') { i = skipFlags(tokens, i + 1, JS_VALUE_FLAGS); continue; }
    if (name === 'railway') {
      const j = skipFlags(tokens, i + 1, SERVICE_VALUE_FLAGS);
      if (/^connect$/i.test(tokens[j] ?? '')) return { program: 'psql', args: [], at: j, via: 'remote' };
      if (!/^(?:run|ssh)$/i.test(tokens[j] ?? '')) break;
      via = 'remote'; i = skipFlags(tokens, j + 1, SERVICE_VALUE_FLAGS); continue;
    }
    if (name === 'docker' || name === 'podman' || name === 'docker-compose') {
      let j = skipFlags(tokens, i + 1, CONTAINER_VALUE_FLAGS);
      if (tokens[j] === 'compose' || tokens[j] === 'container') j = skipFlags(tokens, j + 1, CONTAINER_VALUE_FLAGS);
      if (tokens[j] !== 'exec' && tokens[j] !== 'run') break;
      if (via !== 'remote') via = tokens.slice(i, j).some(t => /^(?:-H|--host|--context)(?:=|$)/.test(t)) ? 'remote' : 'container';
      const image = skipFlags(tokens, j + 1, CONTAINER_VALUE_FLAGS), flags = tokens.slice(i, image);
      mounts.push(...rootMounts(flags));
      const entry = flags.map((t, k) => (t === '--entrypoint' ? flags[k + 1] : /^--entrypoint=(.+)$/.exec(t)?.[1])).find(Boolean);
      if (entry) return { program: base(entry), args: tokens.slice(image + 1), at: image, via, mounts };
      i = image + 1; continue; // the container or image itself
    }
    if (name === 'kubectl' || name === 'oc') {
      const j = skipFlags(tokens, i + 1, SERVICE_VALUE_FLAGS);
      if (tokens[j] !== 'exec') break;
      const dashes = tokens.indexOf('--', j);
      via = 'remote'; i = dashes > 0 ? dashes + 1 : skipFlags(tokens, j + 1, SERVICE_VALUE_FLAGS) + 1; continue;
    }
    if (['doppler', 'op', 'infisical', 'dotenv', 'aws-vault', 'heroku'].includes(name) && tokens.includes('--', i)) { via = 'remote'; i = tokens.indexOf('--', i) + 1; continue; }
    if (name === 'chroot') { i = skipFlags(tokens, i + 1, WRAPPER_VALUE_FLAGS) + 1; continue; }
    if (WRAPPERS.has(name) || WRAPPERS.has(word)) i++;
    else break;
    while (i < tokens.length && (tokens[i].startsWith('-') || /^\d+[smhd]?$/.test(tokens[i]))) i += WRAPPER_VALUE_FLAGS.has(tokens[i]) ? 2 : 1;
  }
  if (i >= tokens.length) return null;
  // `railway ssh "psql ..."`: a whole command line handed on as one word.
  if (via && i === tokens.length - 1 && /\s/.test(tokens[i])) return { program: 'sh', args: ['-c', tokens[i]], at: i, via, mounts };
  return { program: base(tokens[i]), args: tokens.slice(i + 1).filter(a => !/^\d?>/.test(a)), at: i, via, mounts };
}

// The command text a shell wrapper hands on (`cmd /c ...`, `pwsh -c ...`, `bash -lc ...`, `ssh host ...`, `iex ...`).
function nested(program, args) {
  if (program === 'cmd') {
    const i = args.findIndex(a => /^\/[ck]$/i.test(a));
    return i >= 0 ? [args.slice(i + 1).join(' '), 'powershell'] : null;
  }
  if (program === 'powershell' || program === 'pwsh') {
    const i = args.findIndex(a => /^-(?:c|co|com|comm|comma|comman|command)$/i.test(a));
    return i >= 0 ? [args.slice(i + 1).join(' '), 'powershell'] : null;
  }
  if (program === 'bash' || program === 'sh' || program === 'zsh' || program === 'dash') {
    const i = args.findIndex(a => /^-[a-z]*c$/.test(a));
    return i >= 0 && args[i + 1] ? [args[i + 1], 'bash'] : null;
  }
  if (program === 'su' || program === 'runuser') {
    const i = args.findIndex(a => /^(?:-[a-z]*c|--command)$/.test(a)), joined = args.map(a => /^--command=([\s\S]*)$/.exec(a)?.[1]).find(Boolean);
    return joined ? [joined, 'bash'] : i >= 0 && args[i + 1] ? [args[i + 1], 'bash'] : null;
  }
  if (program === 'ssh') {
    let i = 0;
    while (i < args.length && args[i].startsWith('-')) i += /^-[bcDEeFIiJLlmOopQRSWw]$/.test(args[i]) ? 2 : 1;
    return args.length > i + 1 ? [args.slice(i + 1).join(' '), 'bash'] : null;
  }
  if (program === 'iex' || program === 'invoke-expression' || program === 'eval') return [args.join(' '), program === 'eval' ? 'bash' : 'powershell'];
  return null;
}

/** Does this command, handed one file at a time (find -exec, xargs), delete it? */
function deletesWhatItIsGiven(tokens, segments, depth = 0) {
  const found = tokens.length ? programOf(tokens) : null;
  if (!found || depth > 3) return false;
  if (REMOVERS.has(found.program) || (found.program === 'mv' && found.args.at(-1) === '/dev/null')) return true;
  const inner = nested(found.program, found.args);
  return !!inner && segments(inner[0], inner[1]).some(t => deletesWhatItIsGiven(t, segments, depth + 1));
}
// A find test whose value lets everything through narrows nothing.
const FIND_TEST = /^-(?:i?name|i?path|i?wholename|i?regex|newer\w*|[amc](?:time|min)|size|empty|user|group)$/;
function testNarrows(flag, value = '') {
  if (flag === '-empty') return true;
  if (/regex$/.test(flag)) return !/^[.^$*+?/]*$/.test(value);
  if (/name$|path$/.test(flag)) return !(value.includes('*') && (matchesAll(value.replace(/^\.?\/(?=.)/, '')) || isRootTarget(value)));
  if (/time$|min$/.test(flag)) return !/^\+0+$|^-\d{5,}$/.test(value) || (/min$/.test(flag) && /^-\d{5,6}$/.test(value));
  if (flag === '-size') return !/^\+0+\w?$|^-\d{3,}[GT]$/.test(value);
  if (/^-newer.t$/.test(flag)) return !/^@0|^(?:19|200)\d/.test(value);
  return !(/^-(?:user|group)$/.test(flag) && /^(?:root|0|\$\{?(?:USER|LOGNAME|UID)\}?|\$\((?:whoami|id -un)\))$/.test(value));
}
/** Read a find expression in order. `wild`: a delete is reached before any test narrows it; `narrow`: what is printed is narrowed. */
function readFind(args, segments) {
  let i = 0;
  const branchesOf = (outer, depth) => {
    let narrow = outer, every = true, wild = false, not = false;
    while (i < args.length) {
      const a = args[i++];
      if (a === ')') break;
      if (a === '!' || a === '-not') { not = !not; continue; }
      if (a === '-o' || a === '-or' || a === ',') { every &&= narrow; narrow = outer; not = false; continue; }
      if (a === '(' && depth < 50) { const group = branchesOf(narrow, depth + 1); wild ||= group.wild; narrow ||= !not && group.narrow; }
      else if (FIND_TEST.test(a)) { const value = a === '-empty' ? '' : args[i++]; if (!not && testNarrows(a, value)) narrow = true; }
      else if (a === '-delete') wild ||= !narrow;
      else if (/^-(?:exec|execdir|ok|okdir)$/.test(a)) {
        const from = i; while (i < args.length && args[i] !== ';' && !(args[i] === '+' && args[i - 1] === '{}')) i++;
        if (!narrow && deletesWhatItIsGiven(args.slice(from, i++), segments)) wild = true;
      }
      not = false;
    }
    return { wild, narrow: every && narrow };
  };
  return branchesOf(false, 0);
}
const RSYNC_VALUE_FLAGS = new Set(['-e', '--rsh', '--exclude', '--include', '--filter', '-f', '--exclude-from', '--include-from', '--files-from', '--log-file', '-T', '--temp-dir', '--backup-dir', '--bwlimit', '--port', '--password-file', '-B', '-M', '--rsync-path', '--max-delete', '--chmod', '--chown', '--out-format', '--timeout', '--link-dest']);
function mirrorTarget(args) { // where rsync --delete removes what the source lacks, or null
  if (!args.some(a => /^--del(?:ete(?:-\w+)*)?$/.test(a)) || args.some(a => /^-[a-zA-Z]*n[a-zA-Z]*$/.test(a))) return null;
  const plain = [];
  for (let i = 0; i < args.length; i++) { if (RSYNC_VALUE_FLAGS.has(args[i])) i++; else if (!args[i].startsWith('-')) plain.push(args[i]); }
  if (plain.length < 2) return null;
  const to = plain.at(-1).replace(/^[^/:]{2,}::?/, '');
  return to === '' ? '~' : /^\/(?:mnt|media|Volumes)\/?$/i.test(to) ? null : to; // a backup disk is usually mounted there
}

// Deletes written as code, and Drive calls made from a script or an HTTP client.
const CODE_ROOT_DELETE = /(?:rmtree|rmSync|rmdirSync|\[(?:System\.)?IO\.Directory\]::Delete)\s*\(\s*r?(['"])((?:(?!\1).)*)\1/gi;
const CODE_DRIVE_DELETE = /\bdrive[\w.()]{0,40}\.files(?:\(\))?\.(?:delete|emptyTrash)\s*\(|\bfiles(?:\(\))?\.emptyTrash\s*\(/i;
const HTTP_DRIVE_DELETE = /^(?=[^\n]*(?:-X\s*=?\s*|--request[\s=]+|-Method\s+)["']?DELETE\b)[^\n]*googleapis\.com\/(?:upload\/)?drive\/v\d\/(?:files|drives)\//i;

/** A delete call that sits inside a string the code only prints or keeps. Code that can run a string gets no such benefit. */
function onlyQuotedInCode(text, at) {
  if (!/\b(?:print|puts|console\.\w+|logg?(?:er|ing)?\.\w+|write)\b/.test(text) || /\b(?:exec\w*|eval|compile|system|popen|subprocess|spawn\w*|Function|sh|bash)\b/i.test(text)) return false;
  const line = text.slice(Math.max(0, at - 400), at).split('\n').at(-1);
  return /[=(,[+:]\s*[rbfu]{0,2}(\\?(?:"{3}|'{3}|["'`]))(?:(?!\1)[^\n])*$/i.test(line);
}

// What the caller falls back to for text the step-by-step reading did not get to. One pass, no judgement of targets.
const SHELL_DELETE_WORD = /(?:^|[\s;&|("'`=])(?:rm|rmdir|rd|ri|del|erase|remove-item|shred|unlink|rimraf|mkfs(?:\.\w+)?|mke2fs|wipefs|blkdiscard|dropdb|format-volume|clear-disk|initialize-disk|clear-recyclebin|rmtree|rmsync)(?![\w-])|(?:^|\s)-delete\b|\s--delete\b|\bof=\/dev\/(?!null)|\bdrop\s+(?:table|database|schema)\b|(?:^|[\s;&|])(?:format\s+[a-z]:|(?:wrangler|railway|gcloud|supabase)\s[^\n]{0,80}\bdelete\b|rclone\s+(?:purge|delete)\b)/im;
const ROOT_WORD = /(?:^|[\s"'`=(])(?:\/|~|\$HOME|\$\{HOME\}|\$env:USERPROFILE|%USERPROFILE%|[A-Za-z]:)[\\/]*\**(?=["'`\s;&|)]|$)/im;
const CODE_WIPE = /\b(?:rmtree|rmSync|rmdirSync|rm_rf?|rm|rimraf|emptyDirSync|removeSync)\s*\(\s*r?(?:(["'`])(?:\/|~|[A-Za-z]:[\\/]*)\**\1|(?:os\.)?homedir\(\)\s*[,)]|Path\.home\(\)\s*[,)])|["'`]\s*(?:sudo\s+)?rm\s+-\w*r\w*\s+(?:\/|~|\$HOME)\/?\**\s*["'`]/i;
/**
 * The reason to stop for text that was too long to follow, or null when it holds no delete words. `kind`: 'code' (Python,
 * JavaScript: a delete call on a root path, because big bundles hold delete calls of their own), 'skipped' (a shell script
 * past the count or depth limit: a delete word and a root path), otherwise any delete word.
 */
export function unscannedDeleteReason(text, kind = 'shell') {
  const hit = kind === 'code' ? CODE_WIPE.test(text) : SHELL_DELETE_WORD.test(text) && (kind !== 'skipped' || ROOT_WORD.test(text));
  return hit ? 'PERMANENT DELETE CHECK: this is too long to check in full, and the part that was not checked has delete commands in it. Split it into smaller commands or scripts, or run the delete on its own with the exact folder written out.' : null;
}

// ---- Here-documents ---------------------------------------------------------------------------------------
// A here-document body is text (a commit message, a pull request body, a file) unless something runs it: a shell, an
// interpreter or a SQL client in the same pipeline, around the substitution it sits in, or later in the same command
// through the file or variable it was put in. The scan follows quotes, comments, arithmetic and nested $( ), so a `<<`
// inside quotes or a comment hides nothing; anything it cannot follow is left in place and inspected.
const RUNS_INPUT = new Set(['bash', 'sh', 'zsh', 'dash', 'ksh', 'ash', 'fish', 'pwsh', 'powershell', 'cmd', 'node', 'deno', 'bun', 'tsx', 'ts-node', 'py',
  'perl', 'ruby', 'php', 'lua', 'tclsh', 'osascript', 'rscript', 'awk', 'gawk', 'psql', 'mysql', 'mariadb', 'sqlcmd', 'cockroach', 'clickhouse-client',
  'sqlite3', 'duckdb', 'ssh', 'eval', 'source', 'iex', 'invoke-expression', 'xargs', 'parallel', 'su', 'at', 'batch', 'crontab', 'diskpart', 'diskshadow']);
const TEXT_SINKS = new Set(['git', 'gh', 'cat', 'tee', 'grep', 'egrep', 'rg', 'sed', 'jq', 'yq', 'head', 'tail', 'sort', 'uniq', 'wc', 'tr', 'cut', 'diff',
  'echo', 'printf', 'mkdir', 'touch', 'curl', 'base64', 'fold', 'fmt', 'nl', 'column']);
const runsInput = word => RUNS_INPUT.has(word) || /^py(?:thon|py)[\d.]*$/.test(word);

function scanHeredocs(text) {
  const pipes = [], docs = [];
  const openPipe = parent => { const p = { text: '', parent, writesProcess: false }; pipes.push(p); return p; };
  const stack = [{ close: '', pipe: openPipe(null) }];
  const top = () => stack[stack.length - 1];
  let waiting = [], i = 0;
  const open = close => { const { pipe } = top(); pipe.text += '$()'; stack.push({ close, pipe: openPipe(pipe) }); };
  const arithmeticEnd = from => { // `((`...`))` on one line, or -1
    let level = 0;
    for (let k = from; k < text.length && k < from + 2000 && text[k] !== '\n'; k++) {
      if (text[k] === '(') level++;
      else if (text[k] === ')' && --level === 0) return text[k - 1] === ')' ? k + 1 : -1;
    }
    return -1;
  };
  while (i < text.length) {
    const c = text[i], here = top();
    if (c === '\\') { here.pipe.text += text.slice(i, i + 2); i += 2; continue; }
    if (c === '`') { if (here.close === '`') stack.pop(); else open('`'); i++; continue; }
    if (c === '$' && text[i + 1] === '(') {
      const end = text[i + 2] === '(' ? arithmeticEnd(i + 1) : -1;
      if (end > 0) { here.pipe.text += '0'; i = end; } else { open(')'); i += 2; }
      continue;
    }
    if (here.close === '"') { here.pipe.text += c; if (c === '"') stack.pop(); i++; continue; }
    if (c === '"') { here.pipe.text += c; stack.push({ close: '"', pipe: here.pipe }); i++; continue; }
    if (c === "'") {
      let end = i + 1;
      if (text[i - 1] === '$') { while (end < text.length && text[end] !== "'") end += text[end] === '\\' ? 2 : 1; } else end = text.indexOf("'", i + 1);
      if (end < 0 || end >= text.length) return null;
      here.pipe.text += text.slice(i, end + 1); i = end + 1; continue;
    }
    if (c === '#' && (i === 0 || /[\s;&|(]/.test(text[i - 1]))) { while (i < text.length && text[i] !== '\n') i++; continue; }
    if (c === '(') {
      const end = text[i + 1] === '(' ? arithmeticEnd(i) : -1;
      if (end > 0) { i = end; continue; }
      if (text[i - 1] === '>') here.pipe.writesProcess = true;
      open(')'); i++; continue;
    }
    if (c === ')') { if (here.close === ')') stack.pop(); else here.pipe.text += c; i++; continue; }
    if (c === '<' && text[i + 1] === '<') {
      if (text[i + 2] === '<') { here.pipe.text += '<<<'; i += 3; continue; }
      const start = i; i += 2;
      const tabs = text[i] === '-'; if (tabs) i++;
      while (text[i] === ' ' || text[i] === '\t') i++;
      let word = '', quoted = false;
      while (i < text.length && !/[\s;&|<>()]/.test(text[i])) {
        if (text[i] === '\\') { quoted = true; word += text[i + 1] ?? ''; i += 2; continue; }
        if (text[i] === '"' || text[i] === "'") {
          const end = text.indexOf(text[i], i + 1); if (end < 0) return null;
          quoted = true; word += text.slice(i + 1, end); i = end + 1; continue;
        }
        word += text[i++];
      }
      if (!word || stack.some(s => s.close === '`')) return null;
      const doc = { start, opEnd: i, tabs, word, quoted, pipe: here.pipe };
      docs.push(doc); waiting.push(doc); here.pipe.text += ' '; continue;
    }
    if (c === '\n') {
      i++;
      for (const doc of waiting) {
        doc.bodyStart = i; doc.bodyEnd = -1;
        while (i < text.length) {
          let end = text.indexOf('\n', i); if (end < 0) end = text.length;
          let line = text.slice(i, end).replace(/\r$/, '');
          const indent = doc.tabs ? line.length - line.replace(/^\t+/, '').length : 0;
          line = line.slice(indent);
          if (line === doc.word) { doc.bodyEnd = i; i = Math.min(end + 1, text.length); break; }
          // `$(cat <<E ... E)`: bash also ends the body there.
          if (stack.length > 1 && line.startsWith(`${doc.word})`)) { doc.bodyEnd = i; i += indent + doc.word.length; break; }
          i = end + 1;
        }
        if (doc.bodyEnd < 0) return null;
        doc.after = i;
      }
      waiting = [];
      if (!/\|\s*$/.test(here.pipe.text.slice(-8))) here.pipe = openPipe(here.pipe.parent);
      continue;
    }
    const redirect = c === '&' && (/[<>]/.test(text[i - 1] ?? '') || text[i + 1] === '>');
    if (c === ';' || (c === '&' && !redirect) || (c === '|' && text[i + 1] === '|')) { i += text[i + 1] === c ? 2 : 1; here.pipe = openPipe(here.pipe.parent); continue; }
    here.pipe.text += c; i++;
  }
  return stack.length === 1 && !waiting.length ? { pipes, docs } : null;
}

/**
 * Split a Bash command from the here-document bodies that are only text. Returns the command without those bodies, the
 * commands an unquoted body still runs ($(...) and backticks), and the bodies that something executes (left in the text).
 */
export function splitHeredocs(text, { segments, substitutions }) {
  if (typeof text !== 'string' || !text.includes('<<')) return { text, expansions: '', live: '' };
  const found = scanHeredocs(text);
  if (!found) return { text, expansions: '', live: text };
  const { pipes, docs } = found;
  if (!docs.length) return { text, expansions: '', live: '' };
  const closesBlock = p => /^\s*(?:[})]|done\b|fi\b|esac\b)/.test(p.text);
  for (const p of pipes) {
    p.text = p.text.replace(/\$\{(\w+)\}/g, '$$$1').replace(/&?>[>|]?&?|<&?/g, m => ` ${m[0] === '<' ? '<' : '>'} `);
    p.parts = segments(p.text, 'bash').map(tokens => ({ tokens, found: programOf(tokens) }));
    p.runs = p.writesProcess || p.parts.some(({ tokens, found: f }) => f && (runsInput(f.program) || (!TEXT_SINKS.has(f.program) && tokens.some(t => runsInput(base(t))))));
  }
  const defines = name => new RegExp(String.raw`(?:^|[\s;])(?:function\s+)?${name.replace(/[^\w-]/g, '\\$&')}\s*(?:\(\s*\)|\{)`).test(text);
  const blockRuns = pipes.some(p => p.runs && closesBlock(p));
  const isLive = doc => {
    const own = doc.pipe;
    if (blockRuns || closesBlock(own) || own.parts.some(({ found: f }) => !f || (!TEXT_SINKS.has(f.program) && defines(f.program)))) return true;
    const names = new Set();
    for (let p = own; p; p = p.parent) {
      if (p.runs) return true;
      for (const m of p.text.matchAll(/(?:^|\s)([A-Za-z_]\w*)\+?=/g)) names.add(`$${m[1]}`); // X=$(cat <<E ...)
    }
    for (const { tokens, found: f } of own.parts) {
      tokens.forEach((t, k) => { if (t === '>' && tokens[k + 1] && !/^\d+$/.test(tokens[k + 1])) names.add(tokens[k + 1].replace(/^.*[\\/]/, '')); });
      if (['tee', 'dd', 'cp', 'install'].includes(f.program)) for (const a of f.args) if (!a.startsWith('-')) names.add(a.replace(/^of=/, '').replace(/^.*[\\/]/, ''));
      if (['read', 'mapfile', 'readarray'].includes(f.program)) for (const a of f.args) if (/^[A-Za-z_]\w*$/.test(a)) names.add(`$${a}`);
    }
    names.delete('null'); names.delete('');
    const list = [...names];
    if (!list.length) return false;
    const mentions = p => p !== own && list.some(n => p.text.includes(n));
    const copied = pipes.some(p => mentions(p) && p.parts.some(({ found: f }) => f && ['cp', 'mv', 'ln'].includes(f.program)));
    return pipes.some(p => (p.runs && (copied || mentions(p))) ||
      (mentions(p) && p.parts.some(({ tokens, found: f }) => f && list.some(n => tokens[f.at].replace(/^.*[\\/]/, '') === n))));
  };
  let out = '', at = 0;
  const live = [], expansions = [], cuts = [];
  for (const doc of docs) {
    const body = text.slice(doc.bodyStart, doc.bodyEnd);
    if (isLive(doc)) { live.push(body); continue; }
    cuts.push([doc.start, doc.opEnd], [doc.bodyStart, doc.after]);
    if (!doc.quoted) expansions.push(substitutions(body, 'bash', true));
  }
  for (const [from, to] of cuts.sort((a, b) => a[0] - b[0])) { out += text.slice(at, from); at = to; }
  return { text: out + text.slice(at), expansions: expansions.filter(Boolean).join('\n'), live: live.join('\n;\n') };
}

/**
 * The reason a command line is a permanent delete, or null. `helpers` are the caller's quote-aware tokenizer
 * `segments(text, shell)` and its `substitutions(text, shell, heredoc)` reader (protect-ward-flow.mjs).
 */
export function permanentDeleteCommandReason(command, shell, helpers, depth = 0, outer = {}) {
  const { segments, substitutions } = helpers;
  if (typeof command !== 'string' || depth > 3 || !PERMANENT_STEM.test(command)) return null;
  let text = command, sqlBodies = '';
  if (shell === 'powershell') { if (text.includes('<<')) sqlBodies = text; }
  else {
    const split = splitHeredocs(text, helpers);
    text = split.expansions ? `${split.text}\n${split.expansions}` : split.text;
    sqlBodies = split.live;
    if (depth) text += `\n${substitutions(text, shell)}`; // the caller already did this for the outermost text
    if (split.live) text += `\n${split.live}`; // also as lines of its own: it may sit inside quotes (eval "$(cat <<E ...)")
  }
  // One word each for the tokenizer, which splits at braces.
  text = text.replace(/\$\{(\w+)(?::?[?-][^{}]*)?\}/g, '$$$1').replace(/\{(owner|repo)\}/g, ':$1');
  // Windows paths keep their backslashes in either grammar, so `D:\*` is never read as `D:*`.
  text = text.replace(/(?<![A-Za-z])[A-Za-z]:\\[^\s"';&|]*/g, m => fwd(m));
  for (const m of text.matchAll(CODE_ROOT_DELETE)) if (isRootTarget(m[2]) && !onlyQuotedInCode(text, m.index)) return reason('this code deletes a whole drive or home folder');
  if (CODE_DRIVE_DELETE.test(text)) return reason('this code permanently deletes Drive files or empties the bin');
  for (const line of text.split(/\r?\n/)) if (/^\s*(?:curl|iwr|irm|Invoke-RestMethod|Invoke-WebRequest)\b/i.test(line) && HTTP_DRIVE_DELETE.test(line)) return reason('this request permanently deletes Drive files or empties the bin');

  const farDocker = /\bDOCKER_HOST=(?!["']?unix:)|\bdocker\s+context\s+use\b/.test(command);
  let atRoot = !!outer.atRoot, listedRoot = false, fed = '';
  const session = {};
  for (const tokens of segments(text, shell)) {
    const found = programOf(tokens);
    const env = { ...session };
    for (const t of found ? tokens.slice(0, found.at) : tokens) {
      const m = /^(?:\$env:)?(PGHOST|PGHOSTADDR|MYSQL_HOST)=(.*)$/i.exec(t);
      if (m) env.host = m[2];
    }
    if (!found) { Object.assign(session, env); continue; }
    const { program, args, at } = found;
    const via = found.via === 'container' && farDocker ? 'remote' : found.via || outer.via || '';
    const mounts = [...(outer.mounts ?? []), ...found.mounts ?? []];
    const isRoot = t => isRootTarget(t) || mounts.some(m => (t === m.to || t.startsWith(m.to === '/' ? '/' : `${m.to}/`)) && isRootTarget(`${m.from}/${t.slice(m.to.length)}`.replace(/\/{2,}/g, '/')));
    const workdir = mounts.length ? tokens.slice(0, at).map((t, k) => (/^(?:-w|--workdir)$/.test(t) ? tokens[k + 1] : /^--workdir=(.+)$/.exec(t)?.[1])).find(Boolean) : null;
    const startsAtRoot = atRoot || (!!workdir && isRoot(workdir));
    const viaXargs = tokens.slice(0, at).some(t => base(t) === 'xargs');
    if (program === 'export') { const m = args.map(a => /^(?:PGHOST|PGHOSTADDR|MYSQL_HOST)=(.*)$/.exec(a)).find(Boolean); if (m) session.host = m[1]; }
    const piped = !!tokens.piped;
    if (!piped) { listedRoot = false; fed = ''; }
    if (args.some(a => /^(?:--help|--dry-run|-h)$/.test(a) && !(a === '-h' && (DB_CLIENTS.has(program) || program === 'rsync')))) continue;
    const inner = nested(program, args);
    if (inner) {
      const hit = permanentDeleteCommandReason(inner[0], inner[1], helpers, depth + 1, { via: program === 'ssh' ? 'remote' : via, mounts, atRoot: startsAtRoot && program !== 'ssh' });
      if (hit) return hit;
      if (piped && listedRoot && viaXargs && deletesWhatItIsGiven([program, ...args], segments)) return reason('this deletes everything on a drive, root or home folder');
      continue;
    }
    if (CHANGE_DIR.has(program)) { atRoot = args.filter(a => !a.startsWith('-') && !/^\/d$/i.test(a)).some(isRoot); continue; }

    const targets = args.filter(a => !a.startsWith('-') && !(CMD_STYLE.has(program) && /^\/[a-z](?::.*)?$/i.test(a)))
      .flatMap(a => a.split(',')).filter(Boolean);
    if (REMOVERS.has(program)) {
      if (targets.some(isBinTarget)) return reason('this empties the bin');
      if (targets.some(isRoot) || (startsAtRoot && targets.some(t => { const here = t.replace(/^\.[\\/]/, ''); return here === '' || here === '.' || matchesAll(here); })) ||
          (piped && listedRoot && (viaXargs || !targets.length))) return reason('this deletes everything on a drive, root, home or system folder');
      // command-context.mjs writes this for a target that is only a substitution whose value cannot be read.
      if (targets.includes('$(unresolved)') && args.some(a => /^-[fivdr]*r[fivdr]*$|^-rec\w*$|^--recursive$|^\/s$/i.test(a))) return reason('this deletes a whole folder whose name only appears when it runs, so it cannot be checked. Write the exact folder instead');
    }
    if (program === 'mv' && args.at(-1) === '/dev/null' && targets.slice(0, -1).some(isRoot)) return reason('this throws away a whole root, home or system folder');
    if (program === 'rsync') { const to = mirrorTarget(args); if (to && isRoot(to)) return reason('this rsync --delete wipes a drive, root, home or system folder'); }
    let expression = null;
    if (program === 'find') {
      const first = args.findIndex(a => a.startsWith('-') || a === '!' || a === '(');
      const starts = args.slice(0, first < 0 ? args.length : first);
      expression = readFind(args.slice(starts.length), segments);
      if (expression.wild && starts.some(isRoot)) return reason('this find deletes everything on a drive, root, home or system folder');
    }
    // A filtered listing is a narrower delete than "everything", so it is left to the other checks.
    if (expression) listedRoot = targets.some(isRoot) && !expression.narrow;
    else if (/^(?:echo|printf|write-output)$/.test(program)) listedRoot = args.some(a => isRoot(a.replace(/(?:\\[n0]|\s)+$/, '')));
    else if (LISTERS.has(program)) listedRoot = targets.some(isRoot) && !args.some(a => /^-(?:filter|include|i?name|i?path|i?regex)$/i.test(a));
    else if (piped && PIPE_FILTERS.has(program)) listedRoot = false;
    if (program === 'robocopy' && args.some(a => /^\/(?:mir|purge)$/i.test(a)) && !args.some(a => /^\/l$/i.test(a))) {
      const paths = args.filter(a => !/^\/[a-z0-9]+(?::.*)?$/i.test(a));
      if (paths[1] && isRootTarget(paths[1])) return reason('this robocopy wipes a drive or home folder');
    }
    if (program === 'clear-recyclebin') return reason('this empties the bin');
    const what = diskCommand(program, args, text) ?? cloudCli(program, args) ?? driveCli(program, args) ??
      (DB_CLIENTS.has(program) ? databaseCli(program, args, `${fed}\n;${sqlBodies}`, env, via) : null);
    if (what) return reason(what);
    if (program === 'echo' || program === 'printf' || program === 'write-output') fed = args.join(' ');
  }
  return null;
}

// ---- Disk and drive wipes: rules shared with the PC admin helper and the job runner ------------------------
// Exact copy of the shared block, version 2 (23 Dec 2026). Do not change it here: agree a change with the owners of the
// other copies first. Only irreversibleReason is used; the other rules in the block belong to the admin helper.
// >>> shared hold rules: identical in ai-rules scripts/admin-broker/admin-core.mjs and agent-estate
// >>> pc/adapters/owner-approval.mjs. Change both together; a test in each repo compares them.
const rx = (...parts) => new RegExp(parts.map(p => p.source ?? p).join('|'), 'i');
// "a, then later b". The gap never steps over another a, so a long text is read once, not once per a. That finds exactly
// the same texts as a[\s\S]*b (or a[^stop]*b): if any a comes before b, the last such a does.
const gap = (a, b, stop = '') => new RegExp(`(?:${a})(?:(?!${a})${stop ? `[^${stop}]` : '[\\s\\S]'})*?(?:${b})`, 'i');
const AUTO_HOLD = [
  [rx(gap(String.raw`(?:Set|Add|Remove)-MpPreference`, String.raw`-(?:Disable|Exclusion|MAPSReporting|SubmitSamplesConsent|EnableControlledFolderAccess|ControlledFolderAccess|EnableNetworkProtection|PUAProtection|CloudBlockLevel|AttackSurfaceReduction)`),
    /DisableAntiSpyware|DisableRealtimeMonitoring/, gap('Uninstall-WindowsFeature', 'Defender'), gap('MpCmdRun', String.raw`-(?:RemoveDefinitions|DisableService)`),
    /\bWinDefend\b|\bSense\b|\bWdNisSvc\b|\bWdFilter\b|Windows Defender|Microsoft\\Windows Defender|Tamper\s*Protection/), 'switches off, reconfigures or carves out Microsoft Defender'],
  // An outbound rule is free. The look-ahead stops at the next New-NetFirewallRule, which is then judged itself.
  [rx(/Set-NetFirewallProfile|Disable-NetFirewallRule|Remove-NetFirewallRule|New-NetFirewallRule(?![^;|&\n]*?(?:New-NetFirewallRule|-Direction\s+['"]?Out))|Enable-NetFirewallRule|netsh(?:\.exe)?\s+interface\s+portproxy/,
    gap('Set-NetFirewallRule', String.raw`-(?:Action\s+Allow|Enabled|Direction)`), /netsh(?:\.exe)?\s+(?:advfirewall|firewall)|\bMpsSvc\b|\bBFE\b|FirewallPolicy|EnableFirewall/), 'changes the firewall or opens an inbound port'],
  [rx(/\bnet1?(?:\.exe)?\s+(?:user|localgroup|accounts)\b|-LocalGroup(?:Member)?\b|-LocalUser\b/, gap(String.raw`\bwmic\b`, 'useraccount'), /lusrmgr|DirectoryServices\.AccountManagement|\[ADSI\]|WinNT:\/\//), 'creates or changes a Windows account or group'],
  [/\b(?:Format-Volume|Clear-Disk|Initialize-Disk|(?:New|Set|Resize|Remove)-Partition|Set-Disk|diskpart|bcdedit|bcdboot|reagentc|manage-bde|(?:Disable|Suspend)-BitLocker|cipher(?:\.exe)?\s+\/w|vssadmin|wbadmin|Remove-ComputerRestorePoint|Disable-ComputerRestore)\b/i, 'touches disks, partitions, boot or recovery settings, BitLocker, restore points or shadow copies'],
  [/Enable-PSRemoting|\bwinrm\b|\bAnyDesk\b|\bTeamViewer\b|\bRustDesk\b|\bScreenConnect\b|WSMan:|sshd_config|\bsshd\b|OpenSSH\.Server|RDP-Tcp|fDenyTSConnections|TermService|Terminal Server/i, 'changes remote access to the PC'],
  [gap(String.raw`\b(?:icacls|takeown|Set-Acl)\b`, String.raw`ProgramData|[\\/]Windows\b|Program Files|(?:^|\s)['"]?[A-Za-z]:[\\/]?['"]?(?:\s|$)`, String.raw`;|\n`), 'changes permissions on a system folder (it could let any process change what runs elevated)'],
  [rx(/\btailscale(?:\.exe)?\s+(?:down|logout|up|set|serve|funnel|switch|login)\b/, gap('(?:Stop|Set|Restart|Remove)-Service', 'Tailscale', String.raw`;|\n`), /sc(?:\.exe)?\s+(?:stop|config|delete)\s+Tailscale/), 'changes Tailscale, the cloud link to the PC'],
];
// Josh, 22 Dec 2026: a command that wipes a disk always needs his own typed yes, for every agent; another agent can never
// approve it. This is the disk line above plus the forms below: volumes, partitions, boot and recovery tools, BitLocker,
// restore points, raw device writes, and deleting everything on a drive (a drive root, never an ordinary folder).
export const IRREVERSIBLE_HARD_LINE = 'unrecoverable-delete';
const DISK_HOLD = AUTO_HOLD.find(([, why]) => why.startsWith('touches disks'));
const PART = String.raw`;|&\n`; // one command of a line
// A whole drive: D:, D:\, D:\*, the system drive variable, an admin share or a WSL mount. D:\folder is not one.
const ROOT = String.raw`(?:\\\\[.?]\\)?(?:(?<!\w)[a-z]:|\$\{?env:(?:SystemDrive|HomeDrive)\}?|%(?:SystemDrive|HomeDrive)%|\\\\[\w.-]+\\[a-z]\$|(?<![\w.])\/mnt\/[a-z](?![\w.-]))[\\/.]*\**(?:\.\*)?(?=[\s"',;|&)}\]>]|$)`;
// The format command: its name, then switches, separators or -ArgumentList, then a drive. dotnet format and ruff format
// are code formatters.
const FMT = String.raw`(?<![\w$.-])format(?:\.com|\.exe)?`;
const FMT_CMD = String.raw`(?<!\b(?:dotnet|ruff)(?:\.exe)?[ \t]{1,3})${FMT}(?=[\s,(@\/])`;
const FMT_DRIVE = String.raw`[a-z]:(?:\\?(?=["'\x60;|&)}\]<>,\r\n]|[ \t]*(?:$|[\r\n"'\x60;|&)}\]<>,])|[ \t]+[\/$%#@(-])|(?=\/(?:[a-z](?![\w-])|fs:|dax|logsize|norepair|txf|devdrv|sha256)))|\\\\[.?]\\`;
const DEL = String.raw`(?<![\w$.-])(?:Remove-Item|ri|rm|rmdir|rd|(?<!\/)del|erase)(?:\.exe)?(?![\w.:=-])`;
// A plain name filter, such as -Include *.tmp, means some files, not the whole drive.
// A variable, comment or sub-expression in it could be empty, so none is accepted there.
const ONLY_SOME = String.raw`\s-(?:Include|Filter)\s+["']?[^\s"',;|&$#(]*\w[^\s"',;|&$#(]*["']?(?!\s*,)(?=[\s;|)}]|$)`;
const DEVICE = String.raw`\/dev\/(?!(?:null|zero|full|stdout|stderr|stdin|tty|pts|shm|fd)\b)`;
const BLOCK_DEVICE = String.raw`\/dev\/(?:[shv]d[a-z]|xvd[a-z]|nvme\d|mmcblk\d|md\d|dm-\d|loop\d|disk\/|mapper\/|r?disk\d)`;
const LIST = String.raw`(?<![\w$.-])(?:Get-ChildItem|gci|ls|dir|Get-Item|gi)`;
// Pipe stages that pass every item on, then a delete.
const PIPED_DEL = String.raw`(?:\|\s*(?:(?:Select-Object|select|Sort-Object|sort)\b[^|;&\n]{0,200}|(?:%|ForEach-Object|foreach)\s*(?:\{[^{}|\n]{0,200}\}|\w+)\s*)){0,3}\|\s*(?:(?:%|ForEach-Object|foreach)\s*\{\s*)?${DEL}`;
// "delete ... D:\\": the drive is one of the delete command's own arguments. Two ordinary words may stand between them, or
// none before a bare D:, so a sentence that mentions a delete and later a drive is not a command.
const DEL_RE = new RegExp(DEL, 'gi'), ROOT_RE = new RegExp(ROOT, 'gi'), ONLY_SOME_RE = new RegExp(ONLY_SOME, 'i');
const ONLY_SOME_AFTER = new RegExp(String.raw`^["']?[^;|&\n$#(]{0,300}?${ONLY_SOME}`, 'i');
const deletesRoot = { test(text) {
  for (const { 0: part } of text.matchAll(/[^;|&\n]+/g)) {
    const dels = [...part.matchAll(DEL_RE)].map(m => m.index + m[0].length);
    if (!dels.length) continue;
    let next = 0;
    for (const m of part.matchAll(ROOT_RE)) {
      while (next < dels.length && dels[next] <= m.index) next++;
      if (!next) continue;
      if (!/[\\/$%*]/.test(m[0]) && !/[\s"',=:]/.test(part[m.index - 1])) continue; // delete(k: string) in program code
      const between = part.slice(dels[next - 1], m.index);
      if (between.length > 2000) continue;
      const words = between.replace(/"[^"]*"|'[^']*'/g, ' ').replace(/(\s-\w+)\s+\w+(?=\s)/g, '$1').split(/\s+/).filter(w => /^\W*\w+(?:-\w+)*[^\w\\\/.*$:]*$/.test(w) && !/^[-\/]/.test(w));
      if (words.length > (/[\\/$%*]/.test(m[0]) ? 2 : 0)) continue;
      const end = m.index + m[0].length;
      if (!ONLY_SOME_AFTER.test(part.slice(end, end + 700))) return true;
    }
  }
  return false;
} };
// "go to a drive root, then delete everything here", read in order. Going to any other place ends it.
const HERE_STEP = new RegExp(String.raw`(?<![\w$.\\/-])(?:(?:Set-Location|sl|cd|chdir|Push-Location|pushd)(?:\.exe)?(?:\s+(?:\/d|-(?:Literal)?Path))?\s*(?<to>"[^"\n]*"|'[^'\n]*'|[^\s"';|&)}]+)|(?<back>Pop-Location|popd)\b)|(?<del>${DEL})(?<args>[^;|&\n]{0,2000})|(?<list>${LIST})(?=(?:\s+(?:-\w+|\*|\.))*\s*${PIPED_DEL})`, 'gi');
const TO_ROOT = new RegExp(String.raw`^(?:${ROOT}|[\\/]$)`, 'i');
const HERE_ALL = /(?:^|[\s,"'(])(?:\.[\\/])?(?:\*(?:\.\*)?|\.[\\/]?)(?=[\s"',)}]|$)/;
const deletesHere = { test(text) {
  let atRoot = false;
  for (const { groups: g } of text.matchAll(HERE_STEP)) {
    if (g.to) { const to = g.to.replace(/["']/g, ''); if (!/^\.{1,2}[\\/]?$/.test(to)) atRoot = TO_ROOT.test(to); }
    else if (g.back) atRoot = false;
    else if (atRoot && (g.list || (HERE_ALL.test(g.args) && !(ONLY_SOME_RE.test(g.args) && !/[$#(]/.test(g.args))))) return true;
  }
  return false;
} };
const DISK_MORE = [
  new RegExp(String.raw`${FMT_CMD}[(@]*(?:[\s,][(@]*(?:-a\w*:?)?|\/(?:(?!${FMT}(?:[\s\/]|$))[^\s,\/])*)*(?:${FMT_DRIVE})`, 'i'),
  new RegExp(String.raw`${FMT_CMD}(?:\s+\/(?:(?!${FMT}(?:\s|$))\S)+)*\s+(?:${FMT_DRIVE})`, 'i'), // the same with any text inside a switch
  gap(FMT_CMD, String.raw`\/(?:q|fs:\w+)(?![\w-])`, PART),
  // A drive held in a batch or PowerShell variable. A plain $value needs a switch after it or a name that says drive.
  new RegExp(String.raw`(?<![-\w])(?<!\b(?:dotnet|ruff)(?:\.exe)?[ \t]{1,3})format(?:\.com)?["']?(?:[\s,@(]+["']?(?:\/(?!format\b)[\w:.-]+|-[a-z]+)(?:"[^"\n]{0,64}"|'[^'\n]{0,64}')?["']?)*[\s,@(]+["']?(?:%(?:(?:~[a-z]*)?\d(?![\w$.])|\w+%(?!\w)|%\w:)|!\w+!|\$(?:\{\w+\}|(?:env:)?\w+|\([^)\n]{1,80}\))(?::(?!\w)|["']?\s+\/[a-z])|\$\{?(?:\w*(?:drive|disk|volume|letter)\w*|d)\b)`, 'i'),
  /\b(?:(?:Reset|Remove)-PhysicalDisk|Remove-VirtualDisk|(?:New|Remove)-StoragePool|diskshadow|systemreset|(?:Add|Remove)-PartitionAccessPath|(?:New|Initialize)-Volume|mbr2gpt|bootsect|bootrec|(?:Enable|Disable|Suspend|Lock|Clear|Add|Remove)-BitLocker\w*|Restore-Computer|SRRemoveRestorePoint)\b/i,
  gap(String.raw`\bmountvol\b`, String.raw`\/[dprnes]\b|\\\\[.?]\\`, PART),
  gap(String.raw`\bshadowcopy\b`, String.raw`\bdelete\b`, PART),
  gap(String.raw`\bwmic\b`, String.raw`\bcall\s+format\b`),
  gap(String.raw`\bWin32_Volume\b`, String.raw`\bFormat\b\s*(?:\(|$)`),
  new RegExp(String.raw`\bof=(?:[\\/]{2}[.?][\\/]|${DEVICE})|>\s*${BLOCK_DEVICE}`, 'i'),
  gap(String.raw`(?<![\w$.-])(?:mkfs(?:\.\w+)?|mke2fs|mkswap|mkntfs|wipefs|parted|sgdisk|sfdisk|blkdiscard|badblocks|cryptsetup|shred|tee|cp|[cg]?fdisk(?!\s+(?:-l|--list)\b))(?![\w.-])`, DEVICE, PART),
  deletesRoot,
  deletesHere,
  new RegExp(String.raw`${DEL}(?:\s+[-\/][\w-]+){0,12}\s+["']?[\\/]\**(?:\.\*)?(?=["';|&)\r\n]|[ \t]*(?:$|["';|&)#\r\n-]))`, 'i'),
  new RegExp(String.raw`${LIST}(?:\s+-\w+){0,8}\s+["']?${ROOT}["']?(?:\s+-(?:Recurse|r|Force|fo|File|Directory|Hidden)\b){0,8}\s*${PIPED_DEL}`, 'i'),
  new RegExp(String.raw`\b(?:rmtree|Delete(?:Folder|File|Directory)?|rmSync|rmdirSync|rimraf|rmdir|rm)\s*\(\s*(?:Path\(\s*)?(?:[rbu]{0,2}["']|(?=[$%]))${ROOT}`, 'i'),
  new RegExp(String.raw`\brobocopy(?:\.exe)?(?=[^;|&\n]{0,600}?\/(?:mir|purge)\b)\s+(?:"[^"\n]{0,300}"|[^\s"]{1,300})\s+["']?${ROOT}`, 'i'),
  gap(String.raw`\bsdelete(?:64)?(?:\.exe)?\b`, String.raw`\s[-\/][zc]\b|${ROOT}`, PART),
];
// Held when every part is somewhere in the text, in any order.
const CALL = String.raw`\b(?:Invoke-(?:Cim|Wmi)Method|icim|iwmi)\b`;
const DISK_ALL = [
  [/(?<![\w$.-])(?<!\/\/)format\.com\b/i, new RegExp(String.raw`${ROOT}|\/(?:q|y|fs:\w+)(?![\w-])`, 'i')],
  [gap(String.raw`\b(?:Start-Process|saps)\b`, String.raw`(?<!\b(?:run|dotnet|ruff)[ \t]{1,3})${FMT}(?![\w.:=-])`, PART), new RegExp(ROOT, 'i')],
  [/\bWin32_Volume\b/i, new RegExp(CALL, 'i'), /\bFormat\b(?![-:.])/i],
  [/\bWin32_EncryptableVolume\b/i, new RegExp(String.raw`${CALL}|\bcall\b|\.(?!Get)[a-z]\w*\s*\(`, 'i')],
  [/\bWin32_ShadowCopy\b/i, /\bDelete\b|Remove-(?:CimInstance|WmiObject)|\b(?:rcim|rwmi)\b/i],
  [/\bMSFT_(?:Disk|PhysicalDisk|VirtualDisk|StoragePool|Partition|Volume)\b/i, /Invoke-(?:Cim|Wmi)Method|Remove-(?:CimInstance|WmiObject)|\b(?:icim|iwmi|rcim|rwmi)\b|\.(?:Clear|Initialize|Format|Delete\w*|Reset|Offline|CreatePartition|Resize)\s*\(/i],
  [/\bSystemRestore\b/i, /\bDisable(?:SR|Config)\b|\.(?:Disable|Restore)\s*\(|-(?:MethodName|Name)\s+["']?(?:Disable|Restore)\b/i],
  [/PhysicalDrive|Harddisk\d+Partition\d|[\\/]{2}[.?][\\/]{1,2}[a-z]:(?![\\/]{1,2}[\w.])/i, /\bOpen\s*\(|\bOpenWrite\b|FileStream|\bCreateFile|\bWriteAll|\bWrite(?:Bytes|File)?\s*\(|\b(?:Set-Content|Add-Content|Out-File|Copy-Item|x?copy|cp|tee)\b|>\s*["']?[\\/]{2}[.?]/i],
  [new RegExp(BLOCK_DEVICE, 'i'), /\bopen\s*\(/i],
];
// Checks that only read, and only when the whole text is that one plain call: no path, quote, variable, second command or
// other character. `manage-bde -protectors -get` is not here because it prints recovery keys.
const READ_ONLY_RE = /^[ \t]*(?:manage-bde(?:\.exe)?[ \t]+-status(?:[ \t]+[a-z]:)?|vssadmin(?:\.exe)?[ \t]+list[ \t]+(?:shadows|shadowstorage|volumes|providers|writers)(?:[ \t]+\/for=[a-z]:)?|bcdedit(?:\.exe)?[ \t]+\/enum(?:[ \t]+(?:active|all|firmware|bootapp|bootmgr|osloader))?(?:[ \t]+\/v)?|reagentc(?:\.exe)?[ \t]+\/info|wbadmin(?:\.exe)?[ \t]+get[ \t]+(?:versions|status|disks))[ \t]*$/i;
// One plain quoted sentence that is printed or used as a commit message, with nothing in it that a shell would act on.
// It frees only the forms in DISK_MORE and DISK_ALL, never the disk line itself.
const PLAIN_TEXT_RE = /^[ \t]*(?:git(?:\.exe)?[ \t]+commit[ \t]+-a?m|Write-Output|Write-Host|echo)[ \t]+(?:"[\w \t.,:?!()\\\/*=+@#-]*"|'[\w \t.,:?!()\\\/*=+@#-]*')[ \t]*$/i;
// The same text with continued lines and strings joined, and quotes and shell escape marks taken out, so Clear-Di`sk or
// disk^part still reads.
const unquoted = s => s.replace(/[`^]\r?\n/g, ' ').replace(/["']\s*\+\s*["']/g, '').replace(/[`^"']/g, '');
export function irreversibleReason(command) {
  const s = String(command ?? '');
  if (READ_ONLY_RE.test(s)) return '';
  const forms = [s, unquoted(s)];
  if (forms.some(x => DISK_HOLD[0].test(x))) return DISK_HOLD[1];
  if (PLAIN_TEXT_RE.test(s)) return '';
  return forms.some(x => DISK_MORE.some(re => re.test(x)) || DISK_ALL.some(all => all.every(re => re.test(x)))) ? DISK_HOLD[1] : '';
}
function holdReason(command) {
  const s = String(command ?? '');
  if (READ_ONLY_RE.test(s)) return '';
  const hit = AUTO_HOLD.find(([re]) => re.test(s));
  return hit ? hit[1] : irreversibleReason(s);
}
// <<< shared hold rules

/** The reason a text wipes a disk or a whole drive under the shared rules, or null. */
export const diskWipeReason = text => { const why = irreversibleReason(text); return why ? reason(`this ${why}`) : null; };

// ---- Two companions to the shared disk rules, outside the shared copy ------------------------------------------
// 1. The shared rules read a command as plain text, so they also stop one that only NAMES a wipe: a commit message, a
// pull request body, a search, a note. onlyNamesAWipe is true only when EVERY step of the command is one of the forms below and
// every quoted part is literal in Bash, PowerShell and cmd alike. Anything else, one extra character included, is left to the
// shared rules. Add a form only if nothing in it can run its own text.
/** True when every step of the command only prints, searches for, or records text. `bash` allows quotes over several lines. */
export const onlyNamesAWipe = (() => {
  const SAFE_NAMES = new Set(builtinModules.flatMap(n => n.split('/')).concat(['require', 'module', 'exports', 'process', 'os', 'sys', 'print', 'len']));
  const curly = '\u2018-\u201f'; // PowerShell also ends a string at a curly quote
  const LINE = String.raw`(?:"(?:[^"$\x60\\%!\r\n${curly}]|\\\|)*"|'[^'"&|<>^%\r\n${curly}]*(?<!\\)')`; // one line, no expansion. PowerShell 5.1 hands an inner " or a last \ to a program unescaped, which starts new options
  const MANY = String.raw`(?:"[^"$\x60\\${curly}]*"|'[^'${curly}]*')`; // may span lines: Bash only
  const WORD = String.raw`[\w.:/@=,-]*[\w/]`; // a plain unquoted word. Never a #: it would start a comment and turn a here-document into commands
  const ROOT = String.raw`(?:~?/|[A-Za-z]:[\\/])?`;
  const PATH = String.raw`${ROOT}(?!-)[\w.-]+(?:[\\/][\w.-]+)*/?`;
  const GLOB = String.raw`${ROOT}(?![-.])(?:[\w-]+[\\/])*\*\.\w+`; // docs/*.md
  const NOTE = String.raw`(?!/etc/|\S*\.d[\\/])${ROOT}(?!-)[\w.-]+(?:[\\/][\w.-]+)*\.(?:md|txt|rst|adoc|log)(?![\w.:-])`; // a note, never a script or a start-up folder such as /etc or cron.d
  const S = String.raw`[ \t]+`, END = String.raw`[ \t]*$`;
  const BARE = String.raw`(?!-)[\w.-]+(?![\w./\\:-])`;
  const GH_FLAG = str => String.raw`--(?:title|body|label|notes|milestone)(?:${S}|=)${str}|--(?:repo|base|head|label|assignee|reviewer)(?:${S}|=)(?!-)${WORD}|--draft|--web|--body-file(?:${S}|=)${NOTE}`;
  const GH = String.raw`gh${S}(?:pr|issue|release)${S}(?:create|edit|comment|close|review)(?:${S}\w[\w.-]*)?`;
  const SEARCH_FLAG = str => String.raw`-[nilrRcwFEHhsvo]+|--(?:fixed-strings|line-number|ignore-case|files-with-matches|count|hidden|no-ignore)|(?:-g|--glob|--include|--exclude|--exclude-dir)(?:${S}|=)(?:${str}|(?!-)[\w./-]+(?!\*)|${GLOB})|-[ABC]${S}?\d+|-t${S}?[a-z]+|-e${S}${str}`;
  const TERM = str => `(?:(?!["']-)${str}|${BARE})`; // a search term that starts with - is an option, and some options run a program (rg --pre)
  const GIT = String.raw`git${S}(?:-C${S}${PATH}${S})?`;
  const SELECT = str => String.raw`(?:Select-String|sls)(?:${S}(?:-Path${S}${PATH}|-SimpleMatch|-CaseSensitive|-List|-Quiet))*${S}(?:-Pattern${S})?${TERM(str)}(?:${S}(?:-Path${S}${PATH}|-SimpleMatch|-CaseSensitive|-List|-Quiet))*`;
  // Shorten, count or filter what a command showed.
  const GREP = str => String.raw`(?:grep|egrep|rg)(?:${S}(?:${SEARCH_FLAG(TERM(str))}))*${S}${TERM(str)}`;
  const SHOWN = str => String.raw`(?:${S}2>(?:&1|/dev/null))?(?:[ \t]*\|[ \t]*(?:(?:head|tail)(?:${S}-(?:n${S})?\d+)?|wc${S}-l|sort(?:${S}-[nru]+)?|uniq(?:${S}-c)?|Select-Object${S}-(?:First|Last)${S}\d+|Measure-Object(?:${S}-Line)?|${GREP(str)}|${SELECT(str)}))*(?:[ \t]*\|\|[ \t]*true)?`;
  const forms = str => [
    String.raw`${GIT}(?:commit(?:${S}(?:-a|-q|--quiet|--all|--amend|--allow-empty|-s|--signoff))*(?:${S}(?:-a?q?m|--message)(?:${S}|=)${str})+(?:${S}(?:-q|--quiet))?|log(?:${S}(?:--oneline|--all|-\d+|-i|-n${S}\d+))*${S}(?:--grep|-S|-G)(?:=|${S})${TERM(str)}(?:${S}--oneline)?|grep(?:${S}-[nilcwFE]+)*${S}${TERM(str)}(?:${S}(?:--${S})?${PATH})*)${SHOWN(str)}`,
    String.raw`(?:echo|Write-Output|Write-Host)${S}(?:${str}|${BARE}(?:${S}${BARE})*)(?:[ \t]*>>?[ \t]*${NOTE})?`,
    String.raw`(?:Set-Content|Add-Content)${S}(?:-Path${S})?${NOTE}${S}(?:-Value${S})?${str}`,
    String.raw`${GREP(str)}(?:${S}(?:${SEARCH_FLAG(TERM(str))}|${PATH}|${GLOB}))*${SHOWN(str)}`,
    String.raw`sed${S}-n${S}(?:(['"])(?:/[\w -]+/|\d+(?:,\d+)?)p\1|(?:/[\w-]+/|\d+(?:,\d+)?)p)(?:${S}${PATH})*${SHOWN(str)}`,
    String.raw`${SELECT(str)}(?:${S}${PATH})?${SHOWN(str)}`,
    String.raw`printf${S}(['"])%s(?:\\n)?\1(?:${S}${str})+(?:[ \t]*>>?[ \t]*${NOTE})?`,
    String.raw`${GH}(?:${S}(?:${GH_FLAG(str)}))+`,
  ].map(f => new RegExp(String.raw`^[ \t]*(?:${f})${END}`, /^[^|]*(?:Write-|-Content|Select-)/.test(f) ? 'i' : ''));
  const ONE_LINE = forms(LINE), MULTI_LINE = forms(MANY);
  // Everyday steps that may stand beside those forms. Only these words and options: nothing here can start another program.
  const GIT_ARG = String.raw`(?![-@]|\S*::)[\w./@~^:-]+`;
  const PLAIN = [
    String.raw`(?:cd|Set-Location)(?:${S}(?:-Path${S})?(?:${ROOT}(?!-)[\w./\\-]*(?<!\\)|~|${LINE}))?`, 'pwd', 'git' + String.raw`${S}(?:-C${S}${PATH}${S})?(?:add(?:${S}(?:-A|-u|--all|--|${GIT_ARG}))+|(?:status|diff|log|show|rev-parse)(?:${S}(?:-s|-sb|-\d+|--short|--stat|--cached|--staged|--oneline|--name-only|--porcelain|--|${GIT_ARG}))*|(?:push|pull|fetch)(?:${S}(?:-u|-q|--set-upstream|--ff-only|--no-rebase|${GIT_ARG}))*|(?:switch${S}-c|checkout${S}-b)(?:${S}${GIT_ARG}){1,2}|commit(?:${S}(?:-a|-q))*${S}(?:-F|--file)(?:${S}|=)${NOTE})`,
    String.raw`mkdir${S}-p(?:${S}${PATH})+`, String.raw`(?:ls|cat|wc|head|tail)(?:${S}(?:-[a-zA-Z]+|-\d+|${PATH}))*`,
    String.raw`(?:Get-Content|gc|Get-ChildItem|gci|dir)(?:${S}(?:-(?:Path|Recurse|File|Directory|Name|Raw|Force|(?:Tail|TotalCount|Depth)${S}\d+)|${PATH}))*`,
  ].map(f => new RegExp(String.raw`^[ \t]*(?:${f})${SHOWN(LINE)}${END}`, 'i'));
  const EMPTY = /^[ \t]*$/;
  /** The steps of a text, cut at && ; and a new line outside quotes. Each must then match a form whole, so a wrong cut only fails. */
  function stepsOf(text) {
    const steps = []; let from = 0;
    for (let i = 0; i < text.length; i++) {
      const c = text[i];
      if (c === '"' || c === "'") { const end = text.indexOf(c, i + 1); if (end < 0) break; i = end; continue; }
      const cut = c === '&' && text[i + 1] === '&' ? 2 : c === ';' || c === '\n' ? 1 : 0;
      if (cut) { steps.push(text.slice(from, i)); i += cut - 1; from = i + 1; }
    }
    return [...steps, text.slice(from)];
  }
  const stepOk = (step, bash) => ONE_LINE.some(re => re.test(step)) || PLAIN.some(re => re.test(step)) || printsLiterals(step) || (bash && MULTI_LINE.some(re => re.test(step)));
  const allOk = (steps, bash) => steps.every(step => EMPTY.test(step) || stepOk(step, bash));
  // A here-document whose end word is quoted, so its body is literal. `head` is what comes before its body.
  const HEREDOC = /^((?:(?!<<)[\s\S])*)<<-?[ \t]*(['"])([A-Za-z_]\w*)\2([^\n]*)\n([\s\S]*)$/;
  const CAT_HEAD = new RegExp(String.raw`^[ \t]*cat[ \t]*(?:>>?[ \t]*${NOTE}[ \t]*)?$`);
  const CAT_TAIL = new RegExp(String.raw`^[ \t]*(?:>>?[ \t]*${NOTE})?[ \t]*$`);
  const STDIN_HEAD = new RegExp(String.raw`^[ \t]*(?:${GH}(?:${S}(?:${GH_FLAG(MANY)}))*${S}--body-file(?:${S}|=)-|${GIT}commit(?:${S}(?:-a|-q))*${S}-F${S}?-)[ \t]*$`);
  const INNER_HEAD = new RegExp(String.raw`^[ \t]*(?:${GH}(?:${S}(?:${GH_FLAG(MANY)}))*${S}--body|${GIT}commit(?:${S}(?:-a|-q))*${S}-a?m)(?:${S}|=)"\$\(cat[ \t]*$`);
  function literalHeredoc(text) {
    const m = HEREDOC.exec(text);
    if (!m || (text.match(/<</g) ?? []).length !== 1) return false;
    const [, head, , word, tail, rest] = m, lines = rest.split('\n');
    // Bash ends the body at the first such line; with <<- leading tabs do not count, and inside $( ) a `WORD)` line ends it too.
    const end = lines.findIndex(l => l.replace(/^\t+/, '').replace(/\r$/, '').replace(new RegExp(`^${word}(?!\\w)`), '\0').startsWith('\0'));
    if (end < 0 || lines[end] !== word) return false;
    const after = lines.slice(end + 1).join('\n'), before = stepsOf(head), own = before.pop(), [first, ...beside] = stepsOf(tail);
    if (!allOk(before, true)) return false;
    if (INNER_HEAD.test(own)) { const close = /^[ \t]*\)"[ \t]*(?=$|&&|;|\n)/.exec(after); return !tail.trim() && !!close && allOk(stepsOf(after.slice(close[0].length)), true); }
    return allOk(beside, true) && allOk(stepsOf(after), true) && (CAT_HEAD.test(own) ? CAT_TAIL.test(first) : STDIN_HEAD.test(own) && !first.trim());
  }
  // node -e / python -c that only puts literal text in a name and prints it or its length.
  const INLINE = /^[ \t]*(?:(node)[ \t]+(?:-e|-p|--eval|--print)|python3?[ \t]+-c)[ \t]+"([^"$`\\%!\r\n\u2018-\u201f]*)"[ \t]*$/;
  function printsLiterals(text) {
    const m = INLINE.exec(text);
    if (!m) return false;
    const lit = "'[^']*'", names = [], value = m[1] ? String.raw`(?:${lit}|[a-z]\w*(?:\.length)?)` : String.raw`(?:${lit}|len\((?:${lit}|[a-z]\w*)\)|[a-z]\w*)`;
    const print = new RegExp(String.raw`^${m[1] ? String.raw`console\.log` : 'print'}\(\s*${value}(?:\s*,\s*${value})*\s*\)$`);
    const set = new RegExp(String.raw`^${m[1] ? String.raw`(?:const|let|var)\s+` : ''}([a-z]\w*)\s*=\s*${lit}$`);
    return m[2].match(/(?:'[^']*'|[^';])+/g)?.every(part => {
      const s = part.trim(), named = set.exec(s)?.[1];
      if (named) { names.push(named); return !SAFE_NAMES.has(named) && !(named in globalThis); }
      return !s || print.test(s);
    }) ?? false;
  }
  return function onlyNamesAWipe(command, { bash = false } = {}) {
    const text = String(command ?? '').replace(/\n+$/, '');
    if (!text || text.length > 60_000 || /\r(?!\n)/.test(text)) return false; // PowerShell ends a line at a bare \r too
    // PowerShell's own literal text block, given to git as a message. An inner " would split it, so that is left to the shared rules.
    const block = !bash && /^([^@"']*\bgit[ \t][^@"'\n]*)@'[ \t]*\r?\n(?!'@)((?:(?!\r?\n'@)[^"\u2018-\u201f])*)\r?\n'@([\s\S]*)$/.exec(text);
    if (block && !block[2].endsWith('\\')) return allOk(stepsOf(`${block[1]}"text"${block[3]}`), false);
    return allOk(stepsOf(text), bash) || (bash && literalHeredoc(text));
  }
})();

// 2. PowerShell runs a built-in short name before a function of the same name, so a helper called `rd` DELETES the paths it is
// given. (24 Dec 2026: a read-only script did this and six log files were lost.) The function can never run, so naming one
// this way is always a mistake, unless the short name was removed first.
const HELPER = /(?:^|[\n;{}&|(])[ \t]*(?:function|filter)\s+(?:\w+:)?(rd|ri|rm|rmdir|del|erase)(?=[ \t\r\n]*[({])/i;
// PowerShell itself, or iex, as a word of a command, whatever stands in front of it (X=1, if, timeout 20, a path).
const RUNNER = String.raw`(?:^|[\s|&(){}=!"'\x60])(?:[\w.:~-]*[\\/])*(?:(?:pwsh|powershell)(?:\.exe)?|iex|invoke-expression)(?=[\s;|&)}<"']|$)`;
const RUNS_TEXT = new RegExp(String.raw`${RUNNER}|\[scriptblock\]::create`, 'i');
// A command that only shows, searches or records its text. PowerShell run inside it, as in echo $(pwsh -c '...'), still counts.
const LEAD = String.raw`(?:(?:sudo|time|env|if|then|do|else|elif|while|until|nohup|exec|!|\w+=\S{0,200}|xargs(?:[ \t]+-\S+)*|timeout(?:[ \t]+-\S+)*(?:[ \t]+\d\S*)+)[ \t]+)*`;
const TEXT_TOOL = new RegExp(String.raw`^[\s(&!]*(?:\$?\w+[ \t]*=[ \t]*)?[$(]*${LEAD}(?:git|gh|[ef]?grep|rg|findstr|select-string|sls|echo|printf|cat|sed|awk|jq|curl|tee|write-(?:output|host)|(?:set|add)-content|out-file)(?:\.exe)?(?![\w-])`, 'i');
const RUN_INSIDE = new RegExp(String.raw`[({\x60][ \t&]*${LEAD}(?:[\w.:~-]*[\\/])*(?:(?:pwsh|powershell)(?:\.exe)?|iex|invoke-expression)(?=\s)`, 'i');
const SHELL = /(?:^|[\s|&(){}=!"'\\/])(?:bash|sh|zsh|dash|ssh|plink|wsl|cmd|eval|su|schtasks)(?:\.exe)?(?=\s)/i;
/**
 * `code`: the text with comments and quoted text taken out. `run`: quoted text that PowerShell is given, in the same command or
 * through a pipe. `nested`: other quoted text that may hold a whole command, such as bash -c '...' or "$(...)". `plain`: `code`
 * with single quoted words such as 'alias:rd' kept.
 */
function codeAndRunText(text, shell) {
  const run = [], nested = [], missing = new Set(), slash = shell !== 'powershell';
  let code = '', plain = '', step = '', quoted = [], parts = [], last = '';
  const add = (t, kept = t) => { code += t; plain += kept; step += t; if (t.trim()) last = t.trim().at(-1); };
  const endPart = () => { if (quoted.length || step.trim()) parts.push({ step, quoted }); step = ''; quoted = []; };
  const endStep = () => {
    endPart();
    let fed = false; // does this part of the pipeline, or a later one, run text?
    for (const { step: words, quoted: texts } of parts.reverse()) {
      fed ||= TEXT_TOOL.test(words) ? RUN_INSIDE.test(words) : RUNS_TEXT.test(words);
      const shells = !fed && SHELL.test(words) && !TEXT_TOOL.test(words);
      for (const t of texts) if (fed) run.push(t); else if (shells || t.includes('$(')) nested.push(t);
    }
    parts = []; last = '';
  };
  const find = (what, from) => { // each missing end is looked for once, so a long text stays quick
    if (missing.has(what)) return -1;
    const at = text.indexOf(what, from);
    if (at < 0) missing.add(what);
    return at;
  };
  for (let i = 0; i < text.length;) {
    const c = text[i];
    if (c === '<' && text[i + 1] === '#') { const end = find('#>', i + 2); if (end >= 0) { i = end + 2; add(' '); continue; } }
    if (c === '#' && (i === 0 || /[\s;(){}|&]/.test(text[i - 1]))) { while (i < text.length && text[i] !== '\n') i++; continue; }
    if (c === '@' && /["']/.test(text[i + 1] ?? '') && /^[ \t]*\r?\n/.test(text.slice(i + 2, i + 40))) {
      const end = find(`\n${text[i + 1]}@`, i + 2);
      if (end >= 0) { quoted.push(text.slice(text.indexOf('\n', i) + 1, end)); add('""'); i = end + 3; continue; }
    }
    if (c === '`' || (slash && c === '\\')) { add(text[i + 1] === '\n' ? ' ' : text.slice(i, i + 2)); i += 2; continue; }
    if (c === '"' || c === "'") {
      let end = i + 1, body = '';
      if (missing.has(`open ${c}`)) end = text.length;
      while (end < text.length && (text[end] !== c || (!slash && text[end + 1] === c))) {
        const escaped = text[end] === c || (c === '"' && (text[end] === '`' || (slash && text[end] === '\\' && /["\\$`]/.test(text[end + 1] ?? ''))));
        if (escaped) end++;
        body += text[end++] ?? '';
      }
      if (end >= text.length) { missing.add(`open ${c}`); add(c); i++; continue; }
      // ssh pc "powershell -Command -" runs PowerShell too, and may be fed by the lines below it
      const remote = body.length < 20_000 && !TEXT_TOOL.test(body) && RUNS_TEXT.test(body) && /\s/.test(body) && SHELL.test(step.slice(-2000)) && !TEXT_TOOL.test(step);
      quoted.push(body); add(remote || /(?:^|[\\/])(?:pwsh|powershell)(?:\.exe)?$/i.test(body) ? 'pwsh' : '""', /^[\w:\\/.*-]{1,60}$/.test(body) ? body : '""'); i = end + 1; continue;
    }
    if (c === ';' || (c === '\n' && last !== '|')) { endStep(); code += c; plain += c; i++; continue; }
    if ((c === '&' || c === '|') && text[i + 1] === c) { endStep(); code += c + c; plain += c + c; i += 2; continue; }
    if (slash && c === '&' && !/[<>]/.test(text[i - 1] ?? '') && text[i + 1] !== '>') { endStep(); code += c; plain += c; i++; continue; }
    if (c === '|') { endPart(); code += c; plain += c; last = c; i++; continue; }
    add(c); i++;
  }
  endStep();
  return { code, plain, run, nested };
}
export function deleteAliasHelper(script, shell = 'powershell', depth = 0) {
  const text = String(script ?? '');
  if (depth > 3 || !/(?:function|filter)\s+(?:\w+:)?(?:rd|ri|rm|rmdir|del|erase)\b/i.test(text)) return null;
  const { code, plain, run, nested } = codeAndRunText(text, shell);
  // In Bash a function called rd is fine: only a here-document for PowerShell, or text it is given, counts.
  const feeds = shell === 'powershell' ? 0 : code.split('\n').reduce((at, line) => (at.found ? at : { found: line.includes('<<') && RUNS_TEXT.test(line), next: at.next + (line.length + 1) }), { found: false, next: 0 });
  const own = shell === 'powershell' ? code : feeds.found ? code.slice(feeds.next) : '';
  const name = HELPER.exec(own)?.[1]?.toLowerCase();
  if (!name || new RegExp(String.raw`Remove-Alias\b[^\n;|]{0,200}\b${name}\b|(?:Remove-Item|ri|rm|del)\b[^\n;|]{0,200}\balias:\\?${name}\b|(?:Set|New)-Alias\s+(?:-Name\s+)?${name}\b`, 'i').test(plain)) {
    for (const t of run) { const why = deleteAliasHelper(t, 'powershell', depth + 1); if (why) return why; }
    for (const t of nested) if (RUNS_TEXT.test(t)) { const why = deleteAliasHelper(t, 'bash', depth + 1); if (why) return why; }
    return null;
  }
  return `"${name}" is PowerShell's own short name for deleting, and it runs instead of your function, so this script would delete the files it means to use. Give the function another name, such as Read-File`;
}

// ---- MCP tool calls ---------------------------------------------------------------------------------------
const INFRA_SERVER = /railway|cloudflare|supabase|github|gcloud|sprites|^[0-9a-f]{8}-[0-9a-f-]{27}$/i;
const DRIVE_SERVER = /drive|google[-_]?workspace|^gws|composio/i;
const VERBS = new Set(['delete', 'destroy', 'drop', 'purge', 'remove']);
const INFRA_NOUNS = new Set(['service', 'services', 'volume', 'volumes', 'database', 'databases', 'db', 'table', 'tables', 'schema', 'schemas',
  'bucket', 'buckets', 'namespace', 'namespaces', 'project', 'projects', 'worker', 'workers', 'script', 'repo', 'repository',
  'environment', 'environments', 'backup', 'backups', 'instance', 'disk', 'sprite', 'zone']);
// The object of a delete is its last noun; these are re-creatable or recoverable (delete-service-domain deletes a domain).
const MINOR_NOUNS = new Set(['domain', 'variable', 'variables', 'deployment', 'deployments', 'branch', 'file', 'files', 'webhook', 'trigger', 'automation',
  'monitor', 'proxy', 'index', 'flag', 'hook', 'secret', 'config', 'route', 'token', 'label', 'comment', 'member', 'sandbox', 'sandboxes', 'key', 'domains', 'schedule', 'policy', 'role', 'extension', 'feedback', 'notebook', 'cache', 'item', 'items', 'review', 'issue']);
const tokensOf = name => String(name).replace(/([a-z0-9])([A-Z])/g, '$1_$2').toLowerCase().split(/[^a-z0-9]+/).filter(Boolean);
const CLOUDFLARE_RESOURCE_PATH = /\/(?:workers\/scripts|d1\/database|r2\/buckets|storage\/kv\/namespaces|pages\/projects|queues)\/[^/"'`?\s]*\/?(?=["'`?\s)]|$)/;
const D1_QUERY_PATH = /\/d1\/database\/[^/"'`?\s]+\/(?:query|raw)(?![\w-])/;
// Join string pieces so a path built from parts reads as one: "/workers/scripts/" + name -> "/workers/scripts/X".
const joinedCode = code => code.replace(/\$\{[^{}]{0,300}\}/g, 'X').replace(/["'`]\s*\+\s*["'`]/g, '')
  .replace(/(["'`])\s*\.concat\(\s*[\w$.]{1,200}\s*\)/g, 'X$1')
  .replace(/(["'`])\s*\+\s*[\w$.]{1,200}(?:\([^()]{0,200}\)|\[[^[\]]{0,200}\])?(\s*\+\s*["'`])?/g, (_, quote, more) => (more ? 'X' : `X${quote}`));
// SQL inside code: every quote ends a statement, so each string is read on its own.
const codeLosesData = code => statementsLoseData(code.replace(/\\[nrt]/g, ' ').replace(/["'`]/g, ';'));
const DRIVE_SLUG = /^(?:GOOGLE_?DRIVE|ONE_?DRIVE)_(?:\w+_)?(?:(?:HARD_|PERMANENTLY_)?DELETE_(?:FILE|FOLDER|DRIVE|SHARED_DRIVE|ITEM)|EMPTY_TRASH)/i;

function deepStrings(value, out = [], depth = 0) {
  if (depth > 6 || out.length > 200) return out;
  if (typeof value === 'string') out.push(value);
  else if (value && typeof value === 'object') for (const v of Object.values(value)) deepStrings(v, out, depth + 1);
  return out;
}

/** The reason an MCP tool call (mcp__server__tool) is a permanent delete, or null. */
export function permanentDeleteToolReason(toolName, input = {}) {
  const parts = String(toolName ?? '').split('__');
  if (parts[0] !== 'mcp' || parts.length < 3) return null;
  const server = parts[1].toLowerCase(), target = parts.slice(2).join('__');
  const words = tokensOf(target);
  const args = input && typeof input === 'object' ? input : {};
  if (/composio/.test(server) || /composio/i.test(target)) {
    if ([target, ...deepStrings(args)].some(s => DRIVE_SLUG.test(s))) return reason('this permanently deletes Drive files or empties the bin');
  }
  if (DRIVE_SERVER.test(server) || words.includes('drive') || words.includes('drives')) {
    const objects = words.some(w => ['file', 'files', 'folder', 'folders', 'item', 'items', 'trash', 'bin', 'drive', 'drives', 'permanently', 'permanent'].includes(w));
    const excluded = words.some(w => ['permission', 'permissions', 'comment', 'comments', 'reply', 'label', 'labels', 'shortcut', 'from', 'revision', 'revisions'].includes(w));
    if (objects && !excluded && words.some(w => VERBS.has(w) || w === 'empty') && !/sprites/.test(server)) return reason('this permanently deletes Drive files or empties the bin (use the move-to-bin tool instead)');
  }
  if (!INFRA_SERVER.test(server)) return null;
  if (words.some(w => VERBS.has(w))) {
    const nouns = words.filter(w => !VERBS.has(w));
    if (nouns.length && !MINOR_NOUNS.has(nouns.at(-1)) && nouns.some(w => INFRA_NOUNS.has(w))) return reason(`'${target}' deletes online infrastructure or data`);
  }
  const sql = [args.query, args.sql, args.statement].filter(v => typeof v === 'string').join(';\n');
  if (/execute_sql|apply_migration|d1_database_query|database_query|run_sql|query/i.test(target) && sqlLosesData(sql)) return reason('this SQL drops or empties a table or database');
  const code = typeof args.code === 'string' ? args.code : '';
  if (/cloudflare/.test(server)) {
    const joined = joinedCode(code), where = String(args.path ?? args.url ?? '');
    if (/\bDELETE\b|["'`]delete["'`]/.test(joined) && CLOUDFLARE_RESOURCE_PATH.test(joined)) return reason('this code deletes a Cloudflare worker, database, bucket, namespace or project');
    if (String(args.method ?? '').toUpperCase() === 'DELETE' && CLOUDFLARE_RESOURCE_PATH.test(where)) return reason('this deletes a Cloudflare worker, database, bucket, namespace or project');
    if ((D1_QUERY_PATH.test(joined) && codeLosesData(joined)) || (D1_QUERY_PATH.test(where) && deepStrings(args).some(s => sqlLosesData(s)))) return reason('this SQL drops or empties a live D1 table');
  }
  const mutation = /railway/.test(server) && typeof args.query === 'string' ? args.query.search(/\bmutation\b/) : -1;
  if (mutation >= 0 && /\b(?:service|volume|project|environment|bucket)Delete\b/.test(args.query.slice(mutation))) return reason('this Railway mutation deletes infrastructure');
  if (/gcloud/.test(server) && /run_gcloud/i.test(target)) {
    const list = Array.isArray(args.args) ? args.args.filter(a => typeof a === 'string') : String(args.command ?? args.args ?? '').split(/\s+/);
    const words2 = list[0] === 'gcloud' ? list.slice(1) : list;
    const what = cloudCli('gcloud', words2);
    if (what) return reason(what);
  }
  return null;
}
