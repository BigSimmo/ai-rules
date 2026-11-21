#!/usr/bin/env node
// User-maintained PR helper. Importing this module performs no subprocess or API call.
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createHash } from 'node:crypto';

const shaPattern = /^[0-9a-f]{40}$/i;
const fingerprintPattern = /^[0-9a-f]{64}$/;
const repoPattern = /^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/;
function requireThat(ok, message) { if (!ok) throw new Error(message); }
function keys(object, required, optional = []) {
  requireThat(object && typeof object === 'object' && !Array.isArray(object), 'Expected an object');
  requireThat(required.every(k => Object.hasOwn(object, k)), `Missing fields: ${required.filter(k => !Object.hasOwn(object, k)).join(', ')}`);
  requireThat(Object.keys(object).every(k => [...required, ...optional].includes(k)), 'Unknown schema field');
}
function nonempty(value) { return typeof value === 'string' && value.trim().length > 0; }
export function validateSpec(spec) {
  keys(spec, ['schemaVersion', 'repository', 'pr', 'headSha', 'approvedThreadIds', 'items']);
  requireThat(spec.schemaVersion === 2, 'Legacy or unsupported spec: run inspect and approve a fresh schemaVersion 2 feedback snapshot');
  requireThat( repoPattern.test(spec.repository) && Number.isSafeInteger(spec.pr) && spec.pr > 0 && shaPattern.test(spec.headSha), 'Invalid version, repository, PR or head SHA');
  requireThat(Array.isArray(spec.approvedThreadIds) && Array.isArray(spec.items), 'Expected approval and item arrays');
  requireThat(spec.approvedThreadIds.every(nonempty) && new Set(spec.approvedThreadIds).size === spec.approvedThreadIds.length, 'Invalid or duplicate approved thread ID');
  const ids = new Set();
  for (const item of spec.items) {
    keys(item, ['threadId', 'disposition', 'body', 'evidence', 'feedbackVersion'], ['sha']);
    requireThat(typeof item.feedbackVersion === 'string' && fingerprintPattern.test(item.feedbackVersion), 'A disposition needs the exact approved feedbackVersion from inspect');
    requireThat(nonempty(item.threadId) && !ids.has(item.threadId), 'Invalid or duplicate item thread ID');
    ids.add(item.threadId);
    requireThat(['fixed', 'no-change', 'park', 'needs-clarification', 'out-of-scope'].includes(item.disposition), 'Unknown disposition');
    requireThat(nonempty(item.body) && nonempty(item.evidence), 'A disposition needs reply text and evidence/provenance');
    if (item.disposition === 'fixed') requireThat(shaPattern.test(item.sha) && item.sha.toLowerCase() === spec.headSha.toLowerCase(), 'Fixed SHA must equal the expected PR head');
    else requireThat(!Object.hasOwn(item, 'sha'), 'Only fixed items may have a SHA; no-change needs explicit provenance');
  }
  for (const id of spec.approvedThreadIds) {
    requireThat(ids.has(id), `Approved ID is missing an item: ${id}`);
    requireThat(['fixed', 'no-change'].includes(spec.items.find(i => i.threadId === id).disposition), 'Parked, clarification and out-of-scope items must remain open');
  }
  return spec;
}

export function createClient(run = (args) => execFileSync('gh', args, { encoding: 'utf8', maxBuffer: 50 * 1024 * 1024 })) {
  return {
    graphql(query, variables = {}) {
      const args = ['api', 'graphql', '-f', `query=${query}`];
      for (const [key, value] of Object.entries(variables)) if (value !== undefined) args.push(typeof value === 'number' || typeof value === 'boolean' ? '-F' : '-f', `${key}=${value}`);
      const result = JSON.parse(run(args));
      requireThat(!result.errors?.length && result.data, `GraphQL request failed: ${JSON.stringify(result.errors || 'missing data')}`);
      return result.data;
    },
    issueComments(repository, pr) {
      // --slurp retains page boundaries and permits exact validation before flattening.
      const pages = JSON.parse(run(['api', '--paginate', '--slurp', `repos/${repository}/issues/${pr}/comments?per_page=100`]));
      requireThat(Array.isArray(pages) && pages.every(Array.isArray), 'Incomplete or malformed REST comment pagination');
      return pages.flat();
    },
  };
}

export function collectPages(fetchPage) {
  const nodes = [], cursors = new Set();
  let cursor;
  do {
    const page = fetchPage(cursor);
    requireThat(page && Array.isArray(page.nodes) && page.pageInfo && typeof page.pageInfo.hasNextPage === 'boolean', 'Incomplete collection: missing nodes/pageInfo');
    nodes.push(...page.nodes);
    if (!page.pageInfo.hasNextPage) return nodes;
    cursor = page.pageInfo.endCursor;
    requireThat(nonempty(cursor) && !cursors.has(cursor), 'Incomplete collection: missing or repeated cursor');
    cursors.add(cursor);
  } while (true);
}
function target(repository, pr) {
  requireThat(typeof repository === 'string' && repoPattern.test(repository) && Number.isSafeInteger(pr) && pr > 0, 'Invalid repository or PR');
  const [owner, name] = repository.split('/');
  return { owner, name, number: pr };
}
const targetFields = 'id number headRefOid headRefName baseRefName title state mergeable mergeStateStatus reviewDecision autoMergeRequest { enabledAt }';
function getPR(client, repository, pr) {
  const data = client.graphql(`query Target($owner:String!, $name:String!, $number:Int!) { repository(owner:$owner,name:$name) { nameWithOwner pullRequest(number:$number) { ${targetFields} } } }`, target(repository, pr));
  requireThat(data.repository?.nameWithOwner?.toLowerCase() === repository.toLowerCase() && data.repository.pullRequest?.number === pr, 'Repository/PR identity mismatch');
  return data.repository.pullRequest;
}
function threads(client, repository, pr) {
  return collectPages(cursor => client.graphql(`query Threads($owner:String!, $name:String!, $number:Int!, $cursor:String) { repository(owner:$owner,name:$name) { pullRequest(number:$number) { reviewThreads(first:100,after:$cursor) { nodes { id isResolved isOutdated path line } pageInfo { hasNextPage endCursor } } } } }`, { ...target(repository, pr), cursor }).repository?.pullRequest?.reviewThreads);
}
function comments(client, threadId) {
  return collectPages(cursor => client.graphql(`query Comments($threadId:ID!, $cursor:String) { node(id:$threadId) { ... on PullRequestReviewThread { comments(first:100,after:$cursor) { nodes { id databaseId author { login } body createdAt updatedAt replyTo { databaseId } } pageInfo { hasNextPage endCursor } } } } }`, { threadId, cursor }).node?.comments);
}
function threadState(client, threadId) {
  const state = client.graphql(`query ThreadState($threadId:ID!) { node(id:$threadId) { ... on PullRequestReviewThread { id isResolved pullRequest { number headRefOid repository { nameWithOwner } } } } }`, { threadId }).node;
  requireThat(state?.id === threadId && typeof state.isResolved === 'boolean', 'Thread unavailable');
  return state;
}
function assertBinding(state, spec) {
  requireThat(state.pullRequest?.number === spec.pr && state.pullRequest?.repository?.nameWithOwner?.toLowerCase() === spec.repository.toLowerCase(), 'Thread does not belong to expected repository/PR');
  requireThat(state.pullRequest.headRefOid?.toLowerCase() === spec.headSha.toLowerCase(), 'PR head changed; recollect and approve a new disposition');
}
// Content is included as well as timestamps: same-ID/same-time edits invalidate approval.
export function feedbackVersion(state, threadComments) {
  requireThat(state && nonempty(state.id) && typeof state.isResolved === 'boolean' && Array.isArray(threadComments), 'Incomplete feedback snapshot');
  const ids = new Set();
  const versions = threadComments.map(c => {
    requireThat(c && nonempty(c.id) && !ids.has(c.id) && typeof c.body === 'string' && nonempty(c.updatedAt), 'Incomplete feedback comment identity/version');
    ids.add(c.id);
    return [c.id, c.updatedAt, c.body];
  });
  return createHash('sha256').update(JSON.stringify([state.id, state.isResolved, versions])).digest('hex');
}
export function inspect(client, repository, pr) {
  const initial = getPR(client, repository, pr);
  const reviewThreads = threads(client, repository, pr).map(t => {
    const allComments = comments(client, t.id);
    return { ...t, comments: allComments, feedbackVersion: feedbackVersion(t, allComments) };
  });
  const reviews = collectPages(cursor => client.graphql(`query Reviews($owner:String!, $name:String!, $number:Int!, $cursor:String) { repository(owner:$owner,name:$name) { pullRequest(number:$number) { reviews(first:100,after:$cursor) { nodes { id author { login } state body submittedAt updatedAt } pageInfo { hasNextPage endCursor } } } } }`, { ...target(repository, pr), cursor }).repository?.pullRequest?.reviews);
  const checks = collectPages(cursor => {
    const connection = client.graphql(`query Checks($owner:String!, $name:String!, $number:Int!, $cursor:String) { repository(owner:$owner,name:$name) { pullRequest(number:$number) { commits(last:1) { nodes { commit { statusCheckRollup { contexts(first:100,after:$cursor) { nodes { __typename ... on CheckRun { name status conclusion detailsUrl } ... on StatusContext { context state targetUrl } } pageInfo { hasNextPage endCursor } } } } } } } } }`, { ...target(repository, pr), cursor }).repository?.pullRequest?.commits?.nodes;
    requireThat(Array.isArray(connection) && connection.length === 1, 'Incomplete check collection: no unique head commit');
    const rollup = connection[0].commit?.statusCheckRollup;
    return rollup === null ? { nodes: [], pageInfo: { hasNextPage: false } } : rollup?.contexts;
  });
  const issueComments = client.issueComments(repository, pr);
  requireThat(getPR(client, repository, pr).headRefOid === initial.headRefOid, 'PR head changed during collection; collection incomplete');
  return { ...initial, repository, complete: true, reviewThreads, reviews, checks, issueComments };
}

export function resolveThreads(client, rawSpec) {
  const spec = validateSpec(rawSpec);
  requireThat(getPR(client, spec.repository, spec.pr).headRefOid?.toLowerCase() === spec.headSha.toLowerCase(), 'Expected PR head does not match');
  const members = new Set(threads(client, spec.repository, spec.pr).map(t => t.id));
  const selected = spec.approvedThreadIds.map(id => spec.items.find(i => i.threadId === id));
  function read(item) {
    const state = threadState(client, item.threadId); assertBinding(state, spec);
    const allComments = comments(client, item.threadId);
    return { state, allComments, version: feedbackVersion(state, allComments) };
  }
  // Preflight every selected item before any write. A head alone does not bind feedback.
  const prepared = selected.map(item => {
    requireThat(members.has(item.threadId), 'Approved thread is not a member of expected PR');
    const token = createHash('sha256').update(JSON.stringify([spec.repository.toLowerCase(), spec.pr, spec.headSha.toLowerCase(), item])).digest('hex');
    const marker = `<!-- codex-thread-action:${token} -->`;
    const body = `<!-- codex-thread-disposition:resolved -->\n${marker}\n<!-- codex-thread-result:${item.disposition === 'fixed' ? `fixed-head:${spec.headSha.toLowerCase()}` : 'no-change'} -->\n${item.body}\n\nEvidence: ${item.evidence}`;
    const { state, allComments, version } = read(item);
    const prior = allComments.filter(c => c.body.includes(marker));
    requireThat(prior.length <= 1 && prior.every(c => c.body === body), 'Existing disposition marker is ambiguous or has different content; inspect manually');
    if (prior.length) {
      const original = allComments.filter(c => c.id !== prior[0].id);
      requireThat(state.isResolved && feedbackVersion({ ...state, isResolved: false }, original) === item.feedbackVersion,
        'Stale or ambiguous retry: feedback changed, or thread is unresolved/reopened; inspect and approve a fresh schemaVersion 2 spec');
      return { item, body, alreadyResolved: true };
    }
    requireThat(!state.isResolved && version === item.feedbackVersion, 'Stale feedback approval: inspect and approve a fresh schemaVersion 2 spec');
    return { item, body, alreadyResolved: false };
  });
  const completed = [];
  for (const { item, body, alreadyResolved } of prepared) {
    try {
      // A completed identical action is a read-only acknowledgement, never a new resolution.
      if (alreadyResolved) { completed.push({ threadId: item.threadId, state: 'already-resolved' }); continue; }
      const before = read(item);
      requireThat(!before.state.isResolved && before.version === item.feedbackVersion, 'Feedback/state changed before reply; fresh inspection and approval required');
      const reply = client.graphql('mutation Reply($threadId:ID!, $body:String!) { addPullRequestReviewThreadReply(input:{pullRequestReviewThreadId:$threadId,body:$body}) { comment { id } } }', { threadId: item.threadId, body });
      const replyId = reply.addPullRequestReviewThreadReply?.comment?.id;
      requireThat(nonempty(replyId), 'Reply result unconfirmed; inspect server state and approve a fresh spec before any further write');
      const after = read(item);
      const posted = after.allComments.filter(c => c.id === replyId);
      requireThat(posted.length === 1 && posted[0].body === body, 'Posted reply body/identity is unconfirmed');
      requireThat(feedbackVersion({ ...after.state, isResolved: false }, after.allComments.filter(c => c.id !== replyId)) === item.feedbackVersion,
        'Feedback changed after reply; leave thread untouched and obtain fresh approval');
      if (!after.state.isResolved) {
        const result = client.graphql('mutation Resolve($threadId:ID!) { resolveReviewThread(input:{threadId:$threadId}) { thread { id isResolved } } }', { threadId: item.threadId }).resolveReviewThread?.thread;
        requireThat(result?.id === item.threadId && result.isResolved === true, 'Resolution result unconfirmed');
      }
      completed.push({ threadId: item.threadId, state: 'resolved', replyId });
    } catch (error) {
      error.message = `Partial result: ${JSON.stringify(completed)}; stopped at ${item.threadId}. ${error.message}. Inspect current feedback before retry: unresolved replies require a fresh approved v2 spec and a deliberate new disposition reply; identical completed retries are read-only.`;
      throw error;
    }
  }
  return { completed, untouched: spec.items.filter(i => !spec.approvedThreadIds.includes(i.threadId)).map(i => i.threadId) };
}

export function parseArguments(argv) {
  const [command, ...args] = argv;
  if (command === 'inspect') {
    requireThat(args.length >= 2 && repoPattern.test(args[0]) && args.slice(1).every(n => /^[1-9][0-9]*$/.test(n) && Number.isSafeInteger(Number(n))), 'Usage: inspect owner/repo pr...');
    return { command, repository: args[0], prs: args.slice(1).map(Number) };
  }
  if (command === 'resolve-threads') {
    requireThat(args.length === 2 && args[0] === '--spec' && nonempty(args[1]) && !args[1].startsWith('--'), 'Usage: resolve-threads --spec file.json (repository, PR and SHA belong in schemaVersion 2 spec; legacy/unknown arguments rejected)');
    return { command, file: args[1] };
  }
  if (command === 'conflict-report') {
    requireThat(args.length >= 1 && args.length <= 2 && args.every(a => nonempty(a) && !a.startsWith('-')), 'Usage: conflict-report worktree [base-ref]');
    return { command, worktree: args[0], base: args[1] || 'origin/main' };
  }
  throw new Error('Commands: inspect, conflict-report, resolve-threads; unknown command or arguments');
}
export function main(argv, client = createClient()) {
  const args = parseArguments(argv);
  if (args.command === 'inspect') return Object.fromEntries(args.prs.map(pr => [`pr_${pr}`, inspect(client, args.repository, pr)]));
  if (args.command === 'resolve-threads') return resolveThreads(client, JSON.parse(fs.readFileSync(path.resolve(args.file), 'utf8')));
  const git = (parameters) => execFileSync('git', ['-C', args.worktree, ...parameters], { encoding: 'utf8' }).trim();
  const head = git(['rev-parse', '--verify', 'HEAD']), base = git(['rev-parse', '--verify', `${args.base}^{commit}`]);
  const mergeBase = git(['merge-base', base, head]);
  try { return { head, base, mergeBase, result: git(['merge-tree', '--write-tree', base, head]), conflict: false }; }
  catch (error) { requireThat(error.status === 1 && error.stdout, 'merge-tree failed without a conflict report'); return { head, base, mergeBase, result: String(error.stdout), conflict: true }; }
}
if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  try { console.log(JSON.stringify(main(process.argv.slice(2)), null, 2)); }
  catch (error) { console.error(error.message); process.exitCode = 1; }
}
