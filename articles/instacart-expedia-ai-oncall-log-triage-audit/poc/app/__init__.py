"""Reproducible $0.00 audit harness for AI on-call and log triage architectures.

Compares Raw Log-Stuffing, Drain3 + Entropy Pre-Filtering, Instacart-style
3-MCP Multi-Agent triage (unclustered vs. storm-gated static-prefix), and
Expedia-style Live Polling (naive 10-second vs. delta-gated) across 50
deterministic OpenTelemetry (OTel) JSON + stack-trace incident bundles.
"""
