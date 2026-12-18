#!/usr/bin/env node
// Weekly handbook drift check + "still needs the laptop" line (JOSA-640 items 5 and 6).
// Read-only: compares docs/AGENT-HANDBOOK.md section 2 with a Paperclip agent list (JSON array,
// the output of paperclipListAgents / GET /api/companies/<id>/agents) and prints a report.
// Usage: node scripts/handbook-drift.mjs --agents agents.json [--handbook docs/AGENT-HANDBOOK.md] [--laptop]
// Exit 0 = no drift, 1 = drift (open one issue from the printed report), 2 = bad input.
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";

export function handbookAgents(md) {
  const sec = md.split(/^## 2\./m)[1]?.split(/^## 3\./m)[0] ?? "";
  const rows = [];
  for (const line of sec.split("\n")) {
    if (!line.startsWith("|")) continue;
    const slug = line.match(/\(`([a-z0-9-]+)`/i);
    if (slug) rows.push({ slug: slug[1].toLowerCase(), paused: /paused/i.test(line), pcDoor: /PC door/i.test(line),
      pcWorker: /PC worker/i.test(line.split("|")[4] ?? "") });
  }
  // The "Antigravity, Grok Bot | Paused" row has no slugs; treat these names as paused.
  if (/^\|\s*Antigravity, Grok Bot\s*\|\s*Paused/im.test(sec)) {
    for (const slug of ["antigravity", "grokbot"]) rows.push({ slug, paused: true, pcDoor: false });
  }
  return rows;
}

export function drift(md, agents) {
  const doc = handbookAgents(md);
  const live = new Map(agents.map((a) => [String(a.urlKey ?? a.name).toLowerCase(), a]));
  const out = [];
  for (const d of doc) {
    const a = live.get(d.slug);
    if (!a) out.push(`In handbook, not live: ${d.slug}`);
    else if (d.paused !== (a.status === "paused")) out.push(`Pause state differs for ${d.slug}: handbook ${d.paused ? "paused" : "active"}, live ${a.status}`);
  }
  const docSlugs = new Set(doc.map((d) => d.slug));
  for (const k of live.keys()) if (!docSlugs.has(k)) out.push(`Live, not in handbook: ${k}`);
  for (const a of live.values()) if (a.status === "error") out.push(`Live agent in error: ${a.urlKey ?? a.name}`);
  return out;
}

// Agents whose runs go through the PC worker stop when the PC sleeps. So do agents that work
// through a PC door instead (Dot): their handbook row names it, and docs/REBUILD-PC.md lists the
// PC door among what stops when the PC is off.
export function laptopLine(agents, md = "") {
  const door = new Set(handbookAgents(md).filter((d) => d.pcDoor).map((d) => d.slug));
  const need = agents.filter((a) => a.status !== "paused").flatMap((a) => {
    const k = a.urlKey ?? a.name;
    if (a.adapterConfig?.pcConfig) return [k];
    return door.has(String(k).toLowerCase()) ? [`${k} (PC door)`] : [];
  }).sort();
  return `Still needs the laptop (stops when the PC sleeps): ${need.length ? need.join(", ") : "none"}.`;
}

// Accept only the projected fields. Never store adapter configuration, task arguments or error text.
export function weekly(md, { agents, projects, jobs }) {
  if (![agents, projects, jobs].every(Array.isArray) || !agents.length || !jobs.length ||
      !agents.every(a => /^[a-z0-9-]+$/.test(a.urlKey ?? "") && /^[a-z_]+$/.test(a.status ?? "") &&
        typeof a.pcWorker === "boolean") || !jobs.every(j => /^[a-z0-9 _-]{1,80}$/i.test(j)))
    throw Error("Incomplete weekly inventory");
  const rows = handbookAgents(md);
  const homes = md.split(/^## 1\./m)[1]?.split(/^## 2\./m)[0];
  if (!homes || !rows.length) throw Error("Missing handbook sections");
  const roster = agents.map(a => ({ urlKey: a.urlKey, status: a.status, adapterConfig: a.pcWorker ? { pcConfig: {} } : {} }));
  const findings = drift(md, roster);
  for (const project of ["Deferred", "Lessons"]) {
    const documented = homes.split("\n").some(line => line.startsWith("|") &&
      /Paperclip/.test(line.split("|")[2]) && line.split("|")[2].includes(project));
    if (!documented || !projects.includes(project)) findings.push("Check Paperclip project mapping: " + project);
  }
  for (const row of rows) {
    const live = agents.find(a => a.urlKey === row.slug);
    if (live && !row.paused && (row.pcWorker || row.pcDoor) && row.pcWorker !== live.pcWorker)
      findings.push("PC worker route differs for " + row.slug);
  }
  const line = laptopLine(roster, md) + " PC jobs: " + [...new Set(jobs)].sort().join(", ") + ".";
  return { findings, line };
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const arg = (n, d) => { const i = process.argv.indexOf(n); return i > 0 ? process.argv[i + 1] : d; };
  try {
    const md = readFileSync(arg("--handbook", "docs/AGENT-HANDBOOK.md"), "utf8");
    if (process.argv.includes("--weekly")) {
      const report = weekly(md, JSON.parse(readFileSync(0, "utf8")));
      console.log(JSON.stringify(report));
      process.exit(report.findings.length ? 1 : 0);
    }
    const agents = JSON.parse(readFileSync(arg("--agents"), "utf8"));
    if (process.argv.includes("--laptop")) { console.log(laptopLine(agents, md)); process.exit(0); }
    const d = drift(md, agents);
    console.log(d.length ? `Handbook drift (${d.length}):\n- ${d.join("\n- ")}` : "No handbook drift.");
    process.exit(d.length ? 1 : 0);
  } catch { console.error("handbook-drift: invalid inventory or handbook"); process.exit(2); }
}
