# Running the PoC: Cell Architecture + Central OTel — Auditing Capital One's Blast-Radius Playbook

This PoC reproduces the blast-radius isolation, gang-scheduling contention, cross-AZ shuffle tax, OpenTelemetry (OTel) two-tier tail-sampling economics, and `5x` error-storm shared-fate collapse behind Capital One Tech's December 7–8, 2026 articles.

## 1. Prerequisites, Compatible IDEs & Core Libraries

- **Compatible IDEs / Dev Environments**: Any standard editor or terminal works (**VS Code**, **Cursor**, **PyCharm**, **GitHub Codespaces**, **Google Colab** via `explore.ipynb`, or plain `pwsh` / `bash` / `zsh`). Zero proprietary IDE lock-in.
- **Required Runtime**: **Python 3.11+** (core simulation modules `app/cell_sim.py`, `app/otel_sim.py`, and `app/run_audit.py` use only the Python standard library).
- **Optional CLIs & Packages**:
  - `pytest>=8.0.0` — runs the 7 mathematical invariant tests in `tests/test_audit.py`.
  - `terraform>=1.6.0` — validates the `$0.00` offline AWS tagging baseline in `infra/aws/main.tf` (no AWS credentials required).
  - `matplotlib`, `pillow`, `nbformat`, `nbclient`, `ipykernel` — optional if exploring locally via `explore.ipynb` (`pip install -r requirements.txt`).

## 2. What It Costs to Duplicate

| Track | Exact Cost | Why |
| :--- | :--- | :--- |
| **Local Deterministic Replay (`app/run_audit.py` + `pytest` + `explore.ipynb`)** | **`$0.00`** | Executes 100% locally in ~16 ms (`seed=42`) using pure Python discrete-event simulation and official 2026 AWS/Grafana/Datadog list pricing tables. Zero paid API keys, zero live cloud calls. |
| **Offline AWS Terraform Tagging Validation (`infra/aws/main.tf`)** | **`$0.00`** | Uses local gitignored state and `terraform init -backend=false` + `terraform validate`. Provisions zero billable AWS resources (`random_id` + cost-allocation tag outputs only). |
| **Optional Live Cloud Deployment** | **Not Required (`$0.00`)** | No live EKS clusters or NAT Gateways are provisioned by this PoC; all multi-cell and OTel collector tiers are priced deterministically from published `us-east-1` list rates. |

## 3. Quickstart (`$0.00` Local Replay)

Run from the `poc/` directory:

```bash
# 1. Run baseline deterministic audit (writes outputs/*.json and prints headline JSON)
python app/run_audit.py

# 2. Break-It-On-Purpose Perturbation A: Inject 5x multi-cell error storm (shared-fate drop proof)
python app/run_audit.py --perturbation error-storm-5x --no-write

# 3. Break-It-On-Purpose Perturbation B: Disable single-AZ zonal slot pinning (cross-AZ shuffle tax proof)
python app/run_audit.py --perturbation unpinned-shuffle --no-write

# 4. Run mathematical invariant test suite (Windows/Linux fast-start flag)
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 pytest -v tests/test_audit.py
```

PowerShell equivalent for step 4:

```powershell
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = "1"
pytest -v tests/test_audit.py
```

## 4. Offline Terraform Validation (`$0.00`, Zero Cloud Credentials)

```bash
CHECKPOINT_DISABLE=1 TF_IN_AUTOMATION=1 terraform -chdir=infra/aws init -backend=false
CHECKPOINT_DISABLE=1 TF_IN_AUTOMATION=1 terraform -chdir=infra/aws validate
```

## 5. Interactive Exploration Notebook (`explore.ipynb`)

Open `explore.ipynb` locally in Jupyter/VS Code or with 1 click in **Google Colab** (see the badge in Cell 1) to import directly from `app/`, sweep custom RPS/cell counts, and toggle the `5x` error-storm and unpinned-shuffle perturbations interactively.

## 6. Teardown (Cloud Resources -> `$0.00`)

No billable AWS resources are created by default. If you ever run a local `terraform apply` on `infra/aws/` (which only creates a local `random_id` state entry), tear it down back to a clean directory with:

```bash
CHECKPOINT_DISABLE=1 TF_IN_AUTOMATION=1 terraform -chdir=infra/aws destroy -auto-approve
```
