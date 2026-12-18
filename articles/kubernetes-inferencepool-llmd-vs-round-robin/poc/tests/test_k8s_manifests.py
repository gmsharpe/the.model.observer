#!/usr/bin/env python3
"""Schema and configuration-alignment validation tests for Kubernetes YAML manifests
and ephemeral GCP GKE Terraform templates.
"""

from __future__ import annotations

from pathlib import Path
import yaml

POC_DIR = Path(__file__).resolve().parents[1]
K8S_DIR = POC_DIR / "k8s"
GCP_TF_DIR = POC_DIR / "infra" / "gcp"


def _load_yaml_docs(path: Path) -> list[dict]:
    docs = [d for d in yaml.safe_load_all(path.read_text(encoding="utf-8")) if d is not None]
    assert docs, f"Expected non-empty YAML documents in {path.name}"
    return docs


def test_inferencepool_v1_manifest_schema() -> None:
    """Validate GAIE InferencePool v1, Gateway, and HTTPRoute wiring."""
    docs = _load_yaml_docs(K8S_DIR / "inferencepool-v1.yaml")
    by_kind = {d["kind"]: d for d in docs}
    assert {"Gateway", "InferencePool", "HTTPRoute"}.issubset(by_kind.keys())

    pool = by_kind["InferencePool"]
    assert pool["apiVersion"] == "inference.networking.k8s.io/v1"
    assert pool["spec"]["endpointPickerRef"]["name"] == "llmd-epp-service"
    assert pool["spec"]["endpointPickerRef"]["port"]["number"] == 9002

    route = by_kind["HTTPRoute"]
    backend = route["spec"]["rules"][0]["backendRefs"][0]
    assert backend["group"] == "inference.networking.k8s.io"
    assert backend["kind"] == "InferencePool"
    assert backend["name"] == pool["metadata"]["name"]


def test_llmd_epp_and_vllm_hash_seed_block_size_alignment() -> None:
    """Verify PYTHONHASHSEED and --block-size match across llm-d EPP and vLLM Deployment."""
    docs = _load_yaml_docs(K8S_DIR / "llmd-epp-config.yaml")
    by_kind = {d["kind"]: d for d in docs}
    assert {"ConfigMap", "Deployment"}.issubset(by_kind.keys())

    epp_cfg = yaml.safe_load(by_kind["ConfigMap"]["data"]["epp-config.yaml"])
    assert epp_cfg["kind"] == "EndpointPickerConfig"

    prefix_plugin = next(
        p for p in epp_cfg["plugins"] if p["type"] == "prefix-cache-scorer"
    )
    disagg_plugin = next(
        p for p in epp_cfg["plugins"] if p["type"] == "disagg-profile-handler"
    )
    assert prefix_plugin["parameters"]["mode"] == "precise"
    assert prefix_plugin["parameters"]["blockSize"] == 16
    assert str(prefix_plugin["parameters"]["hashSeed"]) == "42"
    assert disagg_plugin["parameters"]["minUncachedPrefillTokens"] == 4096

    vllm_container = by_kind["Deployment"]["spec"]["template"]["spec"]["containers"][0]
    env_map = {e["name"]: str(e["value"]) for e in vllm_container["env"]}
    args = vllm_container["args"]
    assert env_map["PYTHONHASHSEED"] == str(prefix_plugin["parameters"]["hashSeed"])
    assert "--block-size=16" in args
    assert "--enable-prefix-caching" in args


def test_envoy_agent_router_and_agentgateway_manifests() -> None:
    """Validate Agent Router v1.0 (aigateway.envoyproxy.io) and Rust agentgateway YAML."""
    envoy_docs = _load_yaml_docs(K8S_DIR / "envoy-agent-router.yaml")
    envoy_kinds = {d["kind"]: d for d in envoy_docs}
    assert envoy_kinds["AIServiceBackend"]["apiVersion"] == "aigateway.envoyproxy.io/v1alpha1"
    assert envoy_kinds["AIServiceBackend"]["spec"]["backendRef"]["kind"] == "InferencePool"
    assert envoy_kinds["AIGatewayRoute"]["spec"]["rules"][0]["matches"][0]["headers"][0]["name"] == "x-ai-eg-model"

    agw_docs = _load_yaml_docs(K8S_DIR / "agentgateway-config.yaml")
    agw_kinds = {d["kind"]: d for d in agw_docs}
    assert agw_kinds["Gateway"]["spec"]["gatewayClassName"] == "agentgateway"
    assert agw_kinds["HTTPRoute"]["spec"]["rules"][0]["backendRefs"][0]["kind"] == "InferencePool"


def test_gcp_terraform_ephemeral_hygiene_and_gateway_api() -> None:
    """Verify GKE Terraform enforces Gateway API standard channel, Spot L4, and ephemeral labels."""
    tf_text = (GCP_TF_DIR / "main.tf").read_text(encoding="utf-8")
    assert 'channel = "CHANNEL_STANDARD"' in tf_text
    assert 'type  = "nvidia-l4"' in tf_text
    assert 'machine_type = "g2-standard-4"' in tf_text
    assert 'project    = "medium-poc"' in tf_text
    assert 'ephemeral  = "true"' in tf_text
    assert "deletion_protection      = false" in tf_text
    assert (GCP_TF_DIR / "terraform.tfvars.example").exists()
    assert not (GCP_TF_DIR / "terraform.tfvars").exists()
