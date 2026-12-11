// OpenClaw gateway plugin: blocks every non-read-only tool call while ESTOP is active.
// Registered at high priority so a block here is terminal (see docs/plugins/hooks/tool-policy.md).
import { definePluginEntry } from 'openclaw/plugin-sdk/plugin-entry';
import { createRemoteChecker, decide, DEFAULT_READ_ONLY_TOOLS } from './estop-core.mjs';

const DEFAULT_FILES = ['/data/.openclaw/ESTOP', '/data/.openclaw/state/stop-all-agents.json'];

export default definePluginEntry({
  id: 'josh-estop-guard',
  name: 'Josh ESTOP guard',
  description: 'Blocks agent tool calls while the global emergency stop is active.',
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
    log(`[josh-estop-guard] ESTOP guard active (before_tool_call, priority 1000). Watching files: ${files.join(', ')}${cfg.remoteUrl ? `; remote: ${cfg.remoteUrl}` : '; remote: none'}`);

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
  },
});
