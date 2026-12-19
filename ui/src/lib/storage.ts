// Every access to localStorage can throw (disabled storage, private mode, quota).
// Callers get a result instead of an exception and fall back to memory.

export type ReadResult = { ok: true; value: string | null } | { ok: false };

export function readItem(key: string): ReadResult {
  try {
    return { ok: true, value: window.localStorage.getItem(key) };
  } catch {
    return { ok: false };
  }
}

export function writeItem(key: string, value: string): boolean {
  try {
    window.localStorage.setItem(key, value);
    return true;
  } catch {
    return false;
  }
}
