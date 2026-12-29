# Running the PoC: The 2 ms Network Myth: Why Queueing Skew Beats Wire Latency in Remote Serving

## Prerequisites
- **Python**: `3.11+` (verified on Python `3.12`), standard library only for the deterministic replay (`$0.00`, zero API keys or cloud credentials).
- **Optional**: `pytest` (to run the Layer 3 invariant test suite) and `matplotlib` / `jupyter` (if running `explore.ipynb` locally instead of Google Colab).
- **Single Source of Truth**: This companion deep dive reuses the verified Layer 3 serving crossover logic (`simulate_inference_topology_crossover`) from the flagship `netflix-genai-stack-field-audit` PoC (`app/netflix_stack_audit.py`) so core formulas are never duplicated.

## Quickstart (`$0.00` Local Replay)

Run the Layer 3 CPU RPS sweep (`5 -> 10,000` RPS) and GPU workflow pod bin-packing crossover (`2 -> 64` pods) directly from the companion PoC root:

```bash
# 1. Inspect the deterministic Layer 3 benchmark & AWS crossover receipts ($0.00)
python -c "import json, sys; sys.path.insert(0, 'app'); from netflix_stack_audit import simulate_inference_topology_crossover; print(json.dumps(simulate_inference_topology_crossover(), indent=2))"

# 2. Verify the Layer 3 remote CPU tax vs. GPU vLLM pooling invariants with pytest
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 pytest app/test_netflix_stack_audit.py -k layer3 -v

# 3. (Optional) Run the full 3-layer flagship harness to refresh outputs/audit_results.json
python app/netflix_stack_audit.py
```

Or launch **`poc/explore.ipynb`** in Google Colab (1-click, `$0.00`) to sweep your own CPU RPS curve, AWS vCPU/GPU hourly rates, and GPU packing density interactively.

## Teardown (Cloud Resources -> `$0`)
- No live cloud resources are provisioned by this companion PoC (`$0.00` local deterministic replay). No cloud teardown is required.

---

## Optional Cloud Benchmarking & FinOps Testing (Terraform)

- **Detailed Step-by-Step Cloud Walkthrough**: [self-study/poc_walkthrough_cloud_iac.md](../self-study/poc_walkthrough_cloud_iac.md)
- **Terraform Stacks**: [`infra/aws/main.tf`](./infra/aws/main.tf)
- **Cloud Performance & FinOps Runner**: [`app/cloud_benchmark_runner.py`](./app/cloud_benchmark_runner.py)
- **Estimated Live Smoke Spend / Cap**: `~$0.45` (hard `--budget-cap-usd 1.50`; `$0.00` offline dry-run & teardown)

```powershell
# 1. Validate Terraform stacks & run $0.00 dry-run (zero cloud credentials needed)
python shared/infra_templates/validate_all_infra.py --slug 2ms-network-myth-queueing-skew-remote-serving
python articles/2ms-network-myth-queueing-skew-remote-serving/poc/app/cloud_benchmark_runner.py --mode dry-run

# 2. Optional live cloud run (requires provider login + explicit approval; destroy right after)
foreach ($p in @("aws")) {
    .\shared\infra_templates\poc-infra.ps1 -Article 2ms-network-myth-queueing-skew-remote-serving -Provider $p -Action up
}
python articles/2ms-network-myth-queueing-skew-remote-serving/poc/app/cloud_benchmark_runner.py --mode live --budget-cap-usd 1.50

# 3. Mandatory $0.00 teardown
foreach ($p in @("aws")) {
    .\shared\infra_templates\poc-infra.ps1 -Article 2ms-network-myth-queueing-skew-remote-serving -Provider $p -Action destroy -AutoApprove
}
```
