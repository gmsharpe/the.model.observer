#!/usr/bin/env node
/**
 * Real Node.js >= 22 in-memory financial circuit breaker worker modeling
 * `@monetisebg/circuit-breaker` (`withCircuitBreaker`) semantics.
 *
 * Reads a JSON batch of turns on stdin (representing one worker process lifetime
 * between SIGKILL crashes), enforces USD ceiling + sliding-window repeat loop guard
 * in process RAM, and writes JSON execution receipts to stdout.
 * When the harness injects a SIGKILL, it spawns a brand-new Node process—physically
 * wiping this worker's in-memory spend accumulator and loop window.
 */

import fs from "node:fs";

const rawInput = fs.readFileSync(0, "utf8");
const req = JSON.parse(rawInput);

const capUsd = Number(req.cap_usd ?? 0.5);
const maxRepeats = Number(req.max_repeats ?? 3);
const windowSize = Number(req.window_size ?? 6);
const inRate = Number(req.in_rate_per_1m ?? 3.0);
const outRate = Number(req.out_rate_per_1m ?? 15.0);
const readMult = Number(req.cache_read_mult ?? 0.1);
const writeMult = Number(req.cache_write_mult ?? 1.25);

function turnCostUsd(t) {
  return (
    (t.uncached_input * inRate +
      t.cache_read * inRate * readMult +
      t.cache_creation * inRate * writeMult +
      t.output * outRate) /
    1_000_000.0
  );
}

// Process-local RAM state (wiped on SIGKILL restart)
let spentUsd = 0.0;
const recentSigs = [];
let tripped = false;
let tripReason = null;
let turnsExecuted = 0;
let lastTurn = 0;

for (const t of req.turns) {
  if (spentUsd >= capUsd) {
    tripped = true;
    tripReason = "usd_cap_exceeded";
    break;
  }

  const sig = `${t.tool}:${JSON.stringify(t.args)}`;
  recentSigs.push(sig);
  if (recentSigs.length > windowSize) {
    recentSigs.shift();
  }
  const repeats = recentSigs.filter((x) => x === sig).length;

  // Post-call reconciliation (cost recorded after LLM call completes)
  const cost = turnCostUsd(t);
  spentUsd += cost;
  turnsExecuted += 1;
  lastTurn = t.turn;

  if (repeats >= maxRepeats) {
    tripped = true;
    tripReason = "loop_signature_repeat";
    break;
  }
  if (spentUsd >= capUsd) {
    tripped = true;
    tripReason = "usd_cap_exceeded";
    break;
  }
}

process.stdout.write(
  JSON.stringify({
    runtime: `node-${process.version}`,
    spent_usd: Number(spentUsd.toFixed(6)),
    turns_executed: turnsExecuted,
    last_turn: lastTurn,
    tripped,
    trip_reason: tripReason,
  })
);
