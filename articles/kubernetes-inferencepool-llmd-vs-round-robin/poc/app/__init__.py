"""Local $0.00 Kubernetes AI inference routing benchmark suite.

Compares stateless Kubernetes Service round-robin, LiteLLM Python proxy,
Envoy AI Gateway / Agent Router v1.0, Rust agentgateway, and Kubernetes
GAIE InferencePool v1 + llm-d v1.0 Endpoint Picker (EPP) over live loopback HTTP.
"""
