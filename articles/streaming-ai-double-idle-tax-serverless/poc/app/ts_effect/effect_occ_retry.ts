/**
 * Effect 4.0 Typed Error Channel & Scoped Aurora DSQL OCC Retry Seam.
 *
 * Isolates SQL commit retries (`40001`/`OC000`) from upstream LLM SSE calls so
 * hot-key contention never replays expensive prompts—while failing fast on hard
 * Aurora DSQL transaction quota breaches (`54000`: >3,000 rows or >10 MiB).
 *
 * Note on Effect 4.0 API shifts (Sept 2026):
 * - Unified `effect` package (7.1 kB minimal runtime, zero runtime dependencies)
 * - PascalCase `Config` helpers (e.g., `Config.String`, not v3 lowercase `Config.string`)
 * - HTTP/SQL/RPC adapters imported from `effect/unstable/*`
 */
import { Config, Data, Duration, Effect, Schedule } from "effect";

export class OccConflict40001 extends Data.TaggedError("OccConflict40001")<{
  readonly key: string;
  readonly attempt: number;
  readonly sqlState: "40001" | "OC000";
}> {}

export class DsqlQuota54000 extends Data.TaggedError("DsqlQuota54000")<{
  readonly rowCount: number;
  readonly maxRows: number;
}> {}

export class RateLimited429 extends Data.TaggedError("RateLimited429")<{
  readonly retryAfterMs: number;
}> {}

export class StreamAborted extends Data.TaggedError("StreamAborted")<{
  readonly reason: string;
}> {}

export const DSQL_SAFE_CHUNK_ROWS = 500;
export const DSQL_HARD_ROW_CAP = 3_000;

/**
 * Bounded exponential backoff with full jitter for commit-time OCC retries.
 * Retries ONLY `OccConflict40001`; fails fast on `DsqlQuota54000` so quota bugs
 * never burn DPUs or upstream LLM tokens.
 */
export const occRetrySchedule = Schedule.exponential(Duration.millis(25)).pipe(
  Schedule.jittered,
  Schedule.compose(Schedule.recurs(5)),
);

/**
 * Commit an agent checkpoint batch to Aurora DSQL in <=500-row chunks under
 * scoped OCC retry isolation—keeping the upstream LLM stream outside the retry loop.
 *
 * @param key Contested checkpoint partition key.
 * @param rows Checkpoint rows to persist (chunked automatically at 500 rows).
 * @param commitChunk Low-level DSQL chunk writer returning a tagged Effect.
 */
export function commitCheckpointScoped(
  key: string,
  rows: ReadonlyArray<Record<string, unknown>>,
  commitChunk: (
    chunk: ReadonlyArray<Record<string, unknown>>,
  ) => Effect.Effect<void, OccConflict40001 | DsqlQuota54000>,
): Effect.Effect<{ chunksCommitted: number }, OccConflict40001 | DsqlQuota54000> {
  return Effect.gen(function* () {
    // Guard against unchunked callers attempting >3,000 rows in one transaction
    const chunks: Array<ReadonlyArray<Record<string, unknown>>> = [];
    for (let i = 0; i < rows.length; i += DSQL_SAFE_CHUNK_ROWS) {
      chunks.push(rows.slice(i, i + DSQL_SAFE_CHUNK_ROWS));
    }

    for (const chunk of chunks) {
      if (chunk.length > DSQL_HARD_ROW_CAP) {
        return yield* Effect.fail(
          new DsqlQuota54000({ rowCount: chunk.length, maxRows: DSQL_HARD_ROW_CAP }),
        );
      }
      // Retry strictly the SQL commit chunk on 40001/OC000 — never replay the LLM turn
      yield* commitChunk(chunk).pipe(
        Effect.retry({
          schedule: occRetrySchedule,
          while: (err) => err._tag === "OccConflict40001",
        }),
      );
    }
    return { chunksCommitted: chunks.length };
  });
}

/**
 * Effect 4.0 PascalCase Config seam (avoids deprecated Effect 3.x `Config.string`).
 */
export const DsqlEndpointConfig = Config.String("AURORA_DSQL_ENDPOINT");
