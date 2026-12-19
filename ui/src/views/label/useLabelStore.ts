import { useState } from "react";
import { LABEL_STORAGE_KEY, mergeEntries, parseStored, type LabelEntry, type LabelMap, type LabelValue } from "../../lib/labels";
import { readItem, writeItem } from "../../lib/storage";

export interface LabelStore {
  labels: LabelMap;
  /** False when localStorage cannot be read or written: labels then live in memory only. */
  persistent: boolean;
  update: (id: string, patch: Partial<LabelValue>) => void;
  importEntries: (entries: readonly LabelEntry[]) => void;
}

function storedText(map: LabelMap): string {
  return JSON.stringify(Object.entries(map).map(([trajectory_id, v]) => ({ trajectory_id, label: v.label, note: v.note })));
}

function load(values: readonly string[]): { labels: LabelMap; persistent: boolean } {
  const read = readItem(LABEL_STORAGE_KEY);
  if (!read.ok) return { labels: {}, persistent: false };
  return { labels: parseStored(read.value, [...values, ""]), persistent: true };
}

export function useLabelStore(values: readonly string[]): LabelStore {
  const [state, setState] = useState(() => load(values));
  const commit = (labels: LabelMap) => {
    const saved = state.persistent && writeItem(LABEL_STORAGE_KEY, storedText(labels));
    setState({ labels, persistent: saved });
  };
  const update = (id: string, patch: Partial<LabelValue>) => {
    const current = state.labels[id] ?? { label: "", note: "" };
    commit({ ...state.labels, [id]: { ...current, ...patch } });
  };
  const importEntries = (entries: readonly LabelEntry[]) => {
    commit(mergeEntries(state.labels, entries));
  };
  return { labels: state.labels, persistent: state.persistent, update, importEntries };
}
