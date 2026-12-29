# Running the PoC: Zero-Transcript Agent Memory Under ZDR

Reproducible `$0.00` local benchmark and optional ephemeral multi-cloud IaC companion for **You Don't Need Chat History for Multi-Turn AI: Benchmarking Zero-Transcript Agent Memory Under ZDR**.

## Prerequisites & Compatible Environments
- **IDEs / Environments**: Any standard Python environment (VS Code, Cursor, PyCharm, JetBrains Fleet, terminal-only, or 1-click Google Colab via `explore.ipynb`—zero proprietary IDE lock-in).
- **Required Runtime (Local `$0.00` Replay)**: Python `3.11+` (`3.12` tested).
- **Optional CLIs (Multi-Cloud IaC Only)**: Terraform `>= 1.6.0` (offline `validate` requires zero cloud credentials; live `apply`/`destroy` requires `az`, `aws`, or `CLOUDFLARE_API_TOKEN`).
- **Core Libraries (`requirements.txt`)**:
  - `pydantic` — Strict allowlist schema validation (`TurnContinuationSlot`, `ContinuationRecord`, closed-vocabulary enums, 80-char regex caps, 15-min TTL bounds).
  - `numpy` — Deterministic 128-dim L2-normalized embeddings for `dense_vector_summary` cosine retrieval and latency percentiles (`p50`/`p95`).
  - `pandas` — Tabular receipt inspection inside `explore.ipynb`.
  - `matplotlib` & `Pillow` — Optional visual/notebook rendering.
  - `pytest` — Automated test suite verifying ZDR HTTP `400` repro, 15/15 tamper rejection, zero-transcript persistence invariants, and 120-turn benchmark assertions.

## What It Costs to Duplicate
| Track | Cost | What Runs |
| :--- | :--- | :--- |
| **Default Local Replay (`--mode replay`)** | **`$0.00`** | Full ZDR HTTP 400 + cross-region `encrypted_content` repro, 15-case adversarial tamper audit, 120-turn 4-strategy anaphora benchmark, SQLite TTL cleanup, `CostTracker` TCO model, `pytest` suite, and `explore.ipynb`. |
| **Optional Live Model Pre-Flight** | **`$0.00`** | Free `GET /v1/models` availability check via `python app/zdr_repro.py --mode live-preflight` (requires `OPENAI_API_KEY`). |
| **Optional Ephemeral Cloud Infra** | **`~$0.01–$0.05`** | Brief (`< 15 min`) deploy + destroy of Azure Burstable Postgres B1ms (`~$0.02/hr`), AWS DynamoDB On-Demand TTL (`$0.00` idle), or Cloudflare D1 (`$0.00` free/paid base). Always run `terraform destroy` immediately after verification. |

## Quickstart (`$0.00` Local Replay)

Run from inside `poc/`:

```powershell
# 1. Create virtual environment and install dependencies
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# 2. Reproduce Responses API ZDR HTTP 400 & cross-region encrypted_content mismatch
python app/zdr_repro.py

# 3. Run the 15-case adversarial cross-tenant, TTL & prompt-injection tamper audit
python app/continuation_schema.py

# 4. Run the 120-turn 4-strategy anaphora benchmark & CostTracker TCO model
python app/anaphora_benchmark.py

# 5. Run the automated verification suite (Windows: disable plugin autoload for <1s speed)
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"
pytest -v tests/test_zero_transcript_memory.py
```

### Expected Output Receipts (`outputs/`)
- `outputs/zdr_failure_repro.json` — HTTP `400` (`unsupported_parameter`) on `previous_response_id`, `30`-day abuse-log flag without org ZDR, HTTP `400` (`invalid_encrypted_content`) across multi-region endpoints, and HTTP `200` on stateless continuation.
- `outputs/tamper_audit.json` — `15/15` (`100.0%`) blocked adversarial IDOR, forged HMAC, expired TTL, prompt injection, and vector smuggling cases.
- `outputs/anaphora_benchmark.json` — Per-strategy accuracy across 120 turns (`raw_transcript_replay`: `95.83%`, `continuation_schema_ttl15m`: `94.17%` / `98.27%` parity with `0.0%` raw leak, `presidio_redacted_log`: `76.67%`, `dense_vector_summary`: `61.67%` with `92.0%` Vec2Text ceiling).
- `outputs/cost_report.json` — `gpt-4o-mini` vs. `gpt-5-mini` unit economics, 12-turn `O(T^2)` vs. `O(1)` token divergence, and cross-cloud continuation-store TCO (`$205.00/mo` Redis HA vs. `$14.80/mo` Burstable Postgres B1ms vs. `$5.04/mo` Cloudflare DO/D1 vs. `$0.08/mo` AWS DynamoDB TTL at 100k turns/mo).

## Offline Terraform Validation (Zero Cloud Credentials)

```powershell
$env:CHECKPOINT_DISABLE="1"
$env:TF_IN_AUTOMATION="1"

foreach ($provider in @("azure", "aws", "cloudflare")) {
    terraform -chdir="infra/$provider" fmt -check
    terraform -chdir="infra/$provider" init -backend=false
    terraform -chdir="infra/$provider" validate
}
```

## Optional Live Cloud Deploy & Verified `$0` Teardown

Never commit real `terraform.tfvars` files; copy `terraform.tfvars.example` locally or pass `TF_VAR_*` env vars.

```powershell
# Example: AWS DynamoDB On-Demand TTL ($0/mo idle)
terraform -chdir="infra/aws" apply -var="article_slug=zero-transcript-agent-memory-zdr-benchmark"

# Mandatory $0 teardown immediately after verification:
terraform -chdir="infra/aws" destroy -auto-approve -var="article_slug=zero-transcript-agent-memory-zdr-benchmark"
terraform -chdir="infra/azure" destroy -auto-approve -var="article_slug=zero-transcript-agent-memory-zdr-benchmark"
terraform -chdir="infra/cloudflare" destroy -auto-approve -var="article_slug=zero-transcript-agent-memory-zdr-benchmark"
```

---

## Optional Cloud Benchmarking & FinOps Testing (Terraform)

- **Detailed Step-by-Step Cloud Walkthrough**: [self-study/poc_walkthrough_cloud_iac.md](../self-study/poc_walkthrough_cloud_iac.md)
- **Terraform Stacks**: [`infra/aws/main.tf`](./infra/aws/main.tf) · [`infra/azure/main.tf`](./infra/azure/main.tf) · [`infra/cloudflare/main.tf`](./infra/cloudflare/main.tf)
- **Cloud Performance & FinOps Runner**: [`app/cloud_benchmark_runner.py`](./app/cloud_benchmark_runner.py)
- **Estimated Live Smoke Spend / Cap**: `~$0.55` (hard `--budget-cap-usd 1.25`; `$0.00` offline dry-run & teardown)

```powershell
# 1. Validate Terraform stacks & run $0.00 dry-run (zero cloud credentials needed)
python shared/infra_templates/validate_all_infra.py --slug zero-transcript-agent-memory-zdr-benchmark
python articles/zero-transcript-agent-memory-zdr-benchmark/poc/app/cloud_benchmark_runner.py --mode dry-run

# 2. Optional live cloud run (requires provider login + explicit approval; destroy right after)
foreach ($p in @("aws", "azure", "cloudflare")) {
    .\shared\infra_templates\poc-infra.ps1 -Article zero-transcript-agent-memory-zdr-benchmark -Provider $p -Action up
}
python articles/zero-transcript-agent-memory-zdr-benchmark/poc/app/cloud_benchmark_runner.py --mode live --budget-cap-usd 1.25

# 3. Mandatory $0.00 teardown
foreach ($p in @("aws", "azure", "cloudflare")) {
    .\shared\infra_templates\poc-infra.ps1 -Article zero-transcript-agent-memory-zdr-benchmark -Provider $p -Action destroy -AutoApprove
}
```
