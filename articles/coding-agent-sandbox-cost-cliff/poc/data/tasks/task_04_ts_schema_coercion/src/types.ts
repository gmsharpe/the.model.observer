export type FieldType = "string" | "integer" | "boolean";

export interface FieldSpec {
  type: FieldType;
  required?: boolean;
  min?: number;
  max?: number;
}

export type SchemaShape = Record<string, FieldSpec>;

export interface JsonRpcRequest {
  jsonrpc: string;
  id: string | number;
  method: string;
  params?: Record<string, unknown>;
}

export interface ValidationOutcome {
  ok: boolean;
  sanitizedParams?: Record<string, unknown>;
  errorCode?: number;
  errorMessage?: string;
}
