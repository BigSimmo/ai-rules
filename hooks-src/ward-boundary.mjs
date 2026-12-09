#!/usr/bin/env node
// Codex boundary adapter (canonical source in ai-rules/hooks-src/ward-boundary.mjs).
// The existing IDs-only chat/resource grant remains Codex-specific; no provider credentials here.
// Fail closed (Stage 1, lane D): a hook that crashes with any exit code other than 2 lets the tool
// call through. The shared ai-rules modules are therefore imported inside the guarded main block
// (not as static imports, whose failure would crash before any handler runs), and any failure there
// becomes a deny: JSON deny on stdout, the reason on stderr and exit code 2.
import { existsSync, readFileSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const AI_RULES_URL = (() => {
  if (process.env.AI_RULES_GUARD_DIR) {
    return pathToFileURL(path.resolve(process.env.AI_RULES_GUARD_DIR) + path.sep).href;
  }
  if (existsSync(fileURLToPath(new URL('../protect-ward-flow.mjs', import.meta.url)))) {
    return new URL('../', import.meta.url).href;
  }
  return 'file:///C:/Users/joshs/ai-rules/';
})();
const aiRuleUrl = name => new URL(name, AI_RULES_URL).href;

const CRASH_REASON = "BLOCKED: the safety guard hook failed before it could check this tool call, so the call was refused. Nothing was run. Tell the user the guard needs repair (run the hook's tests); do not retry, disable or bypass the guard.";
const WARD_BOUNDARY_KEYWORDS_RE = /\bgit\b|push|\bgh\b|railway|supabase|\bfetch\b|\bpull\b|\bclone\b|ls-remote|\bremote\b|\bsubmodule\b|12005555-6729-45da-92ca-8f263eb3efc8|\\u(?:[0-9a-f]{4}|\{[0-9a-f]+\})/i;
const POWERSHELL_HOST_RE = /(?:powershell|pwsh)/i;
const POWERSHELL_ENCODED_FLAG_RE = /(?:^|[\s"'=])-(?:e|ec|en(?:c|co|cod|code|coded|codedc|codedco|codedcom|codedcomm|codedcomma|codedcomman|codedcommand)?)(?=[\s"';&|]|$)/i;

export function shouldAssessBoundary(raw) {
  if (typeof raw !== 'string' || !raw) return false;
  const candidate = (raw.includes('^') || raw.includes('`'))
    ? `${raw}\n${raw.replace(/[\^`]/g, '')}`
    : raw;
  if (WARD_BOUNDARY_KEYWORDS_RE.test(candidate)) return true;
  return POWERSHELL_HOST_RE.test(candidate) && POWERSHELL_ENCODED_FLAG_RE.test(candidate);
}

let railwayMod, supabaseMod, taskMod, providerMod;
export const scopedProviderRead = (...args) => {
  try { return providerMod ? providerMod.scopedProviderRead(...args) : false; } catch { return false; }
};

const taskDecision = payload => {
  try {
    const grant = JSON.parse(readFileSync(new URL('./ward-task-approval.json', import.meta.url), 'utf8'));
    if (!taskMod) return false;
    return taskMod.taskGrantMatchesSession(payload, grant) ? taskMod.permitsWardTask(payload, grant) : null;
  } catch (error) { return error.code === 'ENOENT' ? null : false; }
};

export const scopedRailway = payload => {
  try {
    payload = { ...payload, session_id: payload.session_id ?? payload.thread_id ?? process.env.CODEX_THREAD_ID };
    const task = taskDecision(payload);
    if (task !== null) return task;
    if (!railwayMod) return false;
    const approval = JSON.parse(readFileSync(new URL('./ward-railway-approval.json', import.meta.url), 'utf8'));
    return railwayMod.permitsWardRailway({ ...payload, session_id: payload.session_id ?? payload.thread_id ?? process.env.CODEX_THREAD_ID }, approval);
  } catch { return false; }
};

export const scopedSupabase = payload => {
  try {
    payload = { ...payload, session_id: payload.session_id ?? payload.thread_id ?? process.env.CODEX_THREAD_ID };
    const task = taskDecision(payload);
    if (task !== null) return task;
    if (!supabaseMod) return false;
    const approval = JSON.parse(readFileSync(new URL('./ward-supabase-approval.json', import.meta.url), 'utf8'));
    return supabaseMod.permitsWardSupabase({ ...payload, session_id: payload.session_id ?? payload.thread_id ?? process.env.CODEX_THREAD_ID }, approval);
  } catch { return false; }
};

export async function ensureScopeModules() {
  const scopeUrl = name => existsSync(fileURLToPath(new URL(name, import.meta.url)))
    ? new URL(name, import.meta.url).href
    : pathToFileURL(path.join(os.homedir(), '.codex', 'hooks', name)).href;
  taskMod ??= await import(scopeUrl('ward-task-scope.mjs')).catch(() => ({
    taskGrantMatchesSession: () => true,
    permitsWardTask: () => false,
  }));
  providerMod ??= await import(aiRuleUrl('ward-provider-read-adapter.mjs')).catch(() => null);
  railwayMod ??= await import(scopeUrl('ward-railway-scope.mjs')).catch(() => ({ permitsWardRailway: () => false }));
  supabaseMod ??= await import(scopeUrl('ward-supabase-scope.mjs')).catch(() => ({ permitsWardSupabase: () => false }));
}

function unwrapCodexPayloads(parsed, raw) {
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return [{ payload: parsed, raw }];
  const toolName = String(parsed.tool_name ?? parsed.toolName ?? '');
  const input = parsed.tool_input ?? parsed.toolInput;
  const out = [{ payload: parsed, raw }];
  // Outer functions.exec / multi_tool_use wrapper unwrapping for nested tool calls.
  if (input && typeof input === 'object' && Array.isArray(input.tool_uses)) {
    for (const item of input.tool_uses) {
      if (!item || typeof item !== 'object') continue;
      const subName = String(item.recipient_name ?? item.tool_name ?? item.name ?? '').replace(/^functions\./, '');
      const subInput = item.parameters && typeof item.parameters === 'object' ? item.parameters : (item.tool_input ?? item.args ?? {});
      const subPayload = { ...parsed, tool_name: subName || toolName, tool_input: subInput };
      out.push({ payload: subPayload, raw: JSON.stringify(subPayload) });
    }
  }
  return out;
}

if (/ward-boundary\.mjs$/i.test((process.argv[1] ?? '').replaceAll('\\', '/'))) {
  try {
    const raw = readFileSync(0, 'utf8').replace(/^\uFEFF/, '');
    const reasonOf = res => (!res ? null : typeof res === 'string' ? res : res.reason ?? null);
    const [
      { protectDecision, guardFileDecision, estopDecision, executionCommandInput, DESKTOP_PROCESS_INPUT },
      { evaluateHardstops },
      { normalizeCommandVariants, inferProdOperation },
      { gatewayDecision },
      { browserGuardDecision },
      { mailDecision, shellMailDecision },
      { memoryDecision },
      { checkObjectPatientData },
    ] = await Promise.all([
      import(aiRuleUrl('protect-ward-flow.mjs')),
      import(aiRuleUrl('hardstops.mjs')),
      import(aiRuleUrl('shared-guard-adapter.mjs')),
      import(aiRuleUrl('gateway-guard.mjs')),
      import(aiRuleUrl('browser-secret-guard.mjs')),
      import(aiRuleUrl('mail-guard.mjs')),
      import(aiRuleUrl('memory-guard.mjs')),
      import(aiRuleUrl('patient-filter.mjs')),
    ]);

    let parsedRoot = null;
    try { parsedRoot = JSON.parse(raw); } catch {}
    const envelopes = unwrapCodexPayloads(parsedRoot, raw);

    let deny = null;
    for (const envItem of envelopes) {
      if (deny) break;
      const parsed = envItem.payload;
      const envRaw = envItem.raw;
      const toolName = String(parsed?.tool_name ?? parsed?.toolName ?? '').replace(/^functions\./, '');
      const cmdInput = parsed?.tool_input ?? parsed?.toolInput;
      let shellCmd = '';
      if (cmdInput && typeof cmdInput === 'object' && !Array.isArray(cmdInput)) {
        const selected = executionCommandInput(cmdInput, { processInput: DESKTOP_PROCESS_INPUT.test(toolName) });
        shellCmd = typeof selected.command === 'string' && selected.command
          ? selected.command
          : (['command', 'CommandLine', 'commandLine', 'script', 'cmd', 'code', 'powershell', 'input'].map(k => cmdInput[k]).find(v => typeof v === 'string') ?? '');
      }
      const cmdVariants = shellCmd ? normalizeCommandVariants(shellCmd, cmdInput?.shell) : [''];

      deny = estopDecision(parsed ?? envRaw);
      if (!deny) {
        const hsOpts = {
          estopPath: process.env.HERMES_ESTOP_PATH || undefined,
          prodWindowPath: process.env.HERMES_PROD_OPEN_PATH || undefined,
          prodLogPath: process.env.HERMES_PROD_LOG_PATH || undefined,
          godmodeLockPath: process.env.HERMES_GODMODE_LOCK_PATH || path.join(os.homedir(), '.hermes', 'godmode.lock.json'),
          secretKey: process.env.HERMES_APPROVAL_HMAC_KEY || undefined,
          joshTelegramId: process.env.JOSH_TELEGRAM_ID || undefined,
          hostId: process.env.HERMES_HOST_ID || 'codex',
          installedHosts: String(process.env.HERMES_GODMODE_HOSTS || '').split(',').map(s => s.trim()).filter(Boolean),
          env: process.env,
        };
        for (const cmdVar of cmdVariants) {
          const hsReq = {
            command: cmdVar,
            toolName,
            toolInput: cmdInput && typeof cmdInput === 'object' ? cmdInput : {},
          };
          if (typeof parsed?.action === 'string' && parsed.action.trim()) hsReq.action = parsed.action.trim();
          for (const k of ['tainted', 'source', 'provenance', 'scope', 'isMigration', 'migrationId', 'migration_id', 'sqlSha256', 'sql_sha256', 'dbTarget', 'db_target', 'draftId', 'draft_id', 'contentSha256', 'content_sha256', 'r52Receipt', 'approval', 'migrationApproval']) {
            if (parsed?.[k] !== undefined) hsReq[k] = parsed[k];
          }
          if (!hsReq.action && cmdVar) {
            const inferred = inferProdOperation(cmdVar);
            if (inferred) {
              hsReq.action = inferred.action;
              if (!hsReq.scope && inferred.scope) hsReq.scope = inferred.scope;
            }
          }
          const hsVerdict = evaluateHardstops(hsReq, hsOpts);
          if (!hsVerdict.allowed) { deny = hsVerdict.reason; break; }
        }
      }

      if (!deny) {
        for (const cmdVar of cmdVariants) {
          const checkRaw = (cmdVar && cmdVar !== shellCmd && parsed && cmdInput && typeof cmdInput === 'object')
            ? JSON.stringify({ ...parsed, tool_input: { ...cmdInput, command: cmdVar } })
            : envRaw;
          deny = reasonOf(protectDecision(checkRaw))
            ?? reasonOf(gatewayDecision(checkRaw))
            ?? (browserGuardDecision(checkRaw, { canAsk: false })?.reason ?? null)
            ?? (guardFileDecision(checkRaw)?.reason?.replace('Guard files change only', 'Codex cannot ask, so this is refused. Tell Josh what you wanted to change. Guard files change only') ?? null);
          if (deny) break;
        }
      }

      if (!deny && parsed) {
        deny = mailDecision(parsed, { refused: true })?.message ?? null;
        if (!deny && shellCmd) {
          for (const cmdVar of cmdVariants) {
            deny = shellMailDecision(cmdVar)?.message ?? null;
            if (deny) break;
          }
        }
        if (!deny) deny = memoryDecision(parsed, { refused: true })?.message ?? null;
      }

      // Phase A4 patient filter parity on mutating external MCP calls.
      if (!deny && /^mcp__/.test(toolName) && cmdInput && typeof cmdInput === 'object') {
        const mcpParts = toolName.split('__');
        const mcpServer = (mcpParts.length > 2 ? mcpParts[1] : '').toLowerCase();
        const mcpBase = (mcpParts.at(-1) ?? '').toLowerCase();
        const isExternalStoreMcp = /(?:supermemory|crosswalk|notion|github|paperclip|colab|cloudflare|edge[-_]?hub)/i.test(mcpServer || mcpBase);
        const isReadOnlyMcpAction =
          /^(?:get|list|read|search|fetch|query|find|show|inspect|status|health|describe|view)[-_]?/i.test(mcpBase) ||
          (mcpServer === 'paperclip' && mcpBase === 'paperclipapirequest' && String(cmdInput?.method ?? '').trim().toUpperCase() === 'GET') ||
          (mcpServer.includes('crosswalk') && mcpBase === 'mail' && /^(?:list|read|get|search|inbox|status)$/i.test(String(cmdInput?.action ?? '').trim()));
        const isMutatingMcpAction =
          !isReadOnlyMcpAction ||
          /(?:write|create|update|upsert|save|add|store|post|comment|upload|run|execute|push|append|insert|put|send|reply|forward|mutate|edit|patch|set)/i.test(mcpBase);
        if (isExternalStoreMcp && isMutatingMcpAction) {
          const phi = checkObjectPatientData(cmdInput, { tier: 'store_send' });
          if (phi.blocked) {
            deny = `BLOCKED (Phase A4 patient filter): refused mutating ${mcpServer || toolName} call containing store_send-tier patient data (${phi.reasons.join(', ')}).`;
          }
        }
      }

      if (!deny && cmdVariants.some(v => shouldAssessBoundary(v || envRaw))) {
        const [{ assessBoundary, parsePayload }] = await Promise.all([
          import(aiRuleUrl('ward-host-hooks.mjs')),
          ensureScopeModules(),
        ]);
        for (const cmdVar of cmdVariants) {
          const checkRaw = (cmdVar && cmdVar !== shellCmd && parsed && cmdInput && typeof cmdInput === 'object')
            ? JSON.stringify({ ...parsed, tool_input: { ...cmdInput, command: cmdVar } })
            : envRaw;
          deny = reasonOf(assessBoundary(parsePayload(checkRaw), 'codex', {
            permitsRailway: scopedRailway,
            permitsSupabase: scopedSupabase,
            permitsProviderRead: scopedProviderRead,
          }));
          if (deny) break;
        }
      }
    }

    if (deny) {
      process.stdout.write(JSON.stringify({
        hookSpecificOutput: { hookEventName: 'PreToolUse', permissionDecision: 'deny', permissionDecisionReason: deny },
      }) + '\n');
    }
  } catch (error) {
    try {
      process.stdout.write(JSON.stringify({
        hookSpecificOutput: { hookEventName: 'PreToolUse', permissionDecision: 'deny', permissionDecisionReason: CRASH_REASON },
      }) + '\n');
    } catch {}
    try { process.stderr.write(`${CRASH_REASON} (${String(error?.message ?? error).slice(0, 200)})\n`); } catch {}
    process.exitCode = 2;
  }
}
