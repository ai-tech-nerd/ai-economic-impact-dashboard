/**
 * Fails the build if the company reference file is malformed or if a
 * timeline entry's company has no line in it. Run in deploy before the
 * Vite build, and in the publish workflow after the build step.
 *
 * Usage: node scripts/validate-company-registry.mjs [registry.json]
 * (the optional path is for testing the check against a broken copy).
 */
import { readFileSync } from "node:fs";
import { resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const registryPath = process.argv[2]
  ? resolve(process.argv[2])
  : resolve(ROOT, "src", "data", "company-registry.json");
const KINDS = new Set(["company", "jurisdiction"]);

const registry = JSON.parse(readFileSync(registryPath, "utf8"));
const milestones = JSON.parse(
  readFileSync(resolve(ROOT, "public", "data", "verified", "ai-milestones.json"), "utf8"),
);

const bad = [];
if (!Array.isArray(registry)) bad.push("the file is not a JSON array");
const seen = new Set();
for (const entry of Array.isArray(registry) ? registry : []) {
  const label = JSON.stringify(entry);
  if (typeof entry.id !== "string" || !/^[a-z0-9]+(-[a-z0-9]+)*$/.test(entry.id)) {
    bad.push(`bad id: ${label}`);
    continue;
  }
  if (seen.has(entry.id)) bad.push(`duplicate id: ${entry.id}`);
  seen.add(entry.id);
  if (typeof entry.name !== "string" || !entry.name.trim()) bad.push(`missing name: ${label}`);
  if (!KINDS.has(entry.kind)) bad.push(`kind must be company or jurisdiction: ${label}`);
  if (!Array.isArray(entry.aliases)) bad.push(`aliases must be a list: ${label}`);
}
const unlisted = [...new Set(milestones.map((m) => m.company))].filter((id) => !seen.has(id));
for (const id of unlisted.sort()) {
  bad.push(`timeline company "${id}" has no line in src/data/company-registry.json`);
}

if (bad.length) {
  console.error(`Company reference file problems:\n  ${bad.join("\n  ")}`);
  process.exit(1);
}
console.log(`Company reference file OK (${seen.size} entries)`);
