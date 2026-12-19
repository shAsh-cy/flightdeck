// Minimal runtime checks for fetched JSON. They check the keys and types the UI
// renders and return the input unchanged, typed, so nothing is rebuilt or copied.

export class InvalidDataError extends Error {
  readonly path: string;

  constructor(path: string, expected: string) {
    super(`${path}: expected ${expected}`);
    this.name = "InvalidDataError";
    this.path = path;
  }
}

export type Check<T> = (value: unknown, path: string) => T;

export const str: Check<string> = (value, path) => {
  if (typeof value !== "string") throw new InvalidDataError(path, "a string");
  return value;
};

export const num: Check<number> = (value, path) => {
  if (typeof value !== "number" || !Number.isFinite(value)) throw new InvalidDataError(path, "a number");
  return value;
};

export const int: Check<number> = (value, path) => {
  if (!Number.isInteger(value)) throw new InvalidDataError(path, "an integer");
  return value as number;
};

export const bool: Check<boolean> = (value, path) => {
  if (typeof value !== "boolean") throw new InvalidDataError(path, "true or false");
  return value;
};

export function oneOf<T extends string>(values: readonly T[]): Check<T> {
  return (value, path) => {
    if (typeof value === "string" && (values as readonly string[]).includes(value)) return value as T;
    throw new InvalidDataError(path, `one of ${values.join(", ")}`);
  };
}

export function arr<T>(item: Check<T>): Check<T[]> {
  return (value, path) => {
    if (!Array.isArray(value)) throw new InvalidDataError(path, "a list");
    value.forEach((entry, i) => item(entry, `${path}[${String(i)}]`));
    return value as T[];
  };
}

export function nullable<T>(check: Check<T>): Check<T | null> {
  return (value, path) => (value === null ? null : check(value, path));
}

export function optional<T>(check: Check<T>): Check<T | undefined> {
  return (value, path) => (value === undefined ? undefined : check(value, path));
}

type Shape<T> = { [K in keyof T]?: Check<T[K]> };

export function obj<T>(shape: Shape<T>): Check<T> {
  return (value, path) => {
    if (typeof value !== "object" || value === null || Array.isArray(value)) {
      throw new InvalidDataError(path, "an object");
    }
    const record = value as Record<string, unknown>;
    for (const [key, check] of Object.entries<Check<unknown> | undefined>(shape)) {
      check?.(record[key], `${path}.${key}`);
    }
    return value as T;
  };
}
