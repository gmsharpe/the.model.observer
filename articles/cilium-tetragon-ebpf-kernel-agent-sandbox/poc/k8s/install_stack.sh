#!/usr/bin/env bash
# Production-grade Kind / Linux 6.1+ install script for:
#   Cilium CNI v1.20 + Hubble + Cilium Tetragon v1.8.0 + OpenTelemetry OBI v1.0.0
# Runs a kernel BTF & BPF LSM pre-flight probe before applying TracingPolicyNamespaced CRDs.

set -euo pipefail

NAMESPACE="agent-sandboxes"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "[1/6] Probing host Linux kernel for CO-RE BTF and BPF LSM readiness..."
uname -r
if [[ ! -f /sys/kernel/btf/vmlinux ]]; then
  echo "ERROR: /sys/kernel/btf/vmlinux missing. CO-RE eBPF requires CONFIG_DEBUG_INFO_BTF=y." >&2
  exit 1
fi

BPF_LSM_ACTIVE="false"
if [[ -f /sys/kernel/security/lsm ]] && grep -qw "bpf" /sys/kernel/security/lsm; then
  BPF_LSM_ACTIVE="true"
  echo "OK: BPF LSM is active in /sys/kernel/security/lsm ($(cat /sys/kernel/security/lsm))."
else
  echo "WARN: 'bpf' not active in /sys/kernel/security/lsm (common on default WSL2/Docker Desktop)."
  echo "      lsmHooks policies will fail to load; falling back to kprobe + Sigkill enforcement."
fi

echo "[2/6] Adding Cilium and OpenTelemetry Helm repositories..."
helm repo add cilium https://helm.cilium.io/ >/dev/null
helm repo add open-telemetry https://open-telemetry.github.io/opentelemetry-helm-charts >/dev/null
helm repo update >/dev/null

echo "[3/6] Installing Cilium CNI v1.20 + Hubble observability..."
helm upgrade --install cilium cilium/cilium \
  --version 1.20.0 \
  --namespace kube-system \
  --set kubeProxyReplacement=true \
  --set hubble.enabled=true \
  --set hubble.relay.enabled=true \
  --set hubble.metrics.enableOpenMetrics=true \
  --set hubble.metrics.enabled="{dns:query;ignoreAAAA,drop,tcp,flow,httpV2}" \
  --wait

echo "[4/6] Installing Cilium Tetragon v1.8.0..."
helm upgrade --install tetragon cilium/tetragon \
  --version 1.8.0 \
  --namespace kube-system \
  --set tetragon.enableProcessCred=true \
  --set tetragon.enableProcessNs=true \
  --set tetragon.btf=/sys/kernel/btf/vmlinux \
  --wait

echo "[5/6] Installing OpenTelemetry eBPF Instrumentation (OBI) v1.0.0..."
kubectl create namespace "${NAMESPACE}" --dry-run=client -o yaml | kubectl apply -f -
kubectl apply -f "${SCRIPT_DIR}/obi/obi_config_v2.yaml"

echo "[6/6] Applying scoped CiliumNetworkPolicy and Tetragon v1.8 TracingPolicyNamespaced CRDs..."
kubectl apply -f "${SCRIPT_DIR}/cilium/agent_egress_imds_deny.yaml"
kubectl apply -f "${SCRIPT_DIR}/tetragon/sandbox_stateful_tmp_dropper.yaml"
kubectl apply -f "${SCRIPT_DIR}/tetragon/sandbox_unshare_breakout.yaml"
if [[ "${BPF_LSM_ACTIVE}" == "true" ]]; then
  kubectl apply -f "${SCRIPT_DIR}/tetragon/sandbox_file_and_lsm_policy.yaml"
else
  echo "Skipping lsmHooks manifest because host kernel lacks 'bpf' in /sys/kernel/security/lsm."
fi

echo "Stack deployment complete. Verify events with: kubectl -n kube-system exec ds/tetragon -c tetragon -- tetra getevents -o compact"
