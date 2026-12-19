import { useEffect, useState } from "react";
import { asLoadError, fetchJson, type LoadError } from "./load";
import type { Check } from "./validate";

export type Resource<T> =
  | { status: "loading" }
  | { status: "ready"; data: T }
  | { status: "error"; error: LoadError };

interface Settled<T> {
  key: string;
  result: Resource<T>;
}

const LOADING = { status: "loading" } as const;

/**
 * Loads one data file. The result is tagged with the URL and attempt it belongs to,
 * so a new URL reads as loading without resetting state inside the effect.
 */
export function useResource<T>(url: string, check: Check<T>): [Resource<T>, () => void] {
  const [attempt, setAttempt] = useState(0);
  const [settled, setSettled] = useState<Settled<T> | null>(null);
  const key = `${url}#${String(attempt)}`;
  useEffect(() => {
    const controller = new AbortController();
    const settle = (result: Resource<T>) => {
      if (!controller.signal.aborted) setSettled({ key, result });
    };
    fetchJson(url, check, controller.signal).then(
      (data) => {
        settle({ status: "ready", data });
      },
      (error: unknown) => {
        settle({ status: "error", error: asLoadError(url, error) });
      },
    );
    return () => {
      controller.abort();
    };
  }, [key, url, check]);
  const retry = () => {
    setAttempt((n) => n + 1);
  };
  return [settled?.key === key ? settled.result : LOADING, retry];
}
