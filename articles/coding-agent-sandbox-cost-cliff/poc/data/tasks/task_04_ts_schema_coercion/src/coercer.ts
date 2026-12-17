import type { FieldSpec } from "./types.ts";

export function coerceField(name: string, raw: unknown, spec: FieldSpec): unknown {
  if (spec.type === "boolean") {
    // BUG 2: Boolean("false") and Boolean("0") evaluate to `true` in JavaScript!
    if (typeof raw === "boolean") return raw;
    if (typeof raw === "string") return Boolean(raw);
    throw new Error(`Field '${name}' must be a boolean`);
  }

  if (spec.type === "integer") {
    // BUG 3: Number("") === 0 and Number(true) === 1, and NaN comparisons (`NaN < min`) evaluate to false!
    const num = typeof raw === "number" ? raw : Number(raw);
    if (spec.min !== undefined && num < spec.min) {
      throw new Error(`Field '${name}' below min ${spec.min}`);
    }
    if (spec.max !== undefined && num > spec.max) {
      throw new Error(`Field '${name}' above max ${spec.max}`);
    }
    return num;
  }

  if (spec.type === "string") {
    if (typeof raw !== "string") {
      throw new Error(`Field '${name}' must be a string`);
    }
    return raw.trim();
  }

  throw new Error(`Unknown field type for '${name}'`);
}
