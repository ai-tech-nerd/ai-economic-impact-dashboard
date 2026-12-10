/**
 * Company reference file: the one list of timeline company and
 * jurisdiction IDs with their display names.
 *
 * Source: src/data/company-registry.json. The publish step
 * (automation/publish.py) reads the same file to pick a company ID and
 * adds a line when it publishes a company that is not listed. The deploy
 * check (scripts/validate-company-registry.mjs) fails the build when a
 * timeline entry's company has no line.
 */
import registry from '../data/company-registry.json';

interface RegistryEntry {
  id: string;
  name: string;
  kind: string;
}

const entries: RegistryEntry[] = registry;

/** Display name by company or jurisdiction ID ("nvidia" -> "Nvidia"). */
export const COMPANY_NAMES: Record<string, string> = Object.fromEntries(
  entries.map((entry) => [entry.id, entry.name]),
);

/** IDs that are countries or other jurisdictions, not companies. */
export const JURISDICTION_IDS = new Set(
  entries.filter((entry) => entry.kind === 'jurisdiction').map((entry) => entry.id),
);
