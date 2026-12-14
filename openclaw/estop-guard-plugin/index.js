// OpenClaw gateway plugin: blocks every non-read-only tool call while ESTOP is active.
// Registered at high priority so a block here is terminal (see docs/plugins/hooks/tool-policy.md).
import { definePluginEntry } from 'openclaw/plugin-sdk/plugin-entry';
import { createRemoteChecker, decide, startupMessage, DEFAULT_READ_ONLY_TOOLS } from './estop-core.mjs';
import { decideCloudExec, settings as cloudSettings } from './cloud-origin-core.mjs';

const DEFAULT_FILES = ['/data/.openclaw/ESTOP', '/data/.openclaw/state/stop-all-agents.json'];

export default definePluginEntry({
  id: 'josh-estop-guard',
  name: 'Josh ESTOP guard',
  description: 'Blocks agent tool calls while the global emergency stop is active, and risky PC commands from runs Josh did not start.',
  register(api) {
    const cfg = api.pluginConfig ?? api.config ?? {};
    const files = Array.isArray(cfg.estopFiles) && cfg.estopFiles.length ? cfg.estopFiles : DEFAULT_FILES;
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

    api.on(
      'before_tool_call',
      async (event) => {
        try {
          return (await decide({ toolName: event?.toolName, files, remoteCheck, readOnlyTools })) ?? undefined;
        } catch (err) {
          return { block: true, blockReason: `BLOCKED: ESTOP guard error (fail-closed): ${String(err?.message ?? err).slice(0, 200)}` };
        }
      },
      { priority: 1000 },
    );

    // Cloud-origin node exec (route openclaw-node): in a run not proven to be Josh's, exec on the PC node is refused when
    // it asks for a vital-set action or cannot be read; every other command runs, writes and installs included (Josh's
    // 13 Dec 2026 "Yes, all four"). The refusal names the pc-shell-gate submit line. See cloud-origin-core.mjs.
    const cloud = cloudSettings(cfg);
    log(`[josh-estop-guard] Cloud-origin node exec check ${cloud.enabled ? 'active' : 'OFF'} (default exec host ${cloud.defaultExecHost}; submit line ${cloud.pcNode && cloud.pcGate ? 'configured' : 'not configured'}).`);
    api.on(
      'before_tool_call',
      (event, ctx) => {
        try {
          const r = decideCloudExec({ toolName: event?.toolName, params: event?.params, ctx, cfg });
          // One log line per refusal, so a block can be proved from the gateway log (14 Dec 2026).
          if (r?.block) { try { log(`[josh-estop-guard] Cloud-origin block: tool ${String(event?.toolName ?? '?').slice(0, 40)}: ${String(r.blockReason).slice(0, 240)}`); } catch { /* still block */ } }
          return r;
        } catch (err) {
          const blockReason = `BLOCKED: Cloud-origin exec check error (fail-closed): ${String(err?.message ?? err).slice(0, 200)}`;
          try { log(`[josh-estop-guard] Cloud-origin block: tool ${String(event?.toolName ?? '?').slice(0, 40)}: ${blockReason}`); } catch { /* still block */ }
          return { block: true, blockReason };
        }
      },
      { priority: 999 },
    );
  },
});
