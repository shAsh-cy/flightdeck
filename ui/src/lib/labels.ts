import { arr, InvalidDataError, obj, str } from "./validate";

export interface LabelEntry {
  trajectory_id: string;
  label: string;
  note: string;
}

export interface LabelValue {
  label: string;
  note: string;
}

export type LabelMap = Readonly<Record<string, LabelValue>>;

export const LABEL_STORAGE_KEY = "flightdeck.labels.v1";

const checkEntries = arr(obj<LabelEntry>({ trajectory_id: str, label: str, note: str }));

/** Parses an exported or stored label list. Throws InvalidDataError or SyntaxError. */
export function parseEntries(text: string, allowed: readonly string[]): LabelEntry[] {
  const entries = checkEntries(JSON.parse(text) as unknown, "labels");
  entries.forEach((entry, i) => {
    if (!allowed.includes(entry.label)) {
      throw new InvalidDataError(`labels[${String(i)}].label`, `one of ${allowed.join(", ")}`);
    }
  });
  return entries;
}

export function mergeEntries(map: LabelMap, entries: readonly LabelEntry[]): LabelMap {
  const next: Record<string, LabelValue> = { ...map };
  for (const entry of entries) next[entry.trajectory_id] = { label: entry.label, note: entry.note };
  return next;
}

/** Stored labels that cannot be read are ignored rather than blocking the view. */
export function parseStored(text: string | null, allowed: readonly string[]): LabelMap {
  if (text === null) return {};
  try {
    return mergeEntries({}, parseEntries(text, allowed));
  } catch {
    return {};
  }
}

/** The export format: a list of {trajectory_id, label, note}, labelled entries only, sorted by id. */
export function toEntries(map: LabelMap): LabelEntry[] {
  return Object.entries(map)
    .filter(([, value]) => value.label !== "")
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([trajectory_id, value]) => ({ trajectory_id, label: value.label, note: value.note }));
}

export function serialise(map: LabelMap): string {
  return `${JSON.stringify(toEntries(map), null, 2)}\n`;
}
