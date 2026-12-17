const FORBIDDEN_KEYS = new Set(["__proto__", "constructor", "prototype"]);

export function cloneSafeParams(input: unknown): Record<string, unknown> {
  if (typeof input !== "object" || input === null || Array.isArray(input)) {
    throw new Error("params must be a JSON object");
  }
  // BUG 1: Object.assign({}, input) copies __proto__ / constructor keys onto a normal prototype object!
  return Object.assign({}, input as Record<string, unknown>);
}

export function isForbiddenKey(key: string): boolean {
  return FORBIDDEN_KEYS.has(key);
}
