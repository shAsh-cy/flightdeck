import { InvalidDataError, type Check } from "./validate";

export type LoadErrorKind = "fetch" | "invalid";

/** A data file could not be fetched ("fetch") or did not have the expected shape ("invalid"). */
export class LoadError extends Error {
  readonly kind: LoadErrorKind;
  readonly url: string;

  constructor(kind: LoadErrorKind, url: string, message: string) {
    super(message);
    this.name = "LoadError";
    this.kind = kind;
    this.url = url;
  }
}

export function asLoadError(url: string, error: unknown): LoadError {
  if (error instanceof LoadError) return error;
  const message = error instanceof Error ? error.message : String(error);
  return new LoadError("invalid", url, message);
}

function rootName(url: string): string {
  const file = url.split("/").pop() ?? url;
  return file.replace(/\.json$/, "");
}

async function request(url: string, signal: AbortSignal): Promise<Response> {
  try {
    return await fetch(url, { signal });
  } catch (error) {
    if (signal.aborted) throw error;
    throw new LoadError("fetch", url, "the request failed");
  }
}

/** Fetches a relative URL and checks its shape. Rejects with a LoadError. */
export async function fetchJson<T>(url: string, check: Check<T>, signal: AbortSignal): Promise<T> {
  const response = await request(url, signal);
  if (!response.ok) throw new LoadError("fetch", url, `HTTP ${String(response.status)}`);
  let body: unknown;
  try {
    body = await response.json();
  } catch {
    throw new LoadError("invalid", url, "the file is not valid JSON");
  }
  try {
    return check(body, rootName(url));
  } catch (error) {
    if (error instanceof InvalidDataError) throw new LoadError("invalid", url, error.message);
    throw error;
  }
}
