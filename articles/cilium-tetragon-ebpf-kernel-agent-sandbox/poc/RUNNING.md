# Running the PoC: Kernel-Enforced Autonomous AI Coding-Agent Sandbox (Cilium Tetragon v1.8 + Hubble + OBI v1.0)

## Prerequisites & Compatible Environments

- **Compatible Dev Environments**: Any terminal or editor on Windows, macOS, or Linux (VS Code, Cursor, JetBrains, Neovim, or plain shell — zero IDE lock-in).
- **Required for `$0.00` Local Replay**:
  - `Python 3.11+` (verified on Python `3.12.3` / `3.12.6`)
  - Packages in `requirements.txt` (`PyYAML`, `pytest`, `matplotlib`, `numpy`, `Pillow`)
- **Optional (Live Linux 6.1+ Kind / Cloud Smoke Track)**:
  - `Terraform >= 1.6.0` (verified on `1.9.3`) for offline IaC schema checks (`$0.00`) or optional 1-hour ephemeral AWS EKS AL2023 deployment
  - `Kind`, `kubectl`, `helm`, and a Linux 6.1+ kernel with `CONFIG_DEBUG_INFO_BTF=y` and `bpf` enabled in `/sys/kernel/security/lsm` (note: default Windows/WSL2 kernels compile `CONFIG_BPF_LSM=y` but omit `bpf` from `CONFIG_LSM`, so `k8s/install_stack.sh` automatically probes LSM readiness and falls back safely).

## Core Libraries & What Each Does

| Component / Library | Role in This PoC |
| :--- | :--- |
| `PyYAML` | Parses real Kubernetes manifests (`k8s/tetragon/*.yaml`, `k8s/cilium/*.yaml`, `k8s/obi/*.yaml`) in `app/validate_policies.py` to catch AI-generated policy bugs before `kubectl apply`. |
| `http.server` + `urllib` (stdlib) | Runs the `$0.00` loopback HTTP exfiltration sink (`127.0.0.1:<ephemeral_port>`) in `app/canary_suite.py` to measure real sub-2 ms secret exfiltration vs. async Falco TOCTOU race windows. |
| `numpy` | Computes p50/p95/p99 TOCTOU race latency percentiles, TLS `uprobe` CPU scaling curves, untraced-process noisy-neighbor deltas, and per-pod sidecar RAM crossovers (`app/run_benchmark.py`). |
| `pytest` | Verifies static linter catches (`T001`–`T005`), 5-vector canary zero-byte blocking, OBI nested-subshell correlation, and FinOps TCO invariants (`tests/test_sandbox_poc.py`). |
| `Cilium v1.20` + `Tetragon v1.8.0` + `OBI v1.0.0` (`k8s/`) | Production Kubernetes manifests for `TracingPolicyNamespaced` (BPF LSM `file_open` `-EPERM`, stateful `matchStates` `/tmp` dropper kill, `sys_unshare` block), `CiliumNetworkPolicy` IMDS deny, `agentgateway` CEL MCP guardrail (`k8s/agentgateway/mcp_cel_policy.yaml`), and OBI Config v2 (`gen_ai.*` / `execute_tool`). |
| `mcp_vs_ebpf_containment.py` (`app/`) | Runs the `$0.00` 6-vector L7 MCP (`CVE-2025-69196` token replay, `MCPTox` line-jumping, `250 KB` response flood) vs. OS/kernel escape containment shootout across 4 postures (Baseline, L7 Proxy Only, eBPF LSM Only, Defense-in-Depth) with live loopback p50/p95 overhead and EKS / ACA / Cloudflare Workers TCO. |
| `Terraform (aws ~> 5.0)` (`infra/aws/`) | Ephemeral zero-NAT Amazon EKS stack contrasting managed Amazon Linux 2023 worker nodes (BTF + BPF LSM) against an AWS Fargate contrast profile (hard eBPF DaemonSet wall). |

## Exact Duplication Cost

| Track | Exact Cost | What You Get & Why |
| :--- | :--- | :--- |
| **Local Replay (Default)** | **`$0.00`** | Zero LLM API calls, zero cloud accounts. Runs the static CRD/OBI linter, real loopback 5-vector adversarial canary + benign regression suite, 50-trial TOCTOU/uprobe/noisy-neighbor benchmark, OBI trace correlator, FinOps modeler, `pytest` suite, and offline Terraform validation. |
| **Optional 1-Hour AWS EKS AL2023 Smoke Run** | **`~$0.16`** (`<$0.25`) | EKS control plane (`$0.10/hr`) + 1× `t3.medium` AL2023 node (`$0.0416/hr`) + minimal gp3 EBS (`~$0.02`) with **`0` NAT Gateways** (avoiding the hidden `$32.85/mo` idle VPC tax). |

## Quickstart (`$0.00` Local Replay)

Install Python dependencies:

```powershell
pip install -r articles/cilium-tetragon-ebpf-kernel-agent-sandbox/poc/requirements.txt
```

Run the full `$0.00` benchmark suite, FinOps unit-economics modeler, and `pytest` verification (setting `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` on Windows to avoid global plugin startup stalls):

```powershell
python articles/cilium-tetragon-ebpf-kernel-agent-sandbox/poc/app/run_benchmark.py
python articles/cilium-tetragon-ebpf-kernel-agent-sandbox/poc/app/mcp_vs_ebpf_containment.py
python articles/cilium-tetragon-ebpf-kernel-agent-sandbox/poc/app/model_unit_economics.py
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"; pytest -v articles/cilium-tetragon-ebpf-kernel-agent-sandbox/poc/tests
```

Expected receipts written to `poc/outputs/`:
- `policy_lint_report.json` (`0` production manifest errors across 9 YAML files, `5` AI anti-pattern bugs caught)
- `canary_results.json` (`5/5` adversarial vectors blocked with `0 B` leaked and `0.0%` benign false positives under Tetragon v1.8 LSM + Cilium)
- `toctou_overhead.json` (`N = 50` real loopback exfil timings, TLS uprobe tax, ACM eBPF '24 noisy-neighbor curve, `>= 2 pods/node` RAM crossover, and local kernel LSM probe)
- `obi_correlation_trace.json` (`3/3` nested subshell kills joined to OBI v1.0 `execute_tool` spans)
- `mcp_vs_ebpf_containment.json` (`0/6` baseline, `3/6` L7 proxy only, `3/6` eBPF LSM only, `6/6` Defense-in-Depth with `+0.946 ms` p50 / `+1.368 ms` p95 overhead, `255,988 B -> 714 B` live flood truncation, and EKS / ACA / Cloudflare Workers monthly TCO)
- `cost_report.json` & `arch_cost_comparison.json` (`$0.00` local PoC telemetry + 50-pod cluster & 1k/100k/1M turn TCO across 4 architectures)
- `pytest -v tests` (`8 passed` across `test_sandbox_poc.py` and `test_mcp_vs_ebpf_containment.py`)

## Optional: Offline Terraform Validation (`$0.00`, Zero Cloud Credentials)

```powershell
$env:CHECKPOINT_DISABLE="1"; $env:TF_IN_AUTOMATION="1"
.\shared\infra_templates\poc-infra.ps1 -Article cilium-tetragon-ebpf-kernel-agent-sandbox -Provider aws -Action validate-offline
```

## Optional: Live Linux 6.1+ Kind Deployment (`$0.00` on Linux Host)

```bash
kind create cluster --config articles/cilium-tetragon-ebpf-kernel-agent-sandbox/poc/k8s/kind-cluster.yaml
bash articles/cilium-tetragon-ebpf-kernel-agent-sandbox/poc/k8s/install_stack.sh
```

## Teardown (Optional AWS EKS Resources -> `$0.00`)

If you ever run an optional live AWS EKS smoke test (`-Action up`), immediately tear down every resource back to `$0.00` ongoing spend:

```powershell
$env:CHECKPOINT_DISABLE="1"; $env:TF_IN_AUTOMATION="1"
.\shared\infra_templates\poc-infra.ps1 -Article cilium-tetragon-ebpf-kernel-agent-sandbox -Provider aws -Action destroy
```

Verify zero orphaned AWS resources remain by mandatory ephemeral tag:

```powershell
aws resourcegroupstaggingapi get-resources --tag-filters Key=article,Values=cilium-tetragon-ebpf-kernel-agent-sandbox
```

---

## Optional Cloud Benchmarking & FinOps Testing (Terraform)

- **Detailed Step-by-Step Cloud Walkthrough**: [self-study/poc_walkthrough_cloud_iac.md](../self-study/poc_walkthrough_cloud_iac.md)
- **Terraform Stacks**: [`infra/aws/main.tf`](./infra/aws/main.tf)
- **Cloud Performance & FinOps Runner**: [`app/cloud_benchmark_runner.py`](./app/cloud_benchmark_runner.py)
- **Estimated Live Smoke Spend / Cap**: `~$1.80` (hard `--budget-cap-usd 3.50`; `$0.00` offline dry-run & teardown)

```powershell
# 1. Validate Terraform stacks & run $0.00 dry-run (zero cloud credentials needed)
python shared/infra_templates/validate_all_infra.py --slug cilium-tetragon-ebpf-kernel-agent-sandbox
python articles/cilium-tetragon-ebpf-kernel-agent-sandbox/poc/app/cloud_benchmark_runner.py --mode dry-run

# 2. Optional live cloud run (requires provider login + explicit approval; destroy right after)
foreach ($p in @("aws")) {
    .\shared\infra_templates\poc-infra.ps1 -Article cilium-tetragon-ebpf-kernel-agent-sandbox -Provider $p -Action up
}
python articles/cilium-tetragon-ebpf-kernel-agent-sandbox/poc/app/cloud_benchmark_runner.py --mode live --budget-cap-usd 3.50

# 3. Mandatory $0.00 teardown
foreach ($p in @("aws")) {
    .\shared\infra_templates\poc-infra.ps1 -Article cilium-tetragon-ebpf-kernel-agent-sandbox -Provider $p -Action destroy -AutoApprove
}
```
