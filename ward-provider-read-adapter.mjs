// Local operator-attestation admission, independent of historical provider grants.
// The native hook envelope supplies session provenance; tool arguments cannot do so.
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const helper = fileURLToPath(new URL('./ward_provider_reads.py', import.meta.url));
const python = 'C:/Users/joshs/AppData/Local/Programs/Python/Python312/python.exe';

export function scopedProviderRead(payload) {
  try {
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
