# Running the PoC: Why Per-Stream Memory Caps Still OOM Async Sidecars Under Bursts

This standalone `$0.00` Break-and-Fix Lab extracts Layer 2 (async capture concurrency, process-wide byte budgets, and `>10 MB` S3 URI offloading) directly from the companion flagship harness (`app/netflix_stack_audit.py`). Zero Docker containers, cloud credentials, or API keys are required.

## Prerequisites
- **Python `3.12+`** (uses pure Python standard library: `asyncio`, `random`, `json`, `math`, `argparse`).
- **Optional**: `pytest >= 8.3.0` to run the invariant verification suite (`app/test_netflix_stack_audit.py`), and `matplotlib` if executing the interactive plot cell inside `explore.ipynb`.
- **Compatible Environments**: Runs identically in VS Code, Cursor, Antigravity, PyCharm, GitHub Codespaces, Google Colab (`explore.ipynb`), or plain `pwsh`/`bash`/`zsh`.

## Quickstart (`$0.00` Local Replay)

Run from the parent companion PoC root (`articles/netflix-genai-stack-field-audit/poc` in the monorepo, or the exported repo root):

```bash
# 1. Run the focused Layer 2 40-way concurrent burst stress test & monthly AWS FinOps summary
python app/netflix_stack_audit.py --layer 2

# 2. Verify all Layer 1-3 deterministic invariants (including 47 OOMs vs. 0 OOMs + URI offloads)
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 pytest app/test_netflix_stack_audit.py -v
```

### Expected Live Output (`node_ram_limit_mb = 64.0`)
- `on_host_per_stream` (`32 MB` per-stream cap): `peak=118.7 MB | OOMs=47 | URI= 0 | shed= 7 | ok= 68.5%`
- `off_host_shared_budget` (`85%` byte budget + `>10 MB` URI offload): `peak= 53.7 MB | OOMs= 0 | URI=16 | shed= 9 | ok= 95.5%`
- `lightweight_sdk_otel` (`1 MB` RAM cap, metadata-only `>10 MB`): `peak= 17.0 MB | OOMs= 0 | URI= 0 | shed= 0 | ok= 89.0%`
- Monthly AWS floor at `100K/mo`: Off-Host HA **`$366.43/mo`** vs. SDK->S3 **`$13.28/mo`** vs. Managed SaaS **`$50.00/mo`** (Off-Host HA undercuts SaaS past `~1M/mo`: `$424.25/mo` vs. `$500.00/mo`, reaching `-80%` at `10M/mo`: `$1,002.50/mo` vs. `$5,000.00/mo`).

## Step 3b: Break It On Purpose (`64.0 MB -> 256.0 MB` Dev-Box Illusion)

Reproduce why per-stream memory caps pass single-request and roomy staging tests before exploding on a tight `64 MB` production sidecar:

1. Open `app/netflix_stack_audit.py` and locate `_run_capture_burst()` (line `215`).
2. Temporarily change `node_ram_limit_mb: float = 64.0` to `node_ram_limit_mb: float = 256.0`.
3. Re-run `python app/netflix_stack_audit.py --layer 2` and `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 pytest app/test_netflix_stack_audit.py -v`.
4. Observe:
   - `on_host_per_stream` OOMs drop **`47 -> 0`** while `peak_buffered_mb` stays **`118.7 MB`** and `15` payloads `>10 MB` still silently truncate inline!
   - `test_layer2_shared_byte_budget_prevents_ooms_and_offloads_multimodal` **FAILS** because the concurrency OOM regression disappears behind the larger dev container ceiling.
   - `off_host_shared_budget` rises to `100.0%` completeness (`22` URI offloads, `0` sheds, `81.5 MB` peak).
5. Restore `node_ram_limit_mb: float = 64.0` and re-run `pytest` to confirm `3 passed`.

## Interactive Notebook Replay (`explore.ipynb`)
Open `explore.ipynb` locally in VS Code/Jupyter or via 1-click Google Colab to sweep `node_ram_limit_mb`, `wave_size`, and payload mixes using direct imports from `app/netflix_stack_audit.py`.

## Teardown (Cloud Resources -> `$0`)
Zero cloud resources are provisioned by this lab. After completing the Step 3b perturbation, revert `node_ram_limit_mb` back to `64.0` in `app/netflix_stack_audit.py` so `git diff` is clean and ongoing spend stays **`$0.00`**.

---

## Optional Cloud Benchmarking & FinOps Testing (Terraform)

- **Detailed Step-by-Step Cloud Walkthrough**: [self-study/poc_walkthrough_cloud_iac.md](../self-study/poc_walkthrough_cloud_iac.md)
- **Terraform Stacks**: [`infra/aws/main.tf`](./infra/aws/main.tf)
- **Cloud Performance & FinOps Runner**: [`app/cloud_benchmark_runner.py`](./app/cloud_benchmark_runner.py)
- **Estimated Live Smoke Spend / Cap**: `~$0.15` (hard `--budget-cap-usd 0.50`; `$0.00` offline dry-run & teardown)

```powershell
# 1. Validate Terraform stacks & run $0.00 dry-run (zero cloud credentials needed)
python shared/infra_templates/validate_all_infra.py --slug async-sidecar-byte-budget-vs-per-stream-oom-lab
python articles/async-sidecar-byte-budget-vs-per-stream-oom-lab/poc/app/cloud_benchmark_runner.py --mode dry-run

# 2. Optional live cloud run (requires provider login + explicit approval; destroy right after)
foreach ($p in @("aws")) {
    .\shared\infra_templates\poc-infra.ps1 -Article async-sidecar-byte-budget-vs-per-stream-oom-lab -Provider $p -Action up
}
python articles/async-sidecar-byte-budget-vs-per-stream-oom-lab/poc/app/cloud_benchmark_runner.py --mode live --budget-cap-usd 0.50

# 3. Mandatory $0.00 teardown
foreach ($p in @("aws")) {
    .\shared\infra_templates\poc-infra.ps1 -Article async-sidecar-byte-budget-vs-per-stream-oom-lab -Provider $p -Action destroy -AutoApprove
}
```
