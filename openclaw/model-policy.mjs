// Offline only. The installed health collector and its isolated test modules
// must still load without neighbouring files or a live gateway.
import { readFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';

export function renderPolicy(policy) {
  const { primaries, firstFallback, extraProvider, excludedProvider } = policy;
  const model = id => typeof id === 'string' && /^[a-z0-9-]+\/[a-z0-9.-]+$/.test(id);
  const provider = id => typeof id === 'string' && /^[a-z0-9-]+$/.test(id);
  if (!Array.isArray(primaries) || !primaries.length || !primaries.every(model) ||
      new Set(primaries).size !== primaries.length || !model(firstFallback) || primaries.includes(firstFallback) ||
      !provider(extraProvider) || !provider(excludedProvider) ||
      Object.keys(policy).length !== 4 ||
      [...primaries, firstFallback, extraProvider].some(id => id.includes(excludedProvider))) {
    throw new Error('Invalid model policy');
  }
  const code = [
    '// Generated from model-policy.json by model-policy.mjs',
    `const PRIMARY_ALLOWED = ${JSON.stringify(primaries)};`,
    `const FIRST_FALLBACK = ${JSON.stringify(firstFallback)};`,
    `const PAID_ALLOWED = /^${extraProvider}\\//i;`,
    `const EXCLUDED_PROVIDER = /${excludedProvider}/i;`,
    '// End generated model policy',
  ].join('\n');
  const quote = value => '`' + value + '`';
  const guidance = [
    '<!-- model-policy -->',
    `Allowed primary models are ${primaries.map(quote).join(' or ')}.`,
    `The first fallback must be ${quote(firstFallback)}. Any additional fallbacks must use ${quote(extraProvider + '/*')}.`,
    `Every model in the global chain must appear in the allowlist. The check rejects ${quote(excludedProvider)} in allowlist keys or agent model overrides.`,
    '<!-- end model-policy -->',
  ].join('\n');
  return { code, guidance };
}

export function policyBlocks() {
  return renderPolicy(JSON.parse(readFileSync(new URL('./model-policy.json', import.meta.url), 'utf8')));
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const { code, guidance } = policyBlocks();
  console.log(code + '\n\n' + guidance);
}
