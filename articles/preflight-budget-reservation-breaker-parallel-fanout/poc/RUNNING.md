# Running the PoC: Why Post-Response Rate Limiters Overshoot +722% Under Parallel Fan-Out

> **Single Source of Truth**: This companion deep dive reuses the verified pure-Python harness in the flagship PoC (`app/finops_triad_audit.py` and `app/test_finops_triad_audit.py`) so all shared-pool and concurrency-burst receipts stay strictly synchronized (`$0.00` local replay, zero cloud accounts, zero third-party runtime dependencies).

## Prerequisites

- **Required (`$0.00` replay)**: Python `3.11+` (verified `3.12`) standard library only (`sqlite3`, `random`, `json`).
- **Optional**:
  - `pytest >= 8.0` to verify the deterministic unit invariants (`PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` recommended on Windows).
  - `jupyter` / Google Colab to run the thin-wrapper interactive notebook (`explore.ipynb`).
  - `matplotlib` and `Pillow` to regenerate visuals.

## Quickstart (`$0.00` Local Replay)

1. **Replay Pinterest V1 vs. V2 Shared Pools & In-Flight Concurrency Burst (`1, 5, 10, 20` parallel calls)**:
   ```bash
   python app/finops_triad_audit.py
   ```
   Expected Pillar 1 receipts:
   - V1 personal monthly buckets -> V2 shared 28-day rolling pool: `-95.2%` escalations (`400 -> 19`), `$7,585.68` stranded reservations recovered across 50 engineers.
   - `20` parallel `$1.85` calls hitting a `$4.50` remaining guardrail: **`$37.00`** spent under post-response metering (**`+722.2%` overrun**) vs. **`$3.70`** (`2` calls admitted, **`$0.00` overrun**) under the atomic pre-flight reservation breaker.

2. **Run the Automated Invariant Verification Suite**:
   ```bash
   # Linux / macOS
   pytest app/test_finops_triad_audit.py -v

   # Windows PowerShell
   $env:PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"; pytest app/test_finops_triad_audit.py -v
   ```

3. **Run the Break-It-On-Purpose Concurrency Fan-Out Perturbation (`1 -> 50` parallel calls)**:
   ```bash
   python -c "import sys; sys.path.insert(0, 'app'); from finops_triad_audit import simulate_inflight_burst; [print(r) for r in simulate_inflight_burst(4.50, 1.85, (1, 2, 5, 10, 20, 50))]"
   ```

4. **Run the 50 / 250 / 500-VU SSE Concurrent-Stream Admission Control + AIMD / SCRAM `503 Retry-After` & Calibrated Nano-Tier Benchmark**:
   ```bash
   # Emit outputs/sse_aimd_scram_receipt.json ($0.00 pure-Python + SQLite BEGIN IMMEDIATE)
   python app/sse_aimd_scram_admission.py

   # Verify all 6 SSE admission, AIMD backoff, lease TTL & calibration invariants
   # Linux / macOS
   pytest app/test_sse_aimd_scram_admission.py -v

   # Windows PowerShell
   $env:PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"; pytest app/test_sse_aimd_scram_admission.py -v
   ```
   Expected 500-VU receipts (`4` FastAPI replicas, `100` total `asyncpg` pool slots, `2,048 MB` pod RSS ceiling, `$36.00` burst cap, `p95 TTFT <= 1,200 ms` SLO):
   - **Unbounded Post-Response Limiter**: `380` `asyncpg` pool timeouts, `p95 TTFT = 10,473.0 ms`, `3,920.0 MB` peak pod RSS (OOM cascade risk), `$170.40` spent (`+373.3%` overrun), `0.70 streams/$`.
   - **Static Redis Lua Budget + Slot Cap**: `19` streams admitted (`481` shed), `0` DB timeouts, `p95 TTFT = 846.2 ms`, `560.0 MB` RSS, `$26.98` spent (`$0.00` overrun), `0.70 streams/$`.
   - **Adaptive AIMD/SCRAM `503 Retry-After` + Calibrated Nano Routing**: **`60` streams admitted** (`3.16x` static `19`), `440` shed via fast `<2 ms` (`0.009 ms` local SQLite p95) `HTTP 503 Retry-After: 1-2s`, **`0` DB timeouts**, **`p95 TTFT = 1,094.0 ms`** (`<= 1,200 ms` SLO), `840.0 MB` peak pod RSS, `$23.28` reconciled spend (`$8.04` refunded, `$0.00` overrun), **`2.58 streams/$`** (`3.69x` vs static).

5. **Interactive Replay (Local Jupyter or Google Colab)**:
   Open `explore.ipynb` to inspect published JSON receipts, sweep custom `(remaining_guardrail_usd, cost_per_inflight_call, burst_sizes)` tuples, and run the live SQLite `BEGIN IMMEDIATE` atomic reservation vs. post-response race demonstration.

## Teardown (Cloud Resources -> `$0.00`)

Zero cloud infrastructure or paid APIs are provisioned by this PoC (`cloud_providers: []`). Total replay and teardown cost is **`$0.00`**.

---

## Optional Cloud Benchmarking & FinOps Testing (Terraform)

- **Detailed Step-by-Step Cloud Walkthrough**: [self-study/poc_walkthrough_cloud_iac.md](../self-study/poc_walkthrough_cloud_iac.md)
- **Terraform Stacks**: [`infra/aws/main.tf`](./infra/aws/main.tf)
- **Cloud Performance & FinOps Runner**: [`app/cloud_benchmark_runner.py`](./app/cloud_benchmark_runner.py)
- **Estimated Live Smoke Spend / Cap**: `~$0.35` (hard `--budget-cap-usd 0.75`; `$0.00` offline dry-run & teardown)

```powershell
# 1. Validate Terraform stacks & run $0.00 dry-run (zero cloud credentials needed)
python shared/infra_templates/validate_all_infra.py --slug preflight-budget-reservation-breaker-parallel-fanout
python articles/preflight-budget-reservation-breaker-parallel-fanout/poc/app/cloud_benchmark_runner.py --mode dry-run

# 2. Optional live cloud run (requires provider login + explicit approval; destroy right after)
foreach ($p in @("aws")) {
    .\shared\infra_templates\poc-infra.ps1 -Article preflight-budget-reservation-breaker-parallel-fanout -Provider $p -Action up
}
python articles/preflight-budget-reservation-breaker-parallel-fanout/poc/app/cloud_benchmark_runner.py --mode live --budget-cap-usd 0.75

# 3. Mandatory $0.00 teardown
foreach ($p in @("aws")) {
    .\shared\infra_templates\poc-infra.ps1 -Article preflight-budget-reservation-breaker-parallel-fanout -Provider $p -Action destroy -AutoApprove
}
```
