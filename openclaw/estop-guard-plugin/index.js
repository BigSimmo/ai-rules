// OpenClaw gateway plugin: blocks every non-read-only tool call while ESTOP is active.
// Registered at high priority so a block here is terminal (see docs/plugins/hooks/tool-policy.md).
import { definePluginEntry } from 'openclaw/plugin-sdk/plugin-entry';
import { createRemoteChecker, decide, startupMessage, DEFAULT_READ_ONLY_TOOLS } from './estop-core.mjs';
import { decideCoreNode, settings as nodeSettings } from './cloud-origin-core.mjs';

const DEFAULT_FILES = ['/data/.openclaw/ESTOP', '/data/.openclaw/state/stop-all-agents.json'];
const DEFAULT_PAUSE_DIR = '/data/.openclaw/agent-pauses';

export default definePluginEntry({
  id: 'josh-estop-guard',
  name: 'Josh ESTOP guard',
  description: 'Blocks agent tool calls while the global emergency stop is active, and node calls that would release the ESTOP or read a secret on Josh\'s PC.',
  register(api) {
    const cfg = api.pluginConfig ?? api.config ?? {};
    const files = Array.isArray(cfg.estopFiles) && cfg.estopFiles.length ? cfg.estopFiles : DEFAULT_FILES;
    const pauseDir = typeof cfg.agentPauseDir === 'string' && cfg.agentPauseDir ? cfg.agentPauseDir : DEFAULT_PAUSE_DIR;
    const readOnlyTools = Array.isArray(cfg.readOnlyTools) ? cfg.readOnlyTools : DEFAULT_READ_ONLY_TOOLS;
    const remoteCheck = cfg.remoteUrl
      ? createRemoteChecker({
          url: cfg.remoteUrl,
          token: cfg.remoteTokenEnv ? process.env[cfg.remoteTokenEnv] : undefined,
          cacheMs: cfg.remoteCacheMs,
          staleMs: cfg.remoteStaleMs,
        })
      : null;

    const log = typeof api.logger?.info === 'function' ? (m) => api.logger.info(m) : (m) => console.log(m);
    log(startupMessage(files, cfg));

    // Josh, 19 Dec 2026 (guard strip): the Cloud-origin second hook (vital-set keyword refusals for runs
    // Josh did not start) is gone. This one hook enforces the ESTOP and, for calls that reach the PC node, the core
    // ESTOP and secret lines for every run (decideCoreNode in cloud-origin-core.mjs). Any error fails closed.
    const node = nodeSettings(cfg);
    log(`[josh-estop-guard] Core node check ${node.enabled ? 'active' : 'OFF'} (default exec host ${node.defaultExecHost}).`);
    api.on(
      'before_tool_call',
      async (event, ctx) => {
        try {
          const stop = await decide({ toolName: event?.toolName, files, remoteCheck, readOnlyTools, agentId: ctx?.agentId ?? ctx?.agent?.id, pauseDir });
          if (stop) return stop;
          const r = decideCoreNode({ toolName: event?.toolName, params: event?.params, ctx, cfg });
          // One log line per refusal, so a block can be proved from the gateway log (14 Dec 2026).
          if (r?.block) { try { log(`[josh-estop-guard] Core node block: tool ${String(event?.toolName ?? '?').slice(0, 40)}: ${String(r.blockReason).slice(0, 240)}`); } catch { /* still block */ } }
          return r ?? undefined;
        } catch (err) {
          return { block: true, blockReason: `BLOCKED: ESTOP guard error (fail-closed): ${String(err?.message ?? err).slice(0, 200)}` };
        }
      },
      { priority: 1000 },
    );
  },
});
