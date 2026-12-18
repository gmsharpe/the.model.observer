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

4. **Interactive Replay (Local Jupyter or Google Colab)**:
   Open `explore.ipynb` to inspect published JSON receipts, sweep custom `(remaining_guardrail_usd, cost_per_inflight_call, burst_sizes)` tuples, and run the live SQLite `BEGIN IMMEDIATE` atomic reservation vs. post-response race demonstration.

## Teardown (Cloud Resources -> `$0.00`)

Zero cloud infrastructure or paid APIs are provisioned by this PoC (`cloud_providers: []`). Total replay and teardown cost is **`$0.00`**.
