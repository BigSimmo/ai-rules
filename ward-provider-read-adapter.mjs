// Local operator-attestation admission, independent of historical provider grants.
// The native hook envelope supplies session provenance; tool arguments cannot do so.
import { execFileSync } from 'node:child_process';
import { openSync, fstatSync, readSync, closeSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

const legacyHelper = fileURLToPath(new URL('./ward_provider_reads.py', import.meta.url));
const verifiedHelper = 'C:/Users/joshs/.codex/hooks/ward-operator-approval/ward_provider_reads.py';
const python = 'C:/Users/joshs/AppData/Local/Programs/Python/Python312/python.exe';

export function scopedProviderRead(payload) {
  try {
    // Observed native subagents retain the root session_id. Presence, even
    // null, is therefore a refusal; a primary-session lookup alone is insufficient.
    if (payload && (Object.hasOwn(payload, 'agent_id') || Object.hasOwn(payload, 'agent_type'))) return false;
    // Operator admissions use independently checked exact-scope approvals.
    // Other existing task-specific kinds retain their owning validator; no
    // new route or authority is inferred for an unknown kind here.
    const limit = 32768;
    const fd = openSync('C:/Users/joshs/.codex/hooks/ward-provider-read-approvals.json', 'r');
    let records;
    try {
      const stat = fstatSync(fd);
      if (!stat.isFile() || stat.size > limit) return false;
      // Read one extra byte to reject growth after fstat, even on short reads.
      const raw = Buffer.alloc(limit + 1);
      let used = 0;
      while (used < raw.length) {
        const n = readSync(fd, raw, used, raw.length - used, null);
        if (!n) break;
        used += n;
      }
      if (used !== stat.size || used > limit) return false;
      records = JSON.parse(raw.subarray(0, used).toString('utf8')).approvals;
    } finally {
      closeSync(fd);
    }
    if (!Array.isArray(records) || records.length > 32) return false;
    const matching = records.filter(row => row?.subjectSessionId === payload?.session_id);
    if (matching.length !== 1) return false;
    const operator = matching[0].kind === 'operator-attestation';
    if (operator && matching[0].schemaVersion !== 2) return false;
    const helper = operator ? verifiedHelper : legacyHelper;
    // Forward only execution metadata. Never send prompts, approval prose, or credentials.
    const input = payload?.tool_input ?? payload?.toolInput;
    const envelope = {
      session_id: payload?.session_id, thread_id: payload?.thread_id,
      cwd: payload?.cwd, tool_name: payload?.tool_name ?? payload?.toolName,
      hook_event_name: payload?.hook_event_name, turn_id: payload?.turn_id,
      tool_input: input,
    };
    const result = execFileSync(python, ['-E', '-s', '-B', helper, 'decide'], {
      input: JSON.stringify(envelope), encoding: 'utf8', timeout: 12_000,
      maxBuffer: 4096, windowsHide: true, stdio: ['pipe', 'pipe', 'ignore'],
    });
    return result.trim() === 'true';
  } catch { return false; }
}
